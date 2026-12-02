#!/usr/bin/env bash
# Create the CRM site once the stack is running (scripts/start.sh).
#
#   deploy/aws/scripts/new-site.sh
#   USE_RDS=1 deploy/aws/scripts/new-site.sh
#
# Then, only when moving an existing site whose files are still on local disk:
#   docker compose -f compose.aws.yml exec backend \
#     bench --site $SITE_NAME execute crm.storage.migrate.migrate_local_files_to_s3
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
cd "$here"

env_file="$(mktemp)"
trap 'rm -f "$env_file"' EXIT
[ -f /etc/kenbright-crm.env ] && cat /etc/kenbright-crm.env >>"$env_file"
[ -f .env ] && cat .env >>"$env_file"
set -a
# shellcheck disable=SC1090
. "$env_file"
set +a

: "${SITE_NAME:?set SITE_NAME}"
: "${ADMIN_PASSWORD:?set ADMIN_PASSWORD}"
: "${DB_PASSWORD:?set DB_PASSWORD (the RDS master password when USE_RDS=1)}"

profiles=()
[ -z "${USE_RDS:-}" ] && profiles+=(--profile local-db)
[ -z "${NO_HTTPS:-}" ] && profiles+=(--profile https)
compose=(docker compose -f compose.aws.yml --env-file "$env_file" "${profiles[@]}")
bench=("${compose[@]}" exec -T backend bench)

"${bench[@]}" new-site "${SITE_NAME}" \
	--mariadb-user-host-login-scope='%' \
	--db-root-username "${DB_ROOT_USER:-root}" \
	--db-root-password "${DB_PASSWORD}" \
	--admin-password "${ADMIN_PASSWORD}" \
	--install-app crm \
	--set-default

# links in emails and notifications
scheme=https
[ -n "${NO_HTTPS:-}" ] && scheme="${PUBLIC_SCHEME:-https}"
"${bench[@]}" --site "${SITE_NAME}" set-config host_name "${scheme}://${DOMAIN:-$SITE_NAME}"
# the daily S3 backup is a scheduled job
"${bench[@]}" --site "${SITE_NAME}" enable-scheduler

if [ -n "${CRM_S3_BUCKET:-}" ]; then
	echo "files will be stored in s3://${CRM_S3_BUCKET}/${CRM_S3_KEY_PREFIX:-crm}/${SITE_NAME}/"
else
	echo "warning: CRM_S3_BUCKET is not set, files will be stored on the instance disk"
fi
echo "open https://${DOMAIN:-$SITE_NAME}/crm (user: Administrator)"
