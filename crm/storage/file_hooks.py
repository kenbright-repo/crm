# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Frappe's file storage hooks (``write_file``, ``delete_file_data_content``).

``File.save_file`` hands the finished blob to the ``write_file`` hook instead of writing it to
``sites/<site>/(private/)files``, and ``File._delete_file_on_disk`` calls
``delete_file_data_content``. Both fall back to Frappe's local-disk behaviour when S3 is not
configured, so installing the app never changes where files go on its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import frappe
from frappe.core.doctype.file.utils import delete_file

from crm.storage import s3

if TYPE_CHECKING:
	from frappe.core.doctype.file.file import File


def write_file(file: File) -> dict:
	if not s3.is_enabled():
		return file.save_file_on_filesystem()

	content = file._content
	if isinstance(content, str):
		content = content.encode()
	file._content = content
	# Frappe runs this in File.write_file, which a write_file hook replaces: rejects PDFs with JS
	file.check_content()

	old_key = s3.key_from_url(file.file_url)
	key = s3.build_file_key(file.file_name, file.content_hash, file.is_private)
	s3.upload_bytes(key, content, file.file_name)
	file.file_url = s3.url_for(key)

	# an in-place rewrite (File.optimize_file) gets a new key; drop the old object once committed
	if old_key and old_key != key:
		frappe.db.after_commit.add(lambda: delete_if_unreferenced(old_key))

	return {"file_name": file.file_name, "file_url": file.file_url}


def delete_file_data_content(file: File, only_thumbnail: bool = False) -> None:
	key = s3.key_from_url(file.file_url)
	if not key:
		file.delete_file_from_filesystem(only_thumbnail=only_thumbnail)
		return

	# Frappe decides "shared or not" by content_hash, which it clears for URL-backed files, so it
	# always passes only_thumbnail=True here. Sharing is decided by file_url instead: copies of an
	# attachment (comments, email replies) reuse the same URL and so the same object.
	delete_if_unreferenced(key, exclude=file.name)
	_delete_thumbnail(file)


def delete_if_unreferenced(key: str, exclude: str | None = None) -> None:
	filters = {"file_url": s3.url_for(key)}
	if exclude:
		filters["name"] = ["!=", exclude]
	if frappe.db.exists("File", filters):
		return
	try:
		s3.delete_object(key)
	except Exception:
		# runs after commit: the record is gone either way, an orphaned object is only storage
		frappe.log_error(title=f"S3: could not delete {key}")


def _delete_thumbnail(file: File) -> None:
	thumbnail_url = file.thumbnail_url
	if not thumbnail_url:
		return
	thumbnail_key = s3.key_from_url(thumbnail_url)
	if thumbnail_key:
		if not frappe.db.exists("File", {"thumbnail_url": thumbnail_url, "name": ["!=", file.name]}):
			delete_if_unreferenced(thumbnail_key, exclude=file.name)
	else:
		delete_file(thumbnail_url)
