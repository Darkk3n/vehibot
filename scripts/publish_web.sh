#!/usr/bin/env bash
# Builds web/ against a deployed stack and publishes it to that stack's CloudFront page.
#
#   scripts/publish_web.sh <stack> <env>
#
# Reads ApiUrl, WebBucketName, WebDistributionId and WebUrl from the stack outputs, builds
# with VITE_API_URL and VITE_ENV, syncs web/dist to the bucket, invalidates CloudFront and
# checks the page answers 200. Hashed files under assets/ are cached for a year; everything
# else (index.html, favicons) is revalidated on every load. Needs pnpm and AWS credentials
# with the WebUpload/WebInvalidate grants of infra/bootstrap.yaml.
set -euo pipefail

stack="${1:?usage: publish_web.sh <stack> <env>}"
env="${2:?usage: publish_web.sh <stack> <env>}"
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

output() {
  aws cloudformation describe-stacks --stack-name "$stack" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}

api_url="$(output ApiUrl)"
bucket="$(output WebBucketName)"
distribution="$(output WebDistributionId)"
web_url="$(output WebUrl)"
for value in "$api_url" "$bucket" "$distribution" "$web_url"; do
  if [[ -z "$value" || "$value" == "None" ]]; then
    echo "Stack $stack is missing a web output (ApiUrl, WebBucketName, WebDistributionId, WebUrl)." >&2
    exit 1
  fi
done
# The bucket name ends in the account id.
if [[ -n "${GITHUB_ACTIONS:-}" ]]; then echo "::add-mask::$bucket"; fi

cd "$root/web"
pnpm install --frozen-lockfile
VITE_API_URL="$api_url" VITE_ENV="$env" pnpm build

# New assets first, then the index that points at them; old assets go last, so a page
# loaded mid-publish never references a deleted file.
aws s3 sync dist/assets "s3://$bucket/assets" --only-show-errors \
  --cache-control "public,max-age=31536000,immutable"
aws s3 sync dist "s3://$bucket" --delete --only-show-errors --exclude "assets/*" \
  --cache-control "no-cache"

aws cloudfront create-invalidation --distribution-id "$distribution" --paths "/*" \
  --query "Invalidation.Status" --output text

aws s3 sync dist/assets "s3://$bucket/assets" --delete --only-show-errors \
  --cache-control "public,max-age=31536000,immutable"

status="$(curl -sS -o /dev/null -w '%{http_code}' --retry 5 --retry-delay 10 --retry-all-errors "$web_url/")"
if [[ "$status" != "200" ]]; then
  echo "Web page $web_url/ answered $status, expected 200." >&2
  exit 1
fi
echo "Web chat published: $web_url"
