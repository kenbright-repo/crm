# Hosting the CRM on AWS

One CloudFormation stack, one image build and two scripts get you a running CRM with
attachments and backups in Amazon S3.

```
                 ┌─────────────── EC2 (Amazon Linux 2023, Docker Compose) ───────────────┐
 browser ──443──▶│ Caddy (TLS) ─▶ nginx ─▶ gunicorn ─┬─ MariaDB (or RDS)                 │
                 │                     └─▶ socket.io  ├─ Redis cache / queue             │
                 │                       workers, scheduler (daily backup job)           │
                 └──────────────────────────────┬──────────────────────────────────────┘
                                                │ instance role (no keys in config)
                                    ┌───────────▼───────────┐
                                    │ S3 bucket (private)   │  attachments, call recordings,
                                    │ SSE, versioned, TLS   │  imports, daily DB backups
                                    └───────────────────────┘
```

## What lives where

| Data | Where | Notes |
|---|---|---|
| Attachments, images, recordings, imports | S3 `crm/<site>/files/…`, `crm/<site>/private/files/…` | served via a permission-checked redirect to a presigned URL |
| Database backups + `site_config.json` | S3 `crm/<site>/backups/<date>/` | daily; expired by a lifecycle rule (30 days by default) |
| Database | MariaDB container on the instance's encrypted EBS volume, or RDS | |
| Image | ECR repository created by the stack | |

## 1. Create the stack

Needs a default VPC in the region (every account has one unless it was deleted).

```bash
aws cloudformation deploy \
  --stack-name kenbright-crm \
  --template-file deploy/aws/cloudformation.yml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
      SiteDomain=crm.kenbright.co.ke \
      RepoUrl=https://<token>@github.com/<org>/crm.git \
      RepoBranch=develop

aws cloudformation describe-stacks --stack-name kenbright-crm --query "Stacks[0].Outputs"
```

Point a DNS **A record** for `SiteDomain` at the `PublicIp` output.

`RepoUrl` is optional. When set, the repository is cloned to `/opt/kenbright-crm` on boot.
Otherwise copy this repository to the instance yourself.

## 2. Connect, configure, build

```bash
aws ssm start-session --target <InstanceId>     # no SSH port needed
sudo su - ec2-user
cd /opt/kenbright-crm/deploy/aws
cp .env.example .env    # set ADMIN_PASSWORD and DB_PASSWORD; the stack already filled
                        # SITE_NAME, DOMAIN, CRM_S3_BUCKET, AWS_REGION, CRM_IMAGE
                        # in /etc/kenbright-crm.env
./scripts/build-image.sh                        # ~10-15 min, pushes to ECR
```

The build can also run on a laptop or in CI. Set `ECR_REPOSITORY` (stack output
`ImageRepositoryUri`) and `CRM_REPO_URL`, then run the same script.

## 3. Start and create the site

```bash
./scripts/start.sh       # MariaDB container + automatic HTTPS (Let's Encrypt via Caddy)
./scripts/new-site.sh    # creates the site, installs crm, sets host_name, enables the scheduler
```

Open `https://<SiteDomain>/crm` and log in as `Administrator`.

## Updating

Push to the repository, then on the instance:

```bash
git pull && ./scripts/build-image.sh && ./scripts/start.sh   # start.sh also runs migrate
```

## Options

| Want | Do |
|---|---|
| Managed database (RDS MariaDB) | Create the RDS instance in the same VPC and allow 3306 from the instance's security group. In `.env` set `DB_HOST`, `DB_ROOT_USER=admin` and `DB_PASSWORD`. Run both scripts with `USE_RDS=1`. |
| Load balancer / ACM certificate | Point the ALB target group at port 80 and run the scripts with `NO_HTTPS=1`. |
| Customer-managed KMS key | Set `CRM_S3_KMS_KEY_ID`, and grant the instance role `kms:Encrypt`, `kms:Decrypt` and `kms:GenerateDataKey` on the key. |
| No backups to S3 (e.g. RDS snapshots instead) | `CRM_S3_BACKUP=0` |
| Backup on demand | `docker compose -f compose.aws.yml exec backend bench --site $SITE_NAME execute crm.storage.backups.backup_to_s3` |

## Moving an existing site

Restore the database backup into the new site
(`bench --site $SITE_NAME restore <file>.sql.gz`). Copy the old `private/files` and
`public/files` into the `sites` volume, then upload them to S3 and rewrite every
reference (attach fields, singles, links inside notes and emails):

```bash
docker compose -f compose.aws.yml exec backend \
  bench --site $SITE_NAME execute crm.storage.migrate.migrate_local_files_to_s3
# once the CRM looks right, remove the local copies:
docker compose -f compose.aws.yml exec backend \
  bench --site $SITE_NAME execute crm.storage.migrate.migrate_local_files_to_s3 --kwargs "{'delete_local': True}"
```

The migration is safe to re-run: only records still pointing at `/files` or `/private/files`
are touched.

## S3 settings reference

The scripts pass S3 settings to the containers as environment variables. Outside Docker,
set the same values in site config (`bench --site <site> set-config s3_bucket <name>`).

| Site config | Environment | Default |
|---|---|---|
| `s3_bucket` | `CRM_S3_BUCKET` | unset = files stay on local disk |
| `s3_region` | `AWS_REGION` | |
| `s3_key_prefix` | `CRM_S3_KEY_PREFIX` | `crm` |
| `s3_endpoint_url` | `CRM_S3_ENDPOINT_URL` | AWS; set for MinIO / LocalStack |
| `s3_access_key_id`, `s3_secret_access_key` | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | instance role |
| `s3_kms_key_id` | `CRM_S3_KMS_KEY_ID` | SSE-S3 (AES256) |
| `s3_url_expiry` | `CRM_S3_URL_EXPIRY` | 3600 seconds |
| `s3_backup` | `CRM_S3_BACKUP` | on when a bucket is set |

S3 storage requires Frappe v16 or newer.
