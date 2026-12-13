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
preview = load_script("preview-aws")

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

class PreviewTest(unittest.TestCase):
    def test_skips_stale_open_runs_and_cleanup_after_reopening(self):
        cases = [
            ("OPEN", "OPEN", "new", False),
            ("OPEN", "OPEN", "expected", True),
            ("OPEN", "CLOSED", "expected", False),
            ("CLOSED", "OPEN", "expected", False),
            ("CLOSED", "MERGED", "expected", True),
        ]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            for desired, actual, sha, expected in cases:
                with self.subTest(desired=desired, actual=actual, sha=sha), \
                        patch.dict(os.environ, {"GITHUB_OUTPUT": str(output), "EXPECTED_SHA": "expected"}), \
                        patch.object(preview.subprocess, "run", return_value=subprocess.CompletedProcess(
                            ["gh"], 0, stdout=json.dumps({"state": actual, "headRefOid": sha}),
                        )):
                    output.write_text("")
                    preview.current_pr("42", desired)
                    self.assertEqual(output.read_text(), f"current={str(expected).lower()}\n")

    def test_rejects_invalid_pr_before_accessing_aws(self):
        with patch.object(preview, "aws") as aws:
            for number in ("0", "-1", "../production", "1\n", "*"):
                with self.subTest(number=number), self.assertRaises(ValueError):
                    preview.preview_identity(number)
            aws.assert_not_called()

    def test_provisions_and_reuses_isolated_stack(self):
        calls = []
        ready = {"StackStatus": "CREATE_COMPLETE", "Outputs": [
            {"OutputKey": "Bucket", "OutputValue": "coolstercodes-pr-123456789012-us-east-2-42"},
            {"OutputKey": "URL", "OutputValue": "https://abc123.cloudfront.net"},
        ]}

        def fake_aws(*args):
            calls.append(args)
            if args[:2] == ("sts", "get-caller-identity"):
                return {"Account": "123456789012"}
            return {}

        with patch.dict(os.environ, {
            "AWS_REGION": "us-east-2", "PREVIEW_ORIGIN_ACCESS_ID": "oac",
            "PREVIEW_ROUTE_FUNCTION_ARN": "function",
        }), patch.object(preview, "aws", side_effect=fake_aws), \
                patch.object(preview, "stack_details", side_effect=[None, ready, ready]), \
                contextlib.redirect_stdout(io.StringIO()):
            preview.provision("42")
            preview.provision("42")
        creates = [call for call in calls if call[:2] == ("cloudformation", "create-stack")]
        self.assertEqual(len(creates), 1)
        self.assertEqual(creates[0][creates[0].index("--stack-name") + 1], "coolstercodes-pr-42")

    def test_bad_artifact_or_wrong_bucket_cannot_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            create_artifact(target)
            (target / "index.html").write_text('<link href="/missing.css">')
            details = {"StackStatus": "CREATE_COMPLETE", "Outputs": [
                {"OutputKey": "Bucket", "OutputValue": "isolated"},
                {"OutputKey": "URL", "OutputValue": "https://abc123.cloudfront.net"},
            ]}
            with patch.object(preview, "preview_identity", return_value=("stack", "isolated")), \
                    patch.object(preview, "stack_details", return_value=details), \
                    patch.object(preview, "aws") as aws, \
                    patch.dict(os.environ, {"MEDIA_BASE_URL": "https://example.cloudfront.net"}):
                with self.assertRaisesRegex(ValueError, "unresolved local reference"):
                    preview.publish("42", target)
                details["Outputs"][0]["OutputValue"] = "production"
                with self.assertRaisesRegex(ValueError, "expected isolated bucket"):
                    preview.publish("42", target)
                aws.assert_not_called()

    def test_creation_failure_reports_resource_error_instead_of_only_waiter_status(self):
        error = subprocess.CalledProcessError(255, ["aws"], stderr="Waiter failed: ROLLBACK_COMPLETE")
        with patch.object(preview, "aws", side_effect=[
            error,
            {"StackEvents": [
                {"LogicalResourceId": "stack", "ResourceStatus": "ROLLBACK_COMPLETE"},
                {"LogicalResourceId": "Distribution", "ResourceStatus": "CREATE_FAILED",
                 "ResourceStatusReason": "The specified cache policy does not exist"},
            ]},
        ]):
            with self.assertRaisesRegex(RuntimeError, "Distribution: The specified cache policy does not exist"):
                preview.wait_for_creation("coolstercodes-pr-42")

    def test_creation_failure_preserves_waiter_error_when_no_resource_reason_is_available(self):
        error = subprocess.CalledProcessError(255, ["aws"], stderr="Waiter timed out")
        with patch.object(preview, "aws", side_effect=[error, {"StackEvents": []}]):
            with self.assertRaisesRegex(RuntimeError, "Waiter timed out"):
                preview.wait_for_creation("coolstercodes-pr-42")

    def test_adds_noindex_and_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            create_artifact(target)
            for page in target.rglob("*.html"):
                page.write_text("<html><head></head><body></body></html>")
            with contextlib.redirect_stdout(io.StringIO()):
                preview.prepare_artifact(target, "https://example.cloudfront.net")
            self.assertTrue(all('content="noindex, nofollow"' in p.read_text() for p in target.rglob("*.html")))
            self.assertEqual((target / "robots.txt").read_text(), "User-agent: *\nDisallow: /\n")
            (target / "link").symlink_to(target / "index.html")
            with self.assertRaisesRegex(ValueError, "non-regular"):
                preview.prepare_artifact(target, "https://example.cloudfront.net")

    def test_cleanup_only_empties_expected_bucket_before_stack_deletion(self):
        with patch.object(preview, "preview_identity", return_value=("coolstercodes-pr-42", "isolated")), \
                patch.object(preview, "stack_details", return_value={"StackStatus": "CREATE_COMPLETE"}), \
                patch.object(preview, "aws") as aws, contextlib.redirect_stdout(io.StringIO()):
            preview.cleanup("42")
        self.assertEqual(aws.call_args_list[0].args, (
            "s3", "rm", "s3://isolated/", "--recursive", "--only-show-errors",
        ))
        self.assertEqual(aws.call_args_list[1].args, (
            "cloudformation", "delete-stack", "--stack-name", "coolstercodes-pr-42",
        ))

    def test_cleanup_errors_are_not_hidden(self):
        error = subprocess.CalledProcessError(17, ["aws"], stderr="AccessDenied")
        with patch.object(preview, "preview_identity", return_value=("stack", "isolated")), \
                patch.object(preview, "stack_details", return_value={"StackStatus": "CREATE_COMPLETE"}), \
                patch.object(preview, "aws", side_effect=error) as aws:
            with self.assertRaises(subprocess.CalledProcessError):
                preview.cleanup("42")
        self.assertEqual(aws.call_count, 1)

    def test_publishing_replaces_stale_files_and_checks_https(self):
        with tempfile.TemporaryDirectory() as directory:
            details = {"StackStatus": "CREATE_COMPLETE", "Outputs": [
                {"OutputKey": "Bucket", "OutputValue": "isolated"},
                {"OutputKey": "URL", "OutputValue": "https://abc123.cloudfront.net"},
            ]}
            with patch.object(preview, "preview_identity", return_value=("stack", "isolated")), \
                    patch.object(preview, "stack_details", return_value=details), \
                    patch.object(preview, "prepare_artifact") as prepare, \
                    patch.object(preview, "aws") as aws, \
                    patch.object(preview.subprocess, "run") as run, \
                    patch.dict(os.environ, {"MEDIA_BASE_URL": "https://example.cloudfront.net"}), \
                    contextlib.redirect_stdout(io.StringIO()):
                preview.publish("42", Path(directory))
            prepare.assert_called_once_with(Path(directory), "https://example.cloudfront.net")
            self.assertEqual(aws.call_args.args, (
                "s3", "sync", directory, "s3://isolated/", "--delete",
                "--cache-control", "no-store", "--only-show-errors",
            ))
            self.assertEqual(run.call_args.args[0][-1], "https://abc123.cloudfront.net/")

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
