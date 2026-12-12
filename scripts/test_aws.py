import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent


def load_script(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


infrastructure = load_script("aws-infra")
artifact = load_script("validate-site")

def create_artifact(target):
    (target / "content").mkdir()
    (target / "tags").mkdir()
    for path in ("index.html", "404.html", "about.html", "tags/index.html"):
        (target / path).write_text('<a href="/about">About</a>')
    (target / "content/index.json").write_text(json.dumps({
        "test": {"img": "https://example.cloudfront.net/content/images/image.png"},
    }))


class ArtifactValidationTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="coolstercodes-artifact-")
        self.addCleanup(self.directory.cleanup)
        self.target = Path(self.directory.name)
        create_artifact(self.target)

    def test_accepts_generated_routes_and_cloudfront_media(self):
        with contextlib.redirect_stdout(io.StringIO()):
            artifact.validate(self.target, "https://example.cloudfront.net")

    def test_rejects_search_images_outside_configured_origin(self):
        (self.target / "content/index.json").write_text(json.dumps({
            "test": {"img": "https://old.example.com/content/images/image.png"},
        }))
        with self.assertRaisesRegex(ValueError, "Search index has media outside"):
            artifact.validate(self.target, "https://example.cloudfront.net")

    def test_rejects_html_media_outside_configured_origin(self):
        for origin in ("https://old.example.com", "//old.example.com", "http://example.cloudfront.net"):
            with self.subTest(origin=origin):
                (self.target / "index.html").write_text(f'<img src="{origin}/content/images/image.png">')
                with self.assertRaisesRegex(ValueError, "media outside configured origin"):
                    artifact.validate(self.target, "https://example.cloudfront.net")

    def test_accepts_html_media_on_configured_origin(self):
        (self.target / "index.html").write_text(
            '<img src="https://example.cloudfront.net/content/images/image.png">'
        )
        with contextlib.redirect_stdout(io.StringIO()):
            artifact.validate(self.target, "https://example.cloudfront.net")

    def test_rejects_missing_css_or_development_output(self):
        for content, message in (
            ('<link href="/content/stylesheets/missing.css">', "unresolved local reference"),
            ('<script>var host = "ws://localhost:5002";</script>', "development websocket"),
        ):
            with self.subTest(content=content):
                (self.target / "index.html").write_text(content)
                with self.assertRaisesRegex(ValueError, message):
                    artifact.validate(self.target, "https://example.cloudfront.net")


class InfrastructureTest(unittest.TestCase):
    def test_function_is_rendered_from_its_tested_source(self):
        rendered = infrastructure.render_site()
        self.assertNotIn("__CLOUDFRONT_FUNCTION_CODE__", rendered)
        function_line = next(line for line in rendered.splitlines() if "FunctionCode:" in line)
        self.assertEqual(
            json.loads(function_line.split("FunctionCode: !Sub", 1)[1]),
            (SCRIPTS.parent / "infra/aws/rewrite.js").read_text(),
        )

    def test_updating_subject_preserves_stack_owned_oidc_provider(self):
        import argparse

        provider = "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com"
        captured = {}

        def fake_aws(service, operation, *args):
            if (service, operation) == ("iam", "list-open-id-connect-providers"):
                return {"OpenIDConnectProviderList": [{"Arn": provider}]}
            if operation == "describe-stacks":
                return {"Stacks": [{
                    "StackStatus": "UPDATE_COMPLETE",
                    "Parameters": [
                        {"ParameterKey": "EnableGitHubDeployment", "ParameterValue": "true"},
                        {"ParameterKey": "ExistingOIDCProviderArn", "ParameterValue": ""},
                    ],
                }]}
            if operation == "create-change-set":
                path = Path(args[args.index("--parameters") + 1].removeprefix("file://"))
                captured.update({x["ParameterKey"]: x for x in json.loads(path.read_text())})
                return {"Id": "change-set"}
            if operation == "wait":
                return {}
            if operation == "describe-change-set":
                return {"Changes": []}
            self.fail(f"Unexpected operation: {service} {operation}")

        with patch.object(infrastructure, "aws", side_effect=fake_aws), contextlib.redirect_stdout(io.StringIO()):
            infrastructure.create_change_set(argparse.Namespace(
                kind="site", stack="coolstercodes", subject="repo:pjohnst5/CoolsterCodes:ref:refs/heads/main",
                domain=None, certificate_arn=None,
            ))
        self.assertEqual(captured["ExistingOIDCProviderArn"]["ParameterValue"], "")
        self.assertEqual(captured["GitHubSubject"]["ParameterValue"], "repo:pjohnst5/CoolsterCodes:ref:refs/heads/main")
        self.assertEqual(captured["CustomDomainName"]["ParameterValue"], "")
        self.assertEqual(captured["DomainCertificateArn"]["ParameterValue"], "")

    def test_domain_updates_preserve_github_and_later_updates_preserve_domain(self):
        import argparse

        certificate = "arn:aws:acm:us-east-1:123456789012:certificate/00000000-0000-0000-0000-000000000000"
        previous = {
            "EnableGitHubDeployment": "true",
            "GitHubSubject": "repo:pjohnst5/CoolsterCodes:ref:refs/heads/main",
            "ExistingOIDCProviderArn": "",
            "CustomDomainName": "coolstercodes.com",
            "DomainCertificateArn": certificate,
        }
        captured = {}

        def fake_aws(service, operation, *args):
            if operation == "describe-stacks":
                return {"Stacks": [{
                    "StackStatus": "UPDATE_COMPLETE",
                    "Parameters": [{"ParameterKey": key, "ParameterValue": value} for key, value in previous.items()],
                }]}
            if operation == "create-change-set":
                path = Path(args[args.index("--parameters") + 1].removeprefix("file://"))
                captured.update({x["ParameterKey"]: x for x in json.loads(path.read_text())})
                return {"Id": "change-set"}
            if operation in ("wait", "describe-change-set"):
                return {"Changes": []}
            self.fail(f"Unexpected operation: {service} {operation}")

        for domain, arn in (("coolstercodes.com", certificate), (None, None), ("", "")):
            with self.subTest(domain=domain), patch.object(infrastructure, "aws", side_effect=fake_aws), contextlib.redirect_stdout(io.StringIO()):
                infrastructure.create_change_set(argparse.Namespace(
                    kind="site", stack="coolstercodes", subject=None, domain=domain, certificate_arn=arn,
                ))
            for key in ("EnableGitHubDeployment", "GitHubSubject", "ExistingOIDCProviderArn"):
                self.assertTrue(captured[key]["UsePreviousValue"])
            if domain is None:
                self.assertTrue(captured["CustomDomainName"]["UsePreviousValue"])
                self.assertTrue(captured["DomainCertificateArn"]["UsePreviousValue"])
            else:
                self.assertEqual(captured["CustomDomainName"]["ParameterValue"], domain)
                self.assertEqual(captured["DomainCertificateArn"]["ParameterValue"], arn)

    def test_domain_requires_a_certificate(self):
        import argparse

        for domain, certificate in (("coolstercodes.com", None), (None, "certificate"), ("", "certificate")):
            with self.subTest(domain=domain, certificate=certificate), self.assertRaisesRegex(ValueError, "must"):
                infrastructure.create_change_set(argparse.Namespace(
                    kind="site", domain=domain, certificate_arn=certificate,
                ))

class DevelopmentLoginTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="coolstercodes-login-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / "scripts").mkdir()
        (self.root / "scripts/aws-login.sh").write_text((SCRIPTS / "aws-login.sh").read_text())
        (self.root / "scripts/dev.sh").write_text("#!/bin/sh\necho dev >> \"$AWS_TEST_LOG\"\n")
        (self.root / "scripts/dev.sh").chmod(0o700)
        (self.root / "Makefile").write_text(
            f"include {SCRIPTS.parent / 'Makefile'}\n"
            "clean:\n\t@echo clean >> \"$$AWS_TEST_LOG\"\n"
            "install:\n\t@echo install >> \"$$AWS_TEST_LOG\"\n"
        )
        binary = self.root / "aws"
        binary.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "with open(os.environ['AWS_TEST_LOG'], 'a') as log:\n"
            "    log.write(json.dumps([os.environ['AWS_PROFILE'], os.environ['AWS_REGION'], *sys.argv[1:]]) + '\\n')\n"
            "state = Path(os.environ['AWS_TEST_STATE'])\n"
            "if sys.argv[1] == 'login':\n"
            "    if os.environ.get('AWS_TEST_LOGIN_FAIL'):\n"
            "        sys.exit(17)\n"
            "    if not os.environ.get('AWS_TEST_STILL_INVALID'):\n"
            "        state.touch()\n"
            "sys.exit(0 if state.exists() or sys.argv[1] == 'login' else 1)\n"
        )
        binary.chmod(0o700)
        self.env = {
            key: value for key, value in os.environ.items()
            if key not in ("AWS_PROFILE", "AWS_REGION", "MAKEFLAGS", "MFLAGS", "MAKELEVEL")
        }
        self.env.update({
            "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}",
            "AWS_TEST_LOG": str(self.root / "log"),
            "AWS_TEST_STATE": str(self.root / "state"),
        })

    def run_make(self, *args):
        result = subprocess.run(
            ["make", *args], cwd=self.root, env=self.env,
            check=False, capture_output=True, text=True,
        )
        calls = (self.root / "log").read_text().splitlines()
        return result, calls

    def test_valid_login_skips_browser_login(self):
        (self.root / "state").touch()
        result, calls = self.run_make()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(calls[0]), [
            "coolstercodes", "us-east-2", "sts", "get-caller-identity",
        ])
        self.assertEqual(calls[1:], ["clean", "install", "dev"])

    def test_missing_login_runs_before_parallel_startup_and_honors_overrides(self):
        result, calls = self.run_make("-j4", "AWS_PROFILE=custom", "AWS_REGION=us-west-2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([json.loads(call) for call in calls[:3]], [
            ["custom", "us-west-2", "sts", "get-caller-identity"],
            ["custom", "us-west-2", "login", "--profile", "custom", "--region", "us-west-2"],
            ["custom", "us-west-2", "sts", "get-caller-identity"],
        ])
        self.assertCountEqual(calls[3:5], ["clean", "install"])
        self.assertEqual(calls[5:], ["dev"])

    def test_failed_or_ineffective_login_prevents_startup(self):
        for failure in ("AWS_TEST_LOGIN_FAIL", "AWS_TEST_STILL_INVALID"):
            with self.subTest(failure=failure):
                (self.root / "log").unlink(missing_ok=True)
                self.env.pop("AWS_TEST_LOGIN_FAIL", None)
                self.env[failure] = "1"
                result, calls = self.run_make()
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(all(call.startswith("[") for call in calls))
                self.assertEqual(json.loads(calls[1])[2], "login")


class DeploymentTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="coolstercodes-deploy-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.target = self.root / "site"
        self.target.mkdir()
        create_artifact(self.target)
        binary = self.root / "aws"
        binary.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "with open(os.environ['AWS_TEST_LOG'], 'a') as log:\n"
            "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "sys.exit(17)\n"
        )
        binary.chmod(0o700)

    def deploy(self):
        return subprocess.run(
            ["bash", str(SCRIPTS / "deploy-aws.sh")],
            env={
                **os.environ,
                "PATH": f"{self.root}{os.pathsep}{os.environ['PATH']}",
                "SITE_BUCKET": "site",
                "DISTRIBUTION_ID": "distribution",
                "TARGET_DIR": str(self.target),
                "MEDIA_BASE_URL": "https://example.cloudfront.net",
                "AWS_TEST_LOG": str(self.root / "aws-log"),
            },
            check=False, capture_output=True, text=True,
        )

    def test_bad_artifact_cannot_publish(self):
        (self.target / "index.html").write_text('<link href="/missing.css">')
        result = self.deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Artifact validation failed", result.stderr)
        self.assertFalse((self.root / "aws-log").exists())

    def test_upload_error_prevents_followup_uploads_and_invalidation(self):
        result = self.deploy()
        self.assertEqual(result.returncode, 17)
        calls = [json.loads(line) for line in (self.root / "aws-log").read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:2], ["s3", "cp"])


if __name__ == "__main__":
    unittest.main()
