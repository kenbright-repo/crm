# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""The URL every S3-backed File points at.

Checks access the way Frappe does for /files and /private/files (public files for anyone,
private files for users who can read a File record carrying the URL), then redirects to a
short-lived presigned S3 URL. The 302 is not cached, so an expired URL is never replayed.
"""

from __future__ import annotations

import frappe
from frappe import _

from crm.storage import s3


@frappe.whitelist(allow_guest=True, methods=["GET"])
def download(key: str, download: str | None = None):
	if not s3.is_enabled():
		raise frappe.DoesNotExistError(_("File storage is not configured"))

	files = frappe.get_all(
		"File",
		filters={"file_url": s3.url_for(key), "is_folder": 0},
		fields=["name", "file_name", "is_private"],
	)
	if not files:
		raise frappe.DoesNotExistError(_("File not found"))

	file = next((f for f in files if not f.is_private), None)
	if not file:
		if frappe.session.user == "Guest":
			raise frappe.PermissionError(_("You need to be logged in to access this file"))
		# a file can be attached to several documents; reading any one of them is enough
		file = next((f for f in files if frappe.get_doc("File", f.name).is_downloadable()), None)
		if not file:
			raise frappe.PermissionError(_("You do not have permission to access this file"))

	as_attachment = True if download and download not in ("0", "false") else None
	frappe.local.response["type"] = "redirect"
	frappe.local.response["location"] = s3.presigned_url(key, file.file_name, as_attachment=as_attachment)
