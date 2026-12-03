# AWS deployment

CoolsterCodes remains a Go static-site generator. CloudFront serves the generated
HTML, CSS, JavaScript, and search index from a private S3 site bucket, and media
from a separate private S3 bucket. There is no running Go server in AWS.

The initial address is `https://<distribution>.cloudfront.net`. The custom-domain
cutover below keeps the existing DNS provider and leaves Azure available for
rollback.

## Account and local credentials

Install Go from the version in `go.mod`, AWS CLI v2, and Python 3.10+.
Local validation also uses Node, ShellCheck, golangci-lint, and cfn-lint.
On macOS, AWS CLI and the infrastructure validators are available through Homebrew:

```sh
brew install awscli shellcheck actionlint cfn-lint
aws login --profile coolstercodes --region us-east-2
aws configure set region us-east-2 --profile coolstercodes
export AWS_PROFILE=coolstercodes
export AWS_REGION=us-east-2
aws sts get-caller-identity
```

Use the project's login region (`us-east-2` for this project). Use a non-root
identity and MFA; do not create long-lived AWS access key secrets for CI.
An IAM Identity Center account can use `aws configure sso` and `aws sso login`
instead. The Go uploader uses the current AWS SDK v2 default credential chain,
including browser login/SSO. Refresh an expired login before uploading.

## Infrastructure and cost notifications

CloudFormation definitions live in `infra/aws/`. `scripts/aws-infra.py` renders the
tested request function into the template; do not deploy the unrendered
`site.yaml` directly.

Create the notification budget first:

```sh
python3 scripts/aws-infra.py --stack coolstercodes-budget plan --kind budget
# Enter the notification email at the prompt; it is not saved in this repository.
python3 scripts/aws-infra.py --stack coolstercodes-budget apply --change-set '<reviewed-budget-change-set-ARN>'
```

The account-wide budget excludes credits/refunds so free credits do not hide
underlying usage. It sends a notification after actual monthly cost exceeds $4,
or forecasted cost exceeds $5. It is not a spending cap, and alerts can lag.
Review current [CloudFront](https://aws.amazon.com/cloudfront/pricing/pay-as-you-go/)
and [S3](https://aws.amazon.com/s3/pricing/) pricing and your account plan. Storage,
requests, traffic, invalidations, and retained object versions can incur charges.
There is no promise that a new account's credits or service allowances apply.

Prepare, review, and execute the hosting change set:

```sh
python3 scripts/aws-infra.py plan
python3 scripts/aws-infra.py apply --change-set '<reviewed-site-change-set-ARN>'
python3 scripts/aws-infra.py outputs
```

The first command creates a reviewable change set, not hosting resources.
`apply` waits for completion. Bucket names are generated globally unique names;
do not assume they equal the project name. The outputs contain `SiteBucket`,
`MediaBucket`, `DistributionId`, and `SiteURL`.

The default initial stack leaves GitHub deployment disabled until its OIDC
subject is verified. Once GitHub access is configured, update with `--subject`
as described below. An update without `--subject` preserves previous GitHub settings.

Both buckets block public access, enforce bucket ownership, use SSE-S3 encryption
and versioning, and are retained on stack deletion/replacement. CloudFront OAC
signs HTTPS requests to the S3 REST origins. Public bucket ACLs and S3 website
endpoints are not used.

## One-time media transfer

Git does not contain media. The laptop is not the source of truth for the
published collection: the Azure `public` blob container includes site icons and
other objects absent locally. Do not initialize AWS by syncing only local files.

```sh
az login
python3 scripts/migrate-media-to-s3.py \
  --bucket '<MediaBucket output>' \
  --staging-dir "$HOME/Library/Caches/CoolsterCodes/azure-to-s3"
```

Use the existing authorized Azure subscription if there are multiple subscriptions.
The utility lists all blobs, downloads the current ETag-pinned version of each,
preserves bytes/keys/content types, uploads to S3, downloads each destination for
SHA-256 verification, and checks that Azure did not change during the run.
It does not delete source or destination objects or change Git tracking.

Interrupted runs are safe to repeat: unchanged uploads are skipped, but every
destination is byte-verified. A report has `"complete": true` only after a fully
verified run. The report and downloaded source files remain in the private
staging directory; retain them through acceptance. Remove only that explicitly
identified directory when no longer needed.

The site/media origins are separated with CloudFront behaviors:

- `/content/articles/*`, `/content/pages/*`, and `/content/images/*` use media.
- `/wp-content/uploads/*`, `*.pdf`, and `*.zip` also use media for compatibility.
- Other paths use the generated site bucket, including `/content/index.json`,
  `/content/javascripts/*`, and `/content/stylesheets/*`.

At inspection, an old article referenced
`/wp-content/uploads/2022/12/render_post.pdf`. That URL already returned 404 on
the current site, and that file was not in the Azure blob inventory. This is a
pre-existing missing asset, not a file the migration utility can recover.
If the source PDF is recovered, upload it at that key in the media bucket.

## Writing and uploading new media

```sh
export MEDIA_BUCKET='<MediaBucket output>'
export MEDIA_BASE_URL='<SiteURL output>'
export ABSOLUTE_URL=https://coolstercodes.com
make install
coolstercodes sync-media --dry-run
# Inspect differences against the verified transfer report before the first upload.
make sync-media
make dev
```

If `coolstercodes` is not on `PATH`, use `$(go env GOPATH)/bin/coolstercodes`.
`make loop` is available for build/serve without the upload watcher.
`make dev` requires the media settings and stops the server if the media watcher
fails at startup. Ctrl-C terminates only its own child processes.

The AWS uploader accepts `--bucket`, `--region`, `--profile`, `--concurrency`,
`--dry-run`, `--watch`, and `--debounce-ms`. Bucket/region/profile also use the
standard environment configuration. It resizes oversized JPEG/PNG images with
the existing max-1200x1200 rules, then stores a SHA-256 metadata checksum.
Unchanged bytes and delivery headers are skipped. Multipart ETags are not
treated as MD5 checksums. Objects are never deleted.

**Reconcile before the first local upload.** Existing local files may be stale
or differ from the already-optimized published bytes. Compare the dry-run
differences and the migration report; recover the verified source bytes for
files that should remain unchanged. Do not blindly overwrite existing local
files or migrated media. The sync command intentionally updates changed keys.

Local upload credentials need `s3:ListBucket` on the media bucket and
`s3:GetObject`/`s3:PutObject` on its objects. They do not need media deletion.
The CI site-publication role intentionally has no media write access.

Media is cached for up to one day. After replacing a file at an existing key,
invalidate its viewer URL (or publish the site, which invalidates all paths):

```sh
aws cloudfront create-invalidation \
  --distribution-id '<DistributionId output>' \
  --paths '/content/articles/example/image.png'
```

Video metadata preload, first-frame preview fragments, content types, and range
delivery are preserved.

## Build and manually publish

```sh
export SITE_BUCKET='<SiteBucket output>'
export DISTRIBUTION_ID='<DistributionId output>'
export MEDIA_BASE_URL='<SiteURL output>'
export ABSOLUTE_URL=https://coolstercodes.com
export CC_ENV=prod
export TARGET_DIR=./public

make clean install test vet lint build
make check-aws
python3 scripts/validate-site.py --target "$TARGET_DIR" --media-base "$MEDIA_BASE_URL"
tar -czhf /path/outside/repository/site-release.tar.gz -C "$TARGET_DIR" .
make deploy-aws
```

The site URL is also the media origin; do not append Azure's old `/public` prefix.
Keep `ABSOLUTE_URL` on `https://coolstercodes.com` for canonical and share URLs
during parallel operation. Navigation and search links remain relative.
The Azure workflow explicitly retains its own Azure media base.

Publication dereferences generated CSS/JS symlinks, refreshes delivery metadata,
uploads static dependencies before HTML, and waits for CloudFront invalidation.
It never uses `--delete` or uploads to the media bucket. S3 publication is not
atomic; a failed multi-object update may need a release-artifact rollback.
Removed pages remain until an explicit reviewed stale-site cleanup.

Extensionless article/page paths map to `.html`, `/tags` maps to its directory
index, and page trailing slashes redirect without dropping query strings.
Missing objects return HTTP 404, never an SPA homepage fallback with HTTP 200.
Unversioned HTML/CSS/JS/search JSON have a short cache lifetime; no unversioned
media is marked immutable.

## GitHub Actions

Sign in locally with `gh auth login` to configure the repository.
Verify this repository's actual OIDC subject format before enabling the role.
For repositories with legacy default subjects, the production branch subject is:

```text
repo:pjohnst5/CoolsterCodes:ref:refs/heads/main
```

Repositories using immutable owner/repository IDs have a different subject.
Check the repository OIDC settings (including custom subject configuration);
do not substitute an unverified example. Then:

```sh
python3 scripts/aws-infra.py plan --subject '<verified-exact-branch-subject>'
python3 scripts/aws-infra.py apply --change-set '<reviewed-change-set-ARN>'
python3 scripts/aws-infra.py outputs
```

The helper reuses an existing account-level GitHub OIDC provider. The deployment
role trusts only the configured exact subject and `sts.amazonaws.com` audience.
It can list/read/write only the site bucket and invalidate this distribution;
it cannot administer infrastructure or delete media.

This project's organization guardrails require S3 requests in `us-east-2`.
When using the IAM policy simulator, include the context entry
`aws:RequestedRegion=us-east-2`; omitting the request's region can produce an
organizational `explicitDeny` even though the correctly regionalized request is allowed.

Set these GitHub Actions **variables**, not access key secrets, using the outputs:

| Variable | Value |
| --- | --- |
| `AWS_REGION` | `us-east-2` |
| `AWS_SITE_BUCKET` | `SiteBucket` |
| `AWS_DISTRIBUTION_ID` | `DistributionId` |
| `AWS_MEDIA_BASE_URL` | `SiteURL` |
| `AWS_DEPLOY_ROLE_ARN` | `DeploymentRoleArn` |

`ci.yaml` runs the reusable Go/CSS/lint/image/AWS checks for every PR targeting
`main`. PRs cannot publish to AWS or obtain its publishing credentials.

`deploy-aws.yaml` runs those checks and automatically publishes on every push to
`main`, including merged PRs. Publishing requires every check to pass. Manual
dispatch from `main` remains available for republishing; other branches cannot
publish. The workflow saves a dereferenced `site.tar.gz` artifact before obtaining
short-lived OIDC credentials, and AWS deployments are serialized.

Before enabling automatic publication, configure the exact main-only OIDC
subject above and remove the temporary migration-branch trust. GitHub requires
the workflow on the default branch before manual dispatch is available.

The separate Azure deployment remains enabled on `main` while the custom domain
still uses Azure. Disable Azure publication separately during the agreed cutover;
enabling AWS publication does not delete or disable any Azure resources.

## Verification and rollback

Run `make test vet lint check-aws`, `actionlint`, and:

```sh
python3 scripts/aws-infra.py render > /tmp/coolstercodes-site.yaml
cfn-lint /tmp/coolstercodes-site.yaml infra/aws/budget.yaml
```

For CI, the template validator is pinned in `infra/aws/requirements-dev.txt`.
Also run the existing CSS consistency check before publishing CSS changes.

Verify the actual CloudFront hostname: homepage, article, about, tag index/tag,
search, CSS/JS, logos, PDF embedding, videos and seeking, HTTP-to-HTTPS redirects,
trailing-slash redirects with queries, missing-page/media 404s, correct headers,
and unauthenticated S3 rejection. Verify every published media key/hash, not just
one image. Ensure newly generated output no longer requests Azure media.

For rollback, download a known-good `site.tar.gz` release artifact, inspect it,
extract it into a fresh release directory, set `TARGET_DIR` to that directory,
and run `make deploy-aws`. This republishes the complete saved release and
invalidates CloudFront. S3 object versioning is supplementary recovery, not an
automatic consistent multi-file rollback.

## Custom-domain cutover

The authoritative DNS provider is Namecheap. Keep its nameservers and existing
email records; neither Route 53 nor Cloudflare is required. Preserve the current
`@` and `www` record types, targets, and TTLs before changing web traffic. A resolved
Azure IP is not a reliable replacement for an existing ALIAS target.

### Request and validate the certificate

CloudFront requires an ACM certificate in **us-east-1**, even though the hosting
stack and buckets remain in us-east-2. This account's organization policy permits
ACM there but denies CloudFormation operations there, so request the certificate
directly through ACM rather than creating a Virginia CloudFormation stack.

Check for an existing certificate before requesting another:

```sh
aws acm list-certificates --region us-east-1
aws acm request-certificate \
  --region us-east-1 \
  --domain-name coolstercodes.com \
  --subject-alternative-names www.coolstercodes.com \
  --validation-method DNS \
  --key-algorithm RSA_2048 \
  --options CertificateTransparencyLoggingPreference=ENABLED,Export=DISABLED \
  --tags Key=Project,Value=CoolsterCodes Key=Purpose,Value=CloudFrontDomain
aws acm describe-certificate --region us-east-1 --certificate-arn '<certificate ARN>'
```

In Namecheap, open **Domain List > Manage > Advanced DNS** and add the CNAME
records in `DomainValidationOptions[].ResourceRecord`. In the **Host** field,
omit the trailing `.coolstercodes.com`; Namecheap appends it. For the www
validation record, keep the `.www` part of the host. Leave these CNAME records
in place for automatic certificate renewal. Do not change `@` or `www` yet.

Wait for the certificate status to become `ISSUED`:

```sh
aws acm wait certificate-validated --region us-east-1 --certificate-arn '<certificate ARN>'
```

### Configure CloudFront before changing traffic

```sh
python3 scripts/aws-infra.py plan \
  --domain coolstercodes.com \
  --certificate-arn '<issued us-east-1 certificate ARN>'
python3 scripts/aws-infra.py apply --change-set '<reviewed-change-set-ARN>'
```

The template adds both hostnames to the existing distribution, uses SNI with a
TLS 1.2 minimum, and redirects www to the canonical apex while preserving paths
and queries. Later infrastructure updates preserve the domain and certificate
parameters when those flags are omitted, just as they preserve GitHub settings.
`SiteURL` becomes the canonical domain; `CloudFrontURL` remains available for
pre-cutover checks and recovery.

Wait for CloudFront to finish deploying. Verify both custom hostnames against
the distribution before DNS cutover, including certificate validity, www
redirects, article/tag routing, and media responses.

### Switch only the web records

In Namecheap **Advanced DNS**, replace the existing conflicting web records with:

| Type | Host | Value | TTL |
| --- | --- | --- | --- |
| ALIAS | `@` | The distribution's `<name>.cloudfront.net` hostname | 5 minutes |
| CNAME | `www` | The same distribution hostname | Automatic |

Use the hostname, not `https://` or a path. Do not use a root CNAME or copy
CloudFront IP addresses into A records. Remove any conflicting A/AAAA/redirect
records for those two web names, but retain email, SPF/DKIM/DMARC, validation,
and unrelated subdomain records. Do not change the domain's nameservers.

Verify authoritative and public DNS, then check HTTPS on the apex and www,
query-preserving redirects, real 404s, search, images, PDFs and video ranges.
An empty DNS answer can be negatively cached during record changes; its lifetime
comes from the zone's SOA and can exceed the five-minute ALIAS TTL. If authoritative
answers are correct, wait or use the public resolver's cache-refresh tool rather
than repeatedly changing DNS. A per-command DNS-over-HTTPS resolver can verify
the public result without flushing a shared machine's DNS cache.

Leave `AWS_MEDIA_BASE_URL` on the generated CloudFront hostname during cutover.
Only after DNS reaches AWS, set it to `https://coolstercodes.com` and publish a
fresh production build; changing it earlier can send media requests to Azure.
For local authoring, update `MEDIA_BASE_URL` to the same permanent URL.

If the cutover fails, restore the saved Namecheap web records. If generated
pages already use the permanent media hostname, first restore a known-good
release using the generated CloudFront media base. Leave the AWS aliases and
certificate attached while investigating; no Azure resources need deletion.

## Azure retirement remains separate

Retain the Azure deployment and rollback path until the custom domain is
accepted. Removing Azure workflows, credentials, and resources is a separate,
explicit cleanup, not part of changing DNS.

Old Azure blob URLs may have external consumers. Agree on a compatibility
period before deleting Azure storage, even after this blog uses AWS exclusively.
Deleting CloudFormation stacks retains the S3 buckets and their versioned data;
retained buckets still incur costs. Final deletion is a separate reviewed,
destructive operation and must include historical versions deliberately.
