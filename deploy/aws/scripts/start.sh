#!/usr/bin/env bash
# Start (or update) the stack on the EC2 host.
#
#   deploy/aws/scripts/start.sh            # local MariaDB + HTTPS via Caddy
#   USE_RDS=1 deploy/aws/scripts/start.sh  # database on RDS (DB_HOST set in .env)
#   NO_HTTPS=1 deploy/aws/scripts/start.sh # TLS terminated by a load balancer
#
# Pulls the image from ECR when CRM_IMAGE points there, then runs migrations so an image
# update is a single command.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
cd "$here"

# values the CloudFormation stack wrote (bucket, region, image), overridden by .env
env_file="$(mktemp)"
trap 'rm -f "$env_file"' EXIT
[ -f /etc/kenbright-crm.env ] && cat /etc/kenbright-crm.env >>"$env_file"
[ -f .env ] && cat .env >>"$env_file"
set -a
# shellcheck disable=SC1090
. "$env_file"
set +a

profiles=()
[ -z "${USE_RDS:-}" ] && profiles+=(--profile local-db)
if [ -z "${NO_HTTPS:-}" ]; then
	profiles+=(--profile https)
	export HTTP_BIND="${HTTP_BIND:-127.0.0.1:8080}"
fi

if [[ "${CRM_IMAGE:-}" == *.dkr.ecr.*.amazonaws.com/* ]]; then
	registry="${CRM_IMAGE%%/*}"
	aws ecr get-login-password --region "$(echo "$registry" | cut -d. -f4)" |
		docker login --username AWS --password-stdin "$registry"
	export PULL_POLICY=always
fi

compose=(docker compose -f compose.aws.yml --env-file "$env_file" "${profiles[@]}")
"${compose[@]}" up -d --remove-orphans

if "${compose[@]}" exec -T backend test -d "sites/${SITE_NAME}"; then
	"${compose[@]}" exec -T backend bench --site "${SITE_NAME}" migrate
else
	echo "site ${SITE_NAME} does not exist yet: run deploy/aws/scripts/new-site.sh"
fi
