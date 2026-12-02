# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Move files a site already has on local disk into S3.

	bench --site <site> execute crm.storage.migrate.migrate_local_files_to_s3
	bench --site <site> execute crm.storage.migrate.migrate_local_files_to_s3 --kwargs "{'delete_local': True}"

Safe to re-run: only File records whose URL still points at /files or /private/files are
touched. After uploading, every reference to an old URL is rewritten: Attach / Attach Image
fields, Single doctype values, and file links embedded in text and HTML fields (notes, emails,
comments). Local copies are kept unless ``delete_local`` is passed, so a run can be checked
before anything is removed.
"""

from __future__ import annotations

import os
import re
from urllib.parse import unquote

import frappe
from frappe.utils import get_files_path

from crm.storage import s3

ATTACH_FIELDTYPES = ("Attach", "Attach Image")
TEXT_FIELDTYPES = ("Text Editor", "HTML Editor", "Markdown Editor", "Text", "Small Text", "Long Text")
# logs and history: rewriting them gains nothing and they can be very large
SKIP_DOCTYPES = {
	"File",
	"Version",
	"Deleted Document",
	"Error Log",
	"Access Log",
	"Activity Log",
	"Scheduled Job Log",
	"Email Queue",
	"Email Queue Recipient",
	"Data Import Log",
}
LOCAL_URL_PATTERN = re.compile(r"(?:/private)?/files/[^\s\"'<>()?#]+")


def migrate_local_files_to_s3(delete_local: bool = False, batch_size: int = 100) -> dict:
	if not s3.is_enabled():
		frappe.throw("S3 storage is not configured: set s3_bucket in site config first")

	url_map: dict[str, str] = {}
	migrated_paths: list[str] = []
	missing = 0

	files = frappe.get_all(
		"File",
		filters={"is_folder": 0, "file_url": ["like", "%/files/%"]},
		fields=["name", "file_url", "file_name", "content_hash", "thumbnail_url"],
		order_by="creation asc",
	)
	files = [f for f in files if f.file_url.startswith(("/files/", "/private/files/"))]
	print(f"{len(files)} local file records to migrate")

	for i, f in enumerate(files, 1):
		new_url = url_map.get(f.file_url) or _upload_local(f.file_url, f.file_name, f.content_hash)
		if not new_url:
			missing += 1
			continue
		url_map[f.file_url] = new_url

		values = {"file_url": new_url}
		if f.thumbnail_url and f.thumbnail_url.startswith(("/files/", "/private/files/")):
			thumbnail_url = url_map.get(f.thumbnail_url) or _upload_local(f.thumbnail_url, None, None)
			if thumbnail_url:
				url_map[f.thumbnail_url] = thumbnail_url
				values["thumbnail_url"] = thumbnail_url
		frappe.db.set_value("File", f.name, values, update_modified=False)

		if i % batch_size == 0:
			frappe.db.commit()
			print(f"  {i}/{len(files)}")

	frappe.db.commit()
	print(f"uploaded {len(url_map)} objects ({missing} records had no file on disk)")

	updated = rewrite_references(url_map)
	frappe.db.commit()
	print(f"rewrote {updated} references to migrated files")

	if delete_local:
		for old_url in url_map:
			path = _local_path(old_url)
			if path and os.path.exists(path):
				os.remove(path)
				migrated_paths.append(path)
		print(f"deleted {len(migrated_paths)} local files")

	return {"migrated": len(url_map), "missing": missing, "references": updated}


def _local_path(file_url: str) -> str | None:
	is_private = file_url.startswith("/private/files/")
	name = file_url.split("/files/", 1)[1]
	if ".." in name.split("/"):
		return None
	return get_files_path(*name.split("/"), is_private=is_private)


def _upload_local(file_url: str, file_name: str | None, content_hash: str | None) -> str | None:
	path = _local_path(file_url)
	if not path or not os.path.exists(path):
		return None
	key = s3.build_file_key(
		file_name or os.path.basename(path),
		content_hash,
		file_url.startswith("/private/files/"),
	)
	s3.upload_path(key, path)
	return s3.url_for(key)


def rewrite_references(url_map: dict[str, str]) -> int:
	"""Point every stored reference to an old local URL at its S3 URL."""
	if not url_map:
		return 0

	def replace_in_text(text: str) -> str:
		def swap(match: re.Match) -> str:
			found = match.group(0)
			return url_map.get(found) or url_map.get(unquote(found)) or found

		return LOCAL_URL_PATTERN.sub(swap, text)

	updated = 0
	for doctype, fieldname, fieldtype in _fields_to_rewrite():
		table = f"tab{doctype}"
		rows = frappe.db.sql(
			f"select name, `{fieldname}` as value from `{table}` where `{fieldname}` like %s",
			("%/files/%",),
			as_dict=True,
		)
		for row in rows:
			if fieldtype in ATTACH_FIELDTYPES:
				new_value = url_map.get(row.value)
			else:
				new_value = replace_in_text(row.value)
			if new_value and new_value != row.value:
				frappe.db.sql(
					f"update `{table}` set `{fieldname}` = %s where name = %s",
					(new_value, row.name),
				)
				updated += 1

	singles = frappe.db.sql(
		"select doctype, field, value from `tabSingles` where value like %s", ("%/files/%",), as_dict=True
	)
	for row in singles:
		new_value = url_map.get(row.value) or replace_in_text(row.value)
		if new_value != row.value:
			frappe.db.sql(
				"update `tabSingles` set value = %s where doctype = %s and field = %s",
				(new_value, row.doctype, row.field),
			)
			updated += 1

	frappe.clear_cache()
	return updated


def _fields_to_rewrite() -> list[tuple[str, str, str]]:
	fieldtypes = ATTACH_FIELDTYPES + TEXT_FIELDTYPES
	fields = set()
	for source in ("DocField", "Custom Field"):
		parent_key = "parent" if source == "DocField" else "dt"
		for row in frappe.get_all(
			source,
			filters={"fieldtype": ["in", fieldtypes]},
			fields=[f"{parent_key} as doctype", "fieldname", "fieldtype"],
		):
			fields.add((row.doctype, row.fieldname, row.fieldtype))

	# only real tables: singles live in tabSingles, virtual doctypes have no table
	real = set(
		frappe.get_all(
			"DocType",
			filters={"issingle": 0, "is_virtual": 0},
			pluck="name",
		)
	)
	return sorted(
		f for f in fields if f[0] in real and f[0] not in SKIP_DOCTYPES and frappe.db.has_column(f[0], f[1])
	)
