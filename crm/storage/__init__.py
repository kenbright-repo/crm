# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""File storage backends. See ``crm.storage.s3`` for configuration."""

from crm.storage.s3 import is_enabled, is_site_file_url, is_storage_url, key_from_url
