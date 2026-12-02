# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Teaches the File doctype to read S3-backed files.

Frappe reads file bytes from disk in ``File.get_content``, which email attachments, Data Import
and image optimisation all go through. For an S3-backed file that path is a URL, so the bytes
are fetched from the bucket instead.
"""

from __future__ import annotations

import filetype
from frappe.core.doctype.file.file import FILE_ENCODING_OPTIONS, OLE_FILE_SIGNATURE

from crm.storage import s3


class S3FileMixin:
	@property
	def s3_key(self) -> str | None:
		return s3.key_from_url(self.file_url)

	def get_content(self, encodings=None) -> bytes | str:
		# a new File still carries its uploaded content; folders and local files are Frappe's
		if self.is_folder or self.get("content") or not self.s3_key:
			return super().get_content(encodings)

		content = s3.download_bytes(self.s3_key)
		# same decoding rule as File.get_content: text files come back as str
		if not filetype.guess(content) and not content.startswith(OLE_FILE_SIGNATURE):
			for encoding in encodings or FILE_ENCODING_OPTIONS:
				try:
					content = content.decode(encoding)
					break
				except UnicodeDecodeError:
					continue

		self._content = content
		return content

	def exists_on_disk(self) -> bool:
		if self.s3_key:
			return s3.object_exists(self.s3_key)
		return super().exists_on_disk()
