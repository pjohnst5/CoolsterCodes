#!/usr/bin/env bash
set -euo pipefail

: "${SITE_BUCKET:?Set SITE_BUCKET from the CloudFormation outputs}"
: "${DISTRIBUTION_ID:?Set DISTRIBUTION_ID from the CloudFormation outputs}"
: "${TARGET_DIR:?Set TARGET_DIR to a clean production build or restored release artifact}"
: "${MEDIA_BASE_URL:?Set MEDIA_BASE_URL to the deployed media origin}"

if [ ! -f "$TARGET_DIR/index.html" ] || [ ! -f "$TARGET_DIR/content/index.json" ]; then
  echo "Missing built homepage/search index in TARGET_DIR; refusing to publish." >&2
  exit 1
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 "$ROOT/scripts/validate-site.py" --target "$TARGET_DIR" --media-base "$MEDIA_BASE_URL"

export AWS_PAGER=""
SITE_CACHE="public, max-age=60, must-revalidate"

# Copy rather than sync so metadata-only changes are published as well.
# Static dependencies land before HTML; media is never touched by this command.
aws s3 cp "$TARGET_DIR/" "s3://$SITE_BUCKET/" \
  --recursive --follow-symlinks --exclude "*" --include "content/*" \
  --exclude "content/articles/*" --exclude "content/pages/*" --exclude "content/images/*" \
  --exclude "*.html" --exclude "*.DS_Store" \
  --cache-control "$SITE_CACHE" --only-show-errors

aws s3 cp "$TARGET_DIR/" "s3://$SITE_BUCKET/" \
  --recursive --follow-symlinks --exclude "*" --include "*.html" \
  --exclude "content/articles/*" --exclude "content/pages/*" --exclude "content/images/*" \
  --exclude "*.DS_Store" --content-type "text/html; charset=utf-8" \
  --cache-control "$SITE_CACHE" --only-show-errors

aws s3 cp "$TARGET_DIR/" "s3://$SITE_BUCKET/" \
  --recursive --exclude "*" --include "robots.txt" --include "sitemap.xml" \
  --cache-control "$SITE_CACHE" --only-show-errors

invalidation=$(aws cloudfront create-invalidation \
  --distribution-id "$DISTRIBUTION_ID" --paths "/*" --query "Invalidation.Id" --output text)
aws cloudfront wait invalidation-completed --distribution-id "$DISTRIBUTION_ID" --id "$invalidation"
printf 'Published %s to s3://%s/ and completed invalidation %s\n' "$TARGET_DIR" "$SITE_BUCKET" "$invalidation"
