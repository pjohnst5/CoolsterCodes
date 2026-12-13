# Coolster Codes

[![CoolsterCodes CI/CD](https://github.com/pjohnst5/CoolsterCodes/actions/workflows/ci.yaml/badge.svg)](https://github.com/pjohnst5/CoolsterCodes/actions/workflows/ci.yaml)

[CoolsterCodes.com](https://coolstercodes.com) is my blog!

This repo is the source code behind it

Inspiration taken heavily from [sorg](https://github.com/brandur/sorg)

## AWS hosting

The site uses private S3 buckets for the generated website and media,
served over HTTPS by CloudFront.

See [AWS setup, deployment, media uploads, and rollback](docs/aws-deployment.md).

[Pull request previews](docs/aws-deployment.md#pull-request-previews) use isolated
S3 buckets and CloudFront URLs, with automatic updates and cleanup.
