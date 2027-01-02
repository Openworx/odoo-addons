from unittest.mock import patch

from odoo.tests import new_test_user

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..services import ocr_client


class FakeResp:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json body")
        return self._payload


def ok_resp(content, **choice):
    return FakeResp(200, {"choices": [{"message": {"content": content}, **choice}]})


SAMPLE = (
    '{"supplier_name":"ACME BV","supplier_vat":"NL001234567B01",'
    '"supplier_iban":"NL44RABO0123456789","supplier_email":null,'
    '"supplier_address":"Dorpsstraat 1","invoice_number":"2026-0042",'
    '"invoice_date":"2026-05-01","due_date":"2026-05-31","currency":"EUR",'
    '"payment_reference":null,'
    '"lines":[{"description":"Consultancy","quantity":2,"unit_price":100.0,'
    '"tax_percent":21,"line_total":200.0}],'
    '"untaxed_amount":200.0,"tax_amount":42.0,"total_amount":242.0}'
)


class OcrCommon(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.provider = cls.env["ow.ocr.provider"].sudo().create({
            "name": "Test", "provider_type": "openrouter", "api_key": "sk-test",
        })
        cls.company = cls.company_data["company"]
        cls.company.sudo().ow_ocr_provider_id = cls.provider
        # Deliberately without the right to create contacts.
        cls.accountant = new_test_user(
            cls.env, "ocr_accountant", groups="account.group_account_invoice",
            company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])

    def _patch_post(self, **kwargs):
        return patch.object(ocr_client.requests, "post", **kwargs)
