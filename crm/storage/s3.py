# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Amazon S3 storage for CRM file attachments and backups.

S3 storage switches on when a bucket is configured. Every setting can come from the
site config (``bench --site <site> set-config <key> <value>``, or common_site_config.json
for all sites), falling back to the environment so a container can be configured
without touching the site:

	site config key        environment variable       notes
	---------------------  -------------------------  --------------------------------------
	s3_bucket              CRM_S3_BUCKET              required, turns S3 storage on
	s3_region              AWS_REGION                 or AWS_DEFAULT_REGION
	s3_key_prefix          CRM_S3_KEY_PREFIX          default "crm"
	s3_endpoint_url        CRM_S3_ENDPOINT_URL        MinIO / LocalStack / S3-compatible
	s3_access_key_id       AWS_ACCESS_KEY_ID          optional, prefer an IAM role
	s3_secret_access_key   AWS_SECRET_ACCESS_KEY
	s3_kms_key_id          CRM_S3_KMS_KEY_ID          SSE-KMS; SSE-S3 (AES256) otherwise
	s3_url_expiry          CRM_S3_URL_EXPIRY          presigned URL lifetime, default 3600s

Leave the access keys unset on AWS: boto3 then uses the instance profile / task role.

Objects are keyed ``<prefix>/<site>/<files|private/files>/<hash>/<name>``. A file's
``file_url`` is a site-relative download endpoint (``/api/method/crm.storage.api.download?key=...``)
that checks Frappe permissions and then redirects to a short-lived presigned URL, so the
bucket itself stays private.
"""

from __future__ import annotations

import functools
import mimetypes
import os
import re
from dataclasses import dataclass
from urllib.parse import quote

import frappe

DOWNLOAD_PATH = "/api/method/crm.storage.api.download"
URL_PREFIX = f"{DOWNLOAD_PATH}?key="

# Opened in the browser rather than downloaded. Mirrors what Frappe serves inline
# for /private/files; anything else is sent as an attachment.
INLINE_TYPES = ("image/", "audio/", "video/", "application/pdf", "text/plain")

_UNSAFE_KEY_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class S3Config:
	bucket: str
	region: str | None
	key_prefix: str
	endpoint_url: str | None
	access_key_id: str | None
	secret_access_key: str | None
	kms_key_id: str | None
	url_expiry: int


def _setting(conf_key: str, *env_keys: str, default=None):
	value = frappe.conf.get(conf_key)
	if value not in (None, ""):
		return value
	for env_key in env_keys:
		if os.environ.get(env_key):
			return os.environ[env_key]
	return default


def get_config() -> S3Config | None:
	"""The active S3 configuration, or None when S3 storage is off for this site."""
	bucket = _setting("s3_bucket", "CRM_S3_BUCKET")
	if not bucket:
		return None

	return S3Config(
		bucket=bucket,
		region=_setting("s3_region", "AWS_REGION", "AWS_DEFAULT_REGION"),
		key_prefix=str(_setting("s3_key_prefix", "CRM_S3_KEY_PREFIX", default="crm")).strip("/"),
		endpoint_url=_setting("s3_endpoint_url", "CRM_S3_ENDPOINT_URL"),
		# the env fallbacks for keys are boto3's own, so they are not repeated here
		access_key_id=frappe.conf.get("s3_access_key_id") or None,
		secret_access_key=frappe.conf.get("s3_secret_access_key") or None,
		kms_key_id=_setting("s3_kms_key_id", "CRM_S3_KMS_KEY_ID"),
		url_expiry=int(_setting("s3_url_expiry", "CRM_S3_URL_EXPIRY", default=3600)),
	)


def is_enabled() -> bool:
	return get_config() is not None


@functools.lru_cache(maxsize=8)
def _client(
	region: str | None,
	endpoint_url: str | None,
	access_key_id: str | None,
	secret_access_key: str | None,
):
	import boto3
	from botocore.config import Config

	return boto3.client(
		"s3",
		region_name=region,
		endpoint_url=endpoint_url,
		aws_access_key_id=access_key_id,
		aws_secret_access_key=secret_access_key,
		# SigV4 is what presigned URLs need in every region; virtual-hosted style
		# unless a custom endpoint (MinIO, LocalStack) wants path style
		config=Config(
			signature_version="s3v4",
			s3={"addressing_style": "path" if endpoint_url else "virtual"},
			retries={"max_attempts": 5, "mode": "standard"},
		),
	)


def get_client(config: S3Config | None = None):
	config = config or get_config()
	if not config:
		frappe.throw(frappe._("S3 storage is not configured: set s3_bucket in site config"))
	return _client(config.region, config.endpoint_url, config.access_key_id, config.secret_access_key)


# ---------- keys and URLs ----------


def safe_key_segment(name: str) -> str:
	"""Reduce a file name to URL-safe characters.

	Frappe unquotes ``file_url`` when a File is inserted, so a key carrying ``%20`` would stop
	matching the URL stored on copies of that file. Keeping keys to ``[A-Za-z0-9._-]`` makes
	quoting a no-op. The original name stays on the File record and in Content-Disposition.
	"""
	stem, ext = os.path.splitext(name or "")
	stem = _UNSAFE_KEY_CHARS.sub("-", stem).strip("-.") or "file"
	ext = _UNSAFE_KEY_CHARS.sub("", ext)
	return f"{stem[:150]}{ext[:20]}"


def site_root(config: S3Config | None = None, site: str | None = None) -> str:
	config = config or get_config()
	site = safe_key_segment(site or frappe.local.site)
	return f"{config.key_prefix}/{site}" if config.key_prefix else site


def build_file_key(
	file_name: str,
	content_hash: str | None,
	is_private: bool,
	config: S3Config | None = None,
	site: str | None = None,
) -> str:
	# `private/files` keeps the visibility readable in the key, and keeps code that looks for
	# "private/files" in a URL (e.g. the activity log's lock icon) working unchanged
	folder = "private/files" if is_private else "files"
	bucket_dir = (content_hash or frappe.generate_hash(length=16))[:16]
	return f"{site_root(config, site)}/{folder}/{bucket_dir}/{safe_key_segment(file_name)}"


def url_for(key: str) -> str:
	return f"{URL_PREFIX}{key}"


def key_from_url(file_url: str | None) -> str | None:
	"""The S3 key behind a CRM storage URL, or None for any other URL."""
	if not file_url or not file_url.startswith(URL_PREFIX):
		return None
	key = file_url[len(URL_PREFIX) :].split("&", 1)[0]
	return key or None


def is_storage_url(file_url: str | None) -> bool:
	return key_from_url(file_url) is not None


def is_site_file_url(file_url: str | None) -> bool:
	"""True for a file this site hosts, on local disk or in S3."""
	return bool(file_url) and (
		file_url.startswith(("/files/", "/private/files/")) or is_storage_url(file_url)
	)


# ---------- object operations ----------


def _encryption_args(config: S3Config) -> dict:
	if config.kms_key_id:
		return {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": config.kms_key_id}
	return {"ServerSideEncryption": "AES256"}


def upload_bytes(key: str, content: bytes, file_name: str | None = None) -> None:
	config = get_config()
	content_type = mimetypes.guess_type(file_name or key)[0] or "application/octet-stream"
	get_client(config).put_object(
		Bucket=config.bucket,
		Key=key,
		Body=content,
		ContentType=content_type,
		**_encryption_args(config),
	)


def upload_path(key: str, path: str, content_type: str | None = None, tagging: str | None = None) -> None:
	"""Multipart-capable upload from disk, for backups and migrations of large files."""
	config = get_config()
	extra = {"ContentType": content_type or mimetypes.guess_type(path)[0] or "application/octet-stream"}
	extra.update(_encryption_args(config))
	if tagging:
		extra["Tagging"] = tagging
	get_client(config).upload_file(path, config.bucket, key, ExtraArgs=extra)


def download_bytes(key: str) -> bytes:
	config = get_config()
	return get_client(config).get_object(Bucket=config.bucket, Key=key)["Body"].read()


def object_exists(key: str) -> bool:
	from botocore.exceptions import ClientError

	config = get_config()
	try:
		get_client(config).head_object(Bucket=config.bucket, Key=key)
		return True
	except ClientError as e:
		if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
			return False
		raise


def delete_object(key: str) -> None:
	config = get_config()
	get_client(config).delete_object(Bucket=config.bucket, Key=key)


def content_disposition(file_name: str, as_attachment: bool) -> str:
	kind = "attachment" if as_attachment else "inline"
	ascii_name = file_name.encode("ascii", "ignore").decode().replace('"', "") or "file"
	return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file_name)}"


def presigned_url(key: str, file_name: str | None = None, as_attachment: bool | None = None) -> str:
	config = get_config()
	file_name = file_name or key.rsplit("/", 1)[-1]
	content_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
	if as_attachment is None:
		as_attachment = not content_type.startswith(INLINE_TYPES)

	return get_client(config).generate_presigned_url(
		"get_object",
		Params={
			"Bucket": config.bucket,
			"Key": key,
			"ResponseContentType": content_type,
			"ResponseContentDisposition": content_disposition(file_name, as_attachment),
		},
		ExpiresIn=config.url_expiry,
	)
