#!/usr/bin/env python3
"""Render and manage reviewed CoolsterCodes CloudFormation change sets."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def render_site():
    template = (ROOT / "infra/aws/site.yaml").read_text()
    code = (ROOT / "infra/aws/rewrite.js").read_text()
    marker = '"__CLOUDFRONT_FUNCTION_CODE__"'
    if template.count(marker) != 1:
        raise ValueError("site.yaml must contain exactly one function-code marker")
    return template.replace(marker, json.dumps(code))


def aws(*args):
    result = subprocess.run(
        ["aws", "--no-cli-pager", "--output", "json", *args],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout) if result.stdout.strip() else {}


def create_change_set(args):
    if args.kind == "site":
        if (args.domain is None) != (args.certificate_arn is None):
            raise ValueError("--domain and --certificate-arn must be supplied together")
        if bool(args.domain) != bool(args.certificate_arn):
            raise ValueError("--domain and --certificate-arn must both be set or both be empty")
        if args.subject and ("*" in args.subject or "?" in args.subject):
            raise ValueError("--subject must be the exact authorized GitHub OIDC subject (no wildcards)")
        providers = aws("iam", "list-open-id-connect-providers")["OpenIDConnectProviderList"] if args.subject else []
        provider = next(
            (p["Arn"] for p in providers if p["Arn"].endswith("/token.actions.githubusercontent.com")), ""
        )
        template = render_site()
        parameters = [
            {"ParameterKey": "EnableGitHubDeployment", "ParameterValue": "true" if args.subject else "false"},
            {"ParameterKey": "GitHubSubject", "ParameterValue": args.subject or "repo:pjohnst5/CoolsterCodes:ref:refs/heads/pjohnst5/migrate"},
            {"ParameterKey": "ExistingOIDCProviderArn", "ParameterValue": provider},
            {"ParameterKey": "CustomDomainName", "ParameterValue": args.domain or ""},
            {"ParameterKey": "DomainCertificateArn", "ParameterValue": args.certificate_arn or ""},
        ]
    elif args.kind == "preview-access":
        if not args.subject or "*" in args.subject or "?" in args.subject:
            raise ValueError("--subject must be the exact verified preview-environment OIDC subject")
        providers = aws("iam", "list-open-id-connect-providers")["OpenIDConnectProviderList"]
        provider = next(
            (p["Arn"] for p in providers if p["Arn"].endswith("/token.actions.githubusercontent.com")), ""
        )
        if not provider:
            raise ValueError("Configure production's GitHub OIDC provider first")
        site = aws("cloudformation", "describe-stacks", "--stack-name", args.site_stack)["Stacks"][0]
        outputs = {item["OutputKey"]: item["OutputValue"] for item in site.get("Outputs", [])}
        if not outputs.get("OriginAccessId") or not outputs.get("RouteFunctionArn"):
            raise ValueError("Update the production stack to expose OriginAccessId and RouteFunctionArn first")
        template = (ROOT / "infra/aws/preview-access.yaml").read_text()
        parameters = [
            {"ParameterKey": "GitHubSubject", "ParameterValue": args.subject},
            {"ParameterKey": "ExistingOIDCProviderArn", "ParameterValue": provider},
            *[{"ParameterKey": key, "ParameterValue": outputs[key]}
              for key in ("OriginAccessId", "RouteFunctionArn")],
        ]
    else:
        import getpass

        email = getpass.getpass("Budget notification email (not saved to this repository): ").strip()
        if not email:
            raise ValueError("A budget notification email is required")
        template = (ROOT / "infra/aws/budget.yaml").read_text()
        parameters = [
            {"ParameterKey": "NotificationEmail", "ParameterValue": email},
            {"ParameterKey": "MonthlyAmount", "ParameterValue": "5"},
        ]

    try:
        stack = aws("cloudformation", "describe-stacks", "--stack-name", args.stack)["Stacks"][0]
        # A previous CREATE change set can leave an unexecuted placeholder stack.
        change_type = "CREATE" if stack["StackStatus"] == "REVIEW_IN_PROGRESS" else "UPDATE"
    except subprocess.CalledProcessError as exc:
        if "does not exist" not in exc.stderr:
            raise
        change_type = "CREATE"

    if args.kind == "site" and change_type == "UPDATE":
        previous = {item["ParameterKey"]: item.get("ParameterValue") for item in stack["Parameters"]}
        preserve = set()
        if not args.subject:
            preserve.update(("EnableGitHubDeployment", "GitHubSubject", "ExistingOIDCProviderArn"))
        elif previous.get("EnableGitHubDeployment") == "true" and previous.get("ExistingOIDCProviderArn") == "":
            # Keep the stack-owned provider managed instead of removing it as "existing".
            parameters[2]["ParameterValue"] = ""
        if args.domain is None:
            preserve.update(("CustomDomainName", "DomainCertificateArn"))
        parameters = [
            {"ParameterKey": item["ParameterKey"], "UsePreviousValue": True}
            if item["ParameterKey"] in preserve and item["ParameterKey"] in previous else item
            for item in parameters
        ]

    with tempfile.TemporaryDirectory(prefix="coolstercodes-infra-") as directory:
        path = Path(directory) / "template.yaml"
        path.write_text(template)
        parameter_path = Path(directory) / "parameters.json"
        parameter_path.write_text(json.dumps(parameters))
        parameter_path.chmod(0o600)
        result = aws(
            "cloudformation", "create-change-set",
            "--stack-name", args.stack,
            "--change-set-name", f"coolstercodes-{int(time.time())}",
            "--change-set-type", change_type,
            "--template-body", f"file://{path}",
            "--parameters", f"file://{parameter_path}",
            "--capabilities", "CAPABILITY_IAM",
        )
    change_set = result["Id"]
    try:
        aws("cloudformation", "wait", "change-set-create-complete", "--change-set-name", change_set)
    except subprocess.CalledProcessError:
        details = aws("cloudformation", "describe-change-set", "--change-set-name", change_set)
        reason = details.get("StatusReason", "")
        if "didn't contain changes" in reason or "No updates are to be performed" in reason:
            print("No infrastructure changes.")
            return
        raise RuntimeError(f"Change set failed: {reason}") from None
    details = aws("cloudformation", "describe-change-set", "--change-set-name", change_set)
    print(json.dumps({"ChangeSetId": change_set, "Changes": details["Changes"]}, indent=2))
    print("\nReview these changes and costs before running apply --change-set <ChangeSetId>.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default=os.environ.get("AWS_PROFILE"))
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-2"))
    parser.add_argument("--stack", default="coolstercodes")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("render")
    plan = commands.add_parser("plan")
    plan.add_argument("--kind", choices=("site", "budget", "preview-access"), default="site")
    plan.add_argument("--site-stack", default="coolstercodes")
    plan.add_argument("--subject")
    plan.add_argument("--domain")
    plan.add_argument("--certificate-arn")
    apply = commands.add_parser("apply")
    apply.add_argument("--change-set", required=True)
    commands.add_parser("outputs")
    args = parser.parse_args()
    os.environ["AWS_REGION"] = args.region
    os.environ["AWS_DEFAULT_REGION"] = args.region
    if args.profile:
        os.environ["AWS_PROFILE"] = args.profile
    if args.command == "render":
        print(render_site(), end="")
    elif args.command == "plan":
        create_change_set(args)
    elif args.command == "apply":
        details = aws("cloudformation", "describe-change-set", "--change-set-name", args.change_set)
        if details["StackName"] != args.stack:
            raise ValueError("--stack must match the reviewed change set")
        status = aws("cloudformation", "describe-stacks", "--stack-name", args.stack)["Stacks"][0]["StackStatus"]
        waiter = "stack-create-complete" if status == "REVIEW_IN_PROGRESS" else "stack-update-complete"
        aws("cloudformation", "execute-change-set", "--change-set-name", args.change_set)
        aws("cloudformation", "wait", waiter, "--stack-name", args.stack)
        print("Stack operation completed. Run outputs to inspect resource names.")
    else:
        stack = aws("cloudformation", "describe-stacks", "--stack-name", args.stack)["Stacks"][0]
        print(json.dumps({x["OutputKey"]: x["OutputValue"] for x in stack.get("Outputs", [])}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(error.stderr or str(error), file=sys.stderr)
        sys.exit(error.returncode)
    except (ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
