#!/usr/bin/env python3
"""Provision, publish, or remove an isolated pull request preview."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def aws(*args):
    result = subprocess.run(
        ["aws", "--no-cli-pager", "--output", "json", *args],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout) if result.stdout.strip() else {}


def current_pr(number, state):
    if not re.fullmatch(r"[1-9][0-9]*", number):
        raise ValueError("Pull request must be a positive integer")
    result = subprocess.run(
        ["gh", "pr", "view", number, "--json", "state,headRefOid"],
        check=True, capture_output=True, text=True,
    )
    pr = json.loads(result.stdout)
    current = pr["state"] in ("CLOSED", "MERGED") if state == "CLOSED" else (
        pr["state"] == "OPEN" and pr["headRefOid"] == os.environ["EXPECTED_SHA"]
    )
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        output.write(f"current={str(current).lower()}\n")


def stack_details(stack):
    try:
        return aws("cloudformation", "describe-stacks", "--stack-name", stack)["Stacks"][0]
    except subprocess.CalledProcessError as error:
        if "does not exist" not in error.stderr:
            raise
        return None


def preview_identity(number):
    if not re.fullmatch(r"[1-9][0-9]*", number):
        raise ValueError("Pull request must be a positive integer")
    account = aws("sts", "get-caller-identity")["Account"]
    region = os.environ.get("AWS_REGION", "us-east-2")
    return f"coolstercodes-pr-{number}", f"coolstercodes-pr-{account}-{region}-{number}"


def preview_outputs(details, bucket):
    outputs = {item["OutputKey"]: item["OutputValue"] for item in details.get("Outputs", [])}
    if outputs.get("Bucket") != bucket:
        raise ValueError("Preview stack does not reference the expected isolated bucket")
    if not re.fullmatch(r"https://[a-z0-9]+\.cloudfront\.net", outputs.get("URL", "")):
        raise ValueError("Preview stack has no valid CloudFront URL")
    return outputs


def wait_for_creation(stack):
    try:
        aws("cloudformation", "wait", "stack-create-complete", "--stack-name", stack)
    except subprocess.CalledProcessError as error:
        events = aws("cloudformation", "describe-stack-events", "--stack-name", stack,
                     "--max-items", "20")["StackEvents"]
        failures = [
            f"{event['LogicalResourceId']}: {event['ResourceStatusReason']}"
            for event in events
            if event["ResourceStatus"] == "CREATE_FAILED" and event.get("ResourceStatusReason")
        ]
        reason = "\n".join(failures) or error.stderr or str(error)
        raise RuntimeError(f"Preview stack {stack} failed to create:\n{reason}\n"
                           "Run cleanup before retrying the corrected deployment.") from error


def provision(number):
    stack, bucket = preview_identity(number)
    details = stack_details(stack)
    if details is None:
        aws(
            "cloudformation", "create-stack", "--stack-name", stack,
            "--template-body", f"file://{ROOT / 'infra/aws/preview.yaml'}",
            "--parameters", json.dumps([
                {"ParameterKey": "PullRequest", "ParameterValue": number},
                {"ParameterKey": "OriginAccessId", "ParameterValue": os.environ["PREVIEW_ORIGIN_ACCESS_ID"]},
                {"ParameterKey": "RouteFunctionArn", "ParameterValue": os.environ["PREVIEW_ROUTE_FUNCTION_ARN"]},
            ]),
            "--tags", "Key=Project,Value=CoolsterCodesPreview",
        )
        wait_for_creation(stack)
        details = stack_details(stack)
    elif details["StackStatus"] == "CREATE_IN_PROGRESS":
        wait_for_creation(stack)
        details = stack_details(stack)
    if details is None or details["StackStatus"] != "CREATE_COMPLETE":
        raise ValueError(f"Preview stack {stack} is not ready; inspect its events and run cleanup before retrying")
    outputs = preview_outputs(details, bucket)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            output.write(f"url={outputs['URL']}\n")
    print(outputs["URL"])


def prepare_artifact(target, media_base):
    for path in target.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"Preview artifact contains a non-regular entry: {path}")
    spec = importlib.util.spec_from_file_location("validate_site", ROOT / "scripts/validate-site.py")
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    validator.validate(target, media_base)
    for page in target.rglob("*.html"):
        text = page.read_text()
        if "</head>" not in text:
            raise ValueError(f"Preview page has no closing head: {page}")
        page.write_text(text.replace("</head>", '<meta name="robots" content="noindex, nofollow">\n</head>', 1))
    (target / "robots.txt").write_text("User-agent: *\nDisallow: /\n")


def publish(number, target):
    stack, bucket = preview_identity(number)
    details = stack_details(stack)
    if details is None or details["StackStatus"] != "CREATE_COMPLETE":
        raise ValueError("Provision the preview before publishing")
    outputs = preview_outputs(details, bucket)
    prepare_artifact(target, os.environ["MEDIA_BASE_URL"])
    # Only this PR's unversioned, disposable bucket may be synchronized/deleted.
    aws("s3", "sync", str(target), f"s3://{bucket}/", "--delete",
        "--cache-control", "no-store", "--only-show-errors")
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--retry", "5",
                    "--retry-delay", "10", "--retry-all-errors",
                    "--output", os.devnull, outputs["URL"] + "/"], check=True)
    print(f"Published {outputs['URL']}")


def cleanup(number):
    stack, bucket = preview_identity(number)
    details = stack_details(stack)
    if details is None:
        print(f"No preview stack for PR {number}.")
        return
    if details["StackStatus"] in ("CREATE_IN_PROGRESS", "ROLLBACK_IN_PROGRESS"):
        raise ValueError("Preview stack is still provisioning; retry cleanup after it settles")
    if details["StackStatus"] != "DELETE_IN_PROGRESS":
        try:
            aws("s3", "rm", f"s3://{bucket}/", "--recursive", "--only-show-errors")
        except subprocess.CalledProcessError as error:
            if "NoSuchBucket" not in error.stderr:
                raise
        aws("cloudformation", "delete-stack", "--stack-name", stack)
    aws("cloudformation", "wait", "stack-delete-complete", "--stack-name", stack)
    print(f"Removed preview for PR {number}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("current", "provision", "publish", "cleanup"))
    parser.add_argument("--pr", required=True)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--state", choices=("OPEN", "CLOSED"), default="OPEN")
    args = parser.parse_args()
    if args.command == "current":
        current_pr(args.pr, args.state)
    elif args.command == "publish":
        if args.target is None:
            parser.error("publish requires --target")
        publish(args.pr, args.target)
    elif args.command == "provision":
        provision(args.pr)
    else:
        cleanup(args.pr)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(error.stderr or str(error), file=sys.stderr)
        sys.exit(error.returncode)
    except (ValueError, RuntimeError, KeyError, OSError) as error:
        print(f"Preview failed: {error}", file=sys.stderr)
        sys.exit(1)
