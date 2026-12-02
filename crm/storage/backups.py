# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Site backups to S3.

Runs daily once S3 storage is configured (turn it off with ``s3_backup: 0`` in site config,
or ``CRM_S3_BACKUP=0``), and can be run by hand:

	bench --site <site> execute crm.storage.backups.backup_to_s3
	bench --site <site> execute crm.storage.backups.backup_to_s3 --kwargs "{'include_files': True}"

Uploads the database dump and site_config.json (it holds the encryption key, without which
stored passwords can't be decrypted after a restore) to ``<prefix>/<site>/backups/<date>/``.
Attachments already live in the bucket, so file archives are only added on request, for any
files still on local disk. Objects are tagged ``crm-backup=true`` so a bucket lifecycle rule can
expire them (the CloudFormation template in deploy/aws keeps them 30 days).
"""

from __future__ import annotations

import os

import frappe
from frappe.utils import cint, now_datetime

from crm.storage import s3

BACKUP_TAG = "crm-backup=true"


def backups_enabled() -> bool:
	if not s3.is_enabled():
		return False
	flag = frappe.conf.get("s3_backup")
	if flag is None:
		flag = os.environ.get("CRM_S3_BACKUP", "1")
	return bool(cint(flag))


def scheduled_backup() -> None:
	if backups_enabled():
		backup_to_s3()


def backup_to_s3(include_files: bool = False) -> list[str]:
	from frappe.utils.backups import new_backup

	if not s3.is_enabled():
		frappe.throw("S3 storage is not configured: set s3_bucket in site config first")

	backup = new_backup(ignore_files=not include_files, force=True)
	prefix = f"{s3.site_root()}/backups/{now_datetime().strftime('%Y-%m-%d')}"

	uploaded = []
	for path in (
		backup.backup_path_db,
		backup.backup_path_conf,
		backup.backup_path_files if include_files else None,
		backup.backup_path_private_files if include_files else None,
	):
		if not path or not os.path.exists(path):
			continue
		key = f"{prefix}/{os.path.basename(path)}"
		s3.upload_path(key, path, content_type="application/octet-stream", tagging=BACKUP_TAG)
		uploaded.append(key)

	return uploaded
