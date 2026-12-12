#!/usr/bin/env bash

set -euo pipefail

export AWS_PROFILE="${AWS_PROFILE:-coolstercodes}"
export AWS_REGION="${AWS_REGION:-us-east-2}"
export AWS_PAGER=""

if ! command -v aws >/dev/null 2>&1; then
  echo "AWS CLI is required. Install AWS CLI v2 before running make (see docs/aws-deployment.md)." >&2
  exit 1
fi

if ! aws sts get-caller-identity >/dev/null 2>&1; then
  echo "AWS login required for profile '$AWS_PROFILE'. Select your Coolster Codes account in the login flow."
  aws login --profile "$AWS_PROFILE" --region "$AWS_REGION"
  aws sts get-caller-identity >/dev/null
fi
