# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

"""Pure unit tests for S3 key and URL handling. No DB, no network, no bucket."""

from __future__ import annotations

from frappe.tests import UnitTestCase

from crm.storage import s3

CONFIG = s3.S3Config(
	bucket="bucket",
	region="eu-west-1",
	key_prefix="crm",
	endpoint_url=None,
	access_key_id=None,
	secret_access_key=None,
	kms_key_id=None,
	url_expiry=3600,
)


class S3KeyTest(UnitTestCase):
	def test_private_key_layout(self):
		key = s3.build_file_key("Contract.pdf", "abcdef0123456789ffff", True, CONFIG, "crm.example.com")
		self.assertEqual(key, "crm/crm.example.com/private/files/abcdef0123456789/Contract.pdf")

	def test_public_key_layout(self):
		key = s3.build_file_key("logo.png", "0123456789abcdef", False, CONFIG, "site1")
		self.assertEqual(key, "crm/site1/files/0123456789abcdef/logo.png")

	def test_key_is_url_safe(self):
		# Frappe unquotes file_url on insert, so keys must survive that unchanged
		key = s3.build_file_key("Q3 report (final) — v2.pdf", "h" * 16, True, CONFIG, "site1")
		name = key.rsplit("/", 1)[-1]
		self.assertRegex(name, r"^[A-Za-z0-9._-]+$")
		self.assertTrue(name.endswith(".pdf"))

	def test_unnamed_file_still_gets_a_name(self):
		self.assertEqual(s3.safe_key_segment("???"), "file")
		self.assertEqual(s3.safe_key_segment("@@.png"), "file.png")


class S3UrlTest(UnitTestCase):
	def test_round_trip(self):
		key = "crm/site1/files/0123456789abcdef/logo.png"
		self.assertEqual(s3.key_from_url(s3.url_for(key)), key)

	def test_extra_query_params_are_ignored(self):
		url = s3.url_for("crm/site1/files/x/a.png") + "&download=1"
		self.assertEqual(s3.key_from_url(url), "crm/site1/files/x/a.png")

	def test_other_urls_have_no_key(self):
		for url in (None, "", "/files/a.png", "/private/files/a.pdf", "https://example.com/a.png"):
			self.assertIsNone(s3.key_from_url(url))

	def test_site_file_url(self):
		self.assertTrue(s3.is_site_file_url("/files/a.png"))
		self.assertTrue(s3.is_site_file_url("/private/files/a.pdf"))
		self.assertTrue(s3.is_site_file_url(s3.url_for("crm/s/files/x/a.png")))
		self.assertFalse(s3.is_site_file_url("https://api.twilio.com/recording.mp3"))
		self.assertFalse(s3.is_site_file_url(None))

	def test_private_marker_survives_in_url(self):
		# crm.api.activities flags attachments as private by looking for "private/files"
		key = s3.build_file_key("a.pdf", "h" * 16, True, CONFIG, "site1")
		self.assertIn("private/files", s3.url_for(key))


class ContentDispositionTest(UnitTestCase):
	def test_non_ascii_names_use_rfc5987(self):
		header = s3.content_disposition("Résumé.pdf", as_attachment=True)
		self.assertTrue(header.startswith("attachment; "))
		self.assertIn("filename*=UTF-8''R%C3%A9sum%C3%A9.pdf", header)

	def test_inline(self):
		self.assertTrue(s3.content_disposition("a.png", as_attachment=False).startswith("inline; "))
