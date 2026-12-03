import base64
import contextlib
import hashlib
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


migration = load_script("migrate-media-to-s3")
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


class MediaMigrationTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="coolstercodes-test-")
        self.addCleanup(self.directory.cleanup)
        self.staging = Path(self.directory.name)
        self.data = b"published bytes, not optimized again"
        self.key = "content/articles/test/clip.MOV"
        self.inventory = [{
            "name": self.key,
            "properties": {
                "etag": '"source-version"',
                "contentLength": len(self.data),
                "contentSettings": {
                    "contentType": "video/quicktime",
                    "contentMd5": base64.b64encode(
                        hashlib.md5(self.data, usedforsecurity=False).digest()
                    ).decode(),
                },
            },
        }]
        self.objects = {}
        self.uploads = 0
        self.corrupt_download = False

    def fake_command(self, *args):
        self.assertEqual(args[:4], ("az", "storage", "blob", "download"))
        self.assertIn("--if-match", args)
        Path(args[args.index("--file") + 1]).write_bytes(self.data)
        return {}

    def fake_aws(self, service, operation, *args):
        if (service, operation) == ("sts", "get-caller-identity"):
            return {"Account": "test"}
        self.assertEqual(service, "s3api")
        if operation == "list-objects-v2":
            return {"Contents": [{"Key": key} for key in self.objects]}
        key = args[args.index("--key") + 1]
        if operation == "head-object":
            return self.objects[key]["headers"]
        if operation == "put-object":
            self.uploads += 1
            self.objects[key] = {
                "data": Path(args[args.index("--body") + 1]).read_bytes(),
                "headers": {
                    "ContentType": args[args.index("--content-type") + 1],
                    "CacheControl": args[args.index("--cache-control") + 1],
                    "Metadata": json.loads(args[args.index("--metadata") + 1]),
                },
            }
            return {}
        if operation == "get-object":
            content = b"corrupted" if self.corrupt_download else self.objects[key]["data"]
            Path(args[-1]).write_bytes(content)
            return self.objects[key]["headers"]
        self.fail(f"Unexpected AWS operation: {operation}")

    def run_migration(self, inventories=None):
        import argparse

        args = argparse.Namespace(
            staging_dir=self.staging, account="source", container="public", bucket="media", workers=2,
        )
        with (
            patch.object(migration, "azure_inventory", side_effect=inventories or [self.inventory, self.inventory]),
            patch.object(migration, "command", side_effect=self.fake_command),
            patch.object(migration, "aws", side_effect=self.fake_aws),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            migration.migrate(args)

    def test_copies_all_bytes_and_headers_and_resumes_without_overwriting(self):
        self.run_migration()
        self.assertEqual(self.objects[self.key]["data"], self.data)
        self.assertEqual(self.objects[self.key]["headers"]["ContentType"], "video/quicktime")
        self.assertTrue(json.loads((self.staging / "report.json").read_text())["complete"])
        self.run_migration()
        self.assertEqual(self.uploads, 1)

    def test_remote_corruption_is_not_accepted(self):
        self.corrupt_download = True
        with self.assertRaisesRegex(ValueError, "Byte verification failed"):
            self.run_migration()

    def test_source_changes_require_a_new_verified_run(self):
        with self.assertRaisesRegex(ValueError, "Azure changed"):
            self.run_migration([self.inventory, []])
        self.assertFalse(json.loads((self.staging / "report.json").read_text())["complete"])

    def test_rejects_empty_source(self):
        with self.assertRaisesRegex(ValueError, "inventory is empty"):
            self.run_migration([[]])
        self.assertEqual(self.uploads, 0)

    def test_rejects_escaping_blob_keys(self):
        for key in ("../escape", "/absolute", "content/../../escape", "content\\escape"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                migration.staging_path(self.staging, key)


class ArtifactValidationTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="coolstercodes-artifact-")
        self.addCleanup(self.directory.cleanup)
        self.target = Path(self.directory.name)
        create_artifact(self.target)

    def test_accepts_generated_routes_and_cloudfront_media(self):
        with contextlib.redirect_stdout(io.StringIO()):
            artifact.validate(self.target, "https://example.cloudfront.net")

    def test_rejects_stale_azure_search_index(self):
        (self.target / "content/index.json").write_text(json.dumps({
            "test": {"img": "https://old.blob.core.windows.net/public/image.png"},
        }))
        with self.assertRaisesRegex(ValueError, "Search index has media outside"):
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
