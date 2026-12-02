#!/usr/bin/env bash
# Build the production image (frappe + whatsapp + this CRM) with frappe_docker's layered
# Containerfile, and push it to ECR when ECR_REPOSITORY is set.
#
#   deploy/aws/scripts/build-image.sh                    # reads deploy/aws/.env
#   ECR_REPOSITORY=123456789012.dkr.ecr.af-south-1.amazonaws.com/kenbright-crm \
#     deploy/aws/scripts/build-image.sh
#
# Runs anywhere with Docker BuildKit: the EC2 host itself, a laptop, or CI.
# For a private CRM repo put a token in the URL (https://<token>@github.com/org/crm.git):
# apps.json goes in as a BuildKit secret, so it never lands in an image layer.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck disable=SC1091
[ -f /etc/kenbright-crm.env ] && set -a && . /etc/kenbright-crm.env && set +a
# shellcheck disable=SC1091
[ -f "$here/.env" ] && set -a && . "$here/.env" && set +a

: "${CRM_REPO_URL:?set CRM_REPO_URL to the git URL of this CRM repository}"
CRM_BRANCH="${CRM_BRANCH:-develop}"
FRAPPE_BRANCH="${FRAPPE_BRANCH:-version-16}"
WHATSAPP_BRANCH="${WHATSAPP_BRANCH:-develop}"
TAG="${IMAGE_TAG:-$(date +%Y%m%d%H%M)}"
REPO="${ECR_REPOSITORY:-kenbright-crm}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

git clone --depth 1 https://github.com/frappe/frappe_docker "$work/frappe_docker"

cat >"$work/apps.json" <<JSON
[
  {"url": "https://github.com/frappe/whatsapp", "branch": "${WHATSAPP_BRANCH}"},
  {"url": "${CRM_REPO_URL}", "branch": "${CRM_BRANCH}"}
]
JSON

DOCKER_BUILDKIT=1 docker build \
	--platform linux/amd64 \
	--build-arg=FRAPPE_PATH=https://github.com/frappe/frappe \
	--build-arg=FRAPPE_BRANCH="${FRAPPE_BRANCH}" \
	--secret=id=apps_json,src="$work/apps.json" \
	--tag="${REPO}:${TAG}" \
	--tag="${REPO}:latest" \
	--file="$work/frappe_docker/images/layered/Containerfile" \
	"$work/frappe_docker"

if [ -n "${ECR_REPOSITORY:-}" ]; then
	registry="${ECR_REPOSITORY%%/*}"
	region="$(echo "$registry" | cut -d. -f4)"
	aws ecr get-login-password --region "$region" | docker login --username AWS --password-stdin "$registry"
	docker push "${REPO}:${TAG}"
	docker push "${REPO}:latest"
fi

echo "built ${REPO}:${TAG} (also tagged latest)"
