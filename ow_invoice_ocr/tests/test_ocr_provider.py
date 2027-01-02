import base64
import importlib.util
import re

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tools.misc import file_path

from .common import SAMPLE, OcrCommon, ok_resp


@tagged("post_install", "-at_install")
class TestOcrProvider(OcrCommon):
    def test_defaults_follow_type(self):
        self.assertEqual(self.provider.base_url, "https://openrouter.ai/api/v1")
        with Form(self.env["ow.ocr.provider"].sudo()) as form:
            form.name = "Mistral"
            form.api_key = "sk-openrouter"
            form.provider_type = "mistral"
            self.assertEqual(form.base_url, "https://api.mistral.ai/v1")
            self.assertEqual(form.model, "mistral-small-latest")
            self.assertFalse(form.api_key)
            form.model = "mistral-5-nano"
        self.assertEqual(form.record.model, "mistral-5-nano")

    def test_accountant_cannot_read_provider(self):
        with self.assertRaises(AccessError):
            self.provider.with_user(self.accountant).read(["name"])

    def test_connection_requires_reading_the_pdf(self):
        def read_pdf(url, json=None, **kwargs):
            data_url = json["messages"][1]["content"][1]["file"]["file_data"]
            pdf = base64.b64decode(data_url.split(",")[1])
            number = re.search(rb"TEST-\d{6}", pdf).group().decode()
            return ok_resp(SAMPLE.replace("2026-0042", number))

        with self._patch_post(side_effect=read_pdf):
            self.assertEqual(
                self.provider.action_test_connection()["params"]["type"], "success")
        # A made-up invoice must not pass the test.
        with self._patch_post(return_value=ok_resp(SAMPLE)), self.assertRaises(UserError):
            self.provider.action_test_connection()

    def _migrate(self, version="19.0.1.0.0"):
        path = file_path("ow_invoice_ocr/migrations/19.0.2.0.0/post-migrate.py")
        spec = importlib.util.spec_from_file_location("ow_ocr_post_migrate", path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        script.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def test_migration_keeps_settings(self):
        params = self.env["ir.config_parameter"].sudo()
        for key, value in {
            "openrouter_api_key": "sk-old", "model": "mistralai/mistral-5-nano",
            "pdf_engine": "mistral-ocr", "privacy_strict": "True",
        }.items():
            params.set_param("ow_invoice_ocr." + key, value)
        self._migrate()
        provider = self.company.sudo().ow_ocr_provider_id
        self.assertNotEqual(provider, self.provider)
        self.assertRecordValues(provider, [{
            "provider_type": "openrouter", "api_key": "sk-old",
            "model": "mistralai/mistral-5-nano", "pdf_engine": "mistral-ocr",
            "privacy_strict": True, "base_url": "https://openrouter.ai/api/v1",
        }])
        self.assertFalse(params.search([("key", "=like", "ow_invoice_ocr.%")]))

    def test_migration_without_key_creates_nothing(self):
        before = self.env["ow.ocr.provider"].sudo().search_count([])
        self._migrate()
        self.assertEqual(self.env["ow.ocr.provider"].sudo().search_count([]), before)
