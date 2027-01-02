import json

from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tools import file_open
from odoo.tools.safe_eval import safe_eval

from .common import SAMPLE, FakeResp, OcrCommon, ok_resp

PDF = b"%PDF-1.4 test"


@tagged("post_install", "-at_install")
class TestDigitize(OcrCommon):
    def _upload(self, *files, user=None):
        """Upload files the way the 'Upload' button and drag-and-drop do."""
        env = self.env(user=user or self.accountant)
        attachments = env["ir.attachment"].create([
            {"name": name, "raw": raw, "mimetype": mimetype} for name, raw, mimetype in files
        ])
        journal = self.company_data["default_journal_purchase"].with_env(env)
        return journal.with_context(
            default_move_type="in_invoice")._create_document_from_attachment(attachments.ids)

    def _bill(self, **kwargs):
        return self._upload(("f.pdf", PDF, "application/pdf"), **kwargs)

    def _run_cron(self, **post):
        post = post or {"return_value": ok_resp(SAMPLE)}
        with self._patch_post(**post) as mock, self.enter_registry_test_mode():
            self.env.ref("ow_invoice_ocr.ir_cron_ow_ocr").sudo().method_direct_trigger()
        self.env.invalidate_all()
        return mock

    # -- On demand ---------------------------------------------------------- #
    def test_button_fills_the_bill(self):
        bill = self._bill()
        self.assertFalse(bill.ow_ocr_state)
        self.assertTrue(bill.ow_ocr_can_digitize)
        bill.action_ow_ocr_digitize()
        self.assertEqual(bill.ow_ocr_state, "queued")
        self.assertFalse(bill.ow_ocr_can_digitize)

        post = self._run_cron()
        self.assertEqual(post.call_count, 1)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer sk-test")
        self.assertRecordValues(bill, [{
            "ow_ocr_state": "done", "state": "draft", "ref": "2026-0042",
            "amount_untaxed": 200.0,
        }])
        self.assertEqual(str(bill.invoice_date), "2026-05-01")
        self.assertEqual(str(bill.invoice_date_due), "2026-05-31")
        self.assertEqual(bill.partner_id.name, "ACME BV")
        self.assertEqual(bill.partner_bank_id.sanitized_acc_number, "NL44RABO0123456789")
        self.assertFalse(bill.partner_bank_id.allow_out_payment)
        self.assertFalse(bill.ow_ocr_can_digitize)
        # A second run must not process anything again.
        self.assertEqual(self._run_cron().call_count, 0)

    def test_button_requires_readable_draft_bill(self):
        bill = self._upload(("f.txt", b"text", "text/plain"))
        invoice = self.env["account.move"].create({"move_type": "out_invoice"})
        self.env["ir.attachment"].create({
            "name": "f.pdf", "raw": PDF, "mimetype": "application/pdf",
            "res_model": "account.move", "res_id": invoice.id,
        })
        for move in (bill, invoice):
            self.assertFalse(move.ow_ocr_can_digitize)
            with self.assertRaises(UserError):
                move.action_ow_ocr_digitize()

    def test_button_needs_write_access(self):
        bill = self._bill()
        reader = self.env["res.users"].sudo().create({
            "name": "Reader", "login": "ocr_reader", "company_id": self.company.id,
            "company_ids": [(6, 0, self.company.ids)],
            "group_ids": [(6, 0, self.env.ref("account.group_account_readonly").ids)],
        })
        with self.assertRaises(AccessError):
            bill.with_user(reader).action_ow_ocr_digitize()

    def test_disabled_or_without_provider(self):
        bill = self._bill()
        for values in ({"ow_ocr_mode": "no"}, {"ow_ocr_mode": "auto", "ow_ocr_provider_id": False}):
            self.company.sudo().write(values)
            bill.invalidate_recordset()
            self.assertFalse(bill.ow_ocr_can_digitize)
            self.assertFalse(self._bill().ow_ocr_state)

    def test_image(self):
        with file_open("base/static/img/avatar.png", "rb") as image:
            bill = self._upload(("receipt.png", image.read(), "image/png"))
        bill.action_ow_ocr_digitize()
        post = self._run_cron()
        part = post.call_args.kwargs["json"]["messages"][1]["content"][1]
        self.assertTrue(part["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(bill.ow_ocr_state, "done")

    # -- Automatic ---------------------------------------------------------- #
    def test_auto_on_upload(self):
        self.company.sudo().ow_ocr_mode = "auto"
        bills = self._upload(
            ("a.pdf", PDF, "application/pdf"), ("b.pdf", PDF, "application/pdf"))
        self.assertEqual(bills.mapped("ow_ocr_state"), ["queued", "queued"])
        self.assertEqual(self._run_cron().call_count, 2)
        self.assertEqual(bills.mapped("ow_ocr_state"), ["done", "done"])
        self.assertEqual(bills.mapped("state"), ["draft", "draft"])

    def test_auto_on_mail_alias(self):
        self.company.sudo().ow_ocr_mode = "auto"
        bill = self.env["account.move"].message_new({
            "from": "vendor@example.com", "subject": "Invoice", "body": "See attachment",
            "attachments": [], "message_id": "<x@example.com>",
        }, custom_values={
            "move_type": "in_invoice", "company_id": self.company.id,
            "journal_id": self.company_data["default_journal_purchase"].id,
        })
        bill.with_context(from_alias=True).message_post(
            body="See attachment", message_type="email", attachments=[("f.pdf", PDF)])
        self.assertEqual(bill.ow_ocr_state, "queued")

    def test_auto_prefers_electronic_invoice(self):
        self.company.sudo().ow_ocr_mode = "auto"
        decoder = {"priority": 20, "decoder": lambda invoice, file_data, new: None}
        mixin = type(self.env["account.document.import.mixin"])
        original = mixin._get_edi_decoder
        self.patch(mixin, "_get_edi_decoder", lambda self, file_data, new=False: (
            decoder if file_data["name"] == "ubl.pdf" else original(self, file_data, new)))
        bill = self._upload(("ubl.pdf", PDF, "application/pdf"))
        self.assertFalse(bill.ow_ocr_state)

    def test_auto_skips_filled_bill(self):
        self.company.sudo().ow_ocr_mode = "auto"
        bill = self.init_invoice("in_invoice", amounts=[50])
        bill.message_post(body="x", message_type="comment", attachments=[("f.pdf", PDF)])
        self.assertFalse(bill.ow_ocr_state)

    # -- Existing input ------------------------------------------------------ #
    def test_user_input_is_kept(self):
        bill = self._bill()
        bill.action_ow_ocr_digitize()
        bill.write({
            "partner_id": self.partner_a.id, "ref": "OWN", "invoice_date": "2026-01-01",
            "invoice_line_ids": [(0, 0, {"name": "own", "price_unit": 5, "tax_ids": []})],
        })
        due = bill.invoice_date_due
        self._run_cron()
        self.assertRecordValues(bill, [{
            "ow_ocr_state": "done", "partner_id": self.partner_a.id, "ref": "OWN",
            "amount_untaxed": 5.0, "invoice_date_due": due,
        }])
        self.assertEqual(str(bill.invoice_date), "2026-01-01")

    def test_partner_of_other_company_is_not_used(self):
        other = self.env["res.company"].sudo().create({"name": "Other Ltd"})
        foreign = self.env["res.partner"].sudo().create({
            "name": "ACME BV", "company_id": other.id})
        bill = self._bill()
        bill.action_ow_ocr_digitize()
        self._run_cron()
        self.assertEqual(bill.ow_ocr_state, "done")
        self.assertNotEqual(bill.partner_id, foreign)

    def test_archived_iban_does_not_break_import(self):
        partner = self.env["res.partner"].create({"name": "ACME BV"})
        self.env["res.partner.bank"].create({
            "acc_number": "NL44RABO0123456789", "partner_id": partner.id, "active": False})
        bill = self._bill()
        bill.action_ow_ocr_digitize()
        self._run_cron()
        self.assertEqual((bill.ow_ocr_state, bill.partner_id), ("done", partner))

    def test_single_line_per_tax(self):
        self.company.sudo().ow_ocr_single_line_per_tax = True
        data = json.loads(SAMPLE)
        data["lines"] = [
            {"description": "a", "quantity": 1, "unit_price": 10, "tax_percent": 21, "line_total": 10},
            {"description": "b", "quantity": 2, "unit_price": 20.1, "tax_percent": 21, "line_total": None},
            {"description": "c", "quantity": 1, "unit_price": 5, "tax_percent": 9, "line_total": 5},
        ]
        bill = self._bill()
        bill.action_ow_ocr_digitize()
        self._run_cron(return_value=ok_resp(json.dumps(data)))
        self.assertEqual(bill.invoice_line_ids.mapped("price_unit"), [50.2, 5.0])

    # -- Errors -------------------------------------------------------------- #
    def test_failure_and_retry(self):
        bad, good = self._bill(), self._bill()
        (bad | good).action_ow_ocr_digitize()
        self._run_cron(side_effect=[
            FakeResp(429, {"error": {"message": "slow down"}}), ok_resp(SAMPLE)])
        self.assertEqual((bad.ow_ocr_state, good.ow_ocr_state), ("failed", "done"))
        self.assertIn("429", bad.ow_ocr_error)
        self.assertTrue(bad.ow_ocr_can_digitize)
        bad.action_ow_ocr_digitize()
        self.assertFalse(bad.ow_ocr_error)
        self._run_cron()
        self.assertEqual(bad.ow_ocr_state, "done")

    def test_unexpected_error_leaves_bill_untouched(self):
        bill = self._bill()
        bill.action_ow_ocr_digitize()
        self.patch(type(bill), "_ow_ocr_check_totals", lambda self, data: 1 / 0)
        with self.assertLogs("odoo.addons.ow_invoice_ocr.models.account_move", "ERROR"):
            self._run_cron()
        self.assertRecordValues(bill, [{
            "ow_ocr_state": "failed", "ref": False, "partner_id": False,
            "invoice_line_ids": [],
        }])

    def test_interrupted_run_is_marked_failed(self):
        bill = self._bill()
        bill.sudo().ow_ocr_state = "processing"
        self.assertEqual(self._run_cron().call_count, 0)
        self.assertEqual(bill.ow_ocr_state, "failed")

    def test_company_uses_own_provider(self):
        self.company.sudo().ow_ocr_provider_id = self.env["ow.ocr.provider"].sudo().create({
            "name": "Mistral", "provider_type": "mistral", "api_key": "k2", "model": "m2"})
        bill = self._bill()
        bill.action_ow_ocr_digitize()
        post = self._run_cron()
        self.assertTrue(post.call_args.args[0].startswith("https://api.mistral.ai/"))
        self.assertEqual(post.call_args.kwargs["json"]["model"], "m2")

    def test_messages_use_the_language_of_the_user(self):
        """The cron runs in English, but the user reads the messages."""
        self.env["res.lang"]._activate_lang("nl_NL")
        self.env["ir.module.module"]._load_module_terms(["ow_invoice_ocr"], ["nl_NL"])
        self.accountant.lang = self.company.partner_id.lang = "nl_NL"
        done, failed, unexpected = self._bill(), self._bill(), self._bill()
        (done | failed | unexpected).action_ow_ocr_digitize()
        stuck = self._bill()
        stuck.sudo().write({"ow_ocr_state": "processing", "ow_ocr_lang": "nl_NL"})
        with self.assertLogs("odoo.addons.ow_invoice_ocr.models.account_move", "ERROR"):
            self._run_cron(side_effect=[
                ok_resp(SAMPLE), FakeResp(401, {"error": {"message": "x"}}), ZeroDivisionError])
        self.assertIn("Nieuwe leverancier aangemaakt", done.ow_ocr_warnings)
        self.assertIn("Aandachtspunten", " ".join(done.message_ids.mapped("body")))
        self.assertEqual(failed.ow_ocr_error, "OpenRouter-fout 401. Ongeldige API-key. x")
        self.assertIn("Onverwachte fout", unexpected.ow_ocr_error)
        self.assertIn("onderbroken", stuck.ow_ocr_error)
        # Mail arrives as superuser: then the language of the company applies.
        self.company.sudo().ow_ocr_mode = "auto"
        self.assertEqual(self._bill(user=self.env.ref("base.user_root")).ow_ocr_lang, "nl_NL")

    def _bill_date_required(self, bill):
        """Evaluate whether the form requires the bill date."""
        arch = etree.fromstring(
            bill.get_view(self.env.ref("account.view_move_form").id, "form")["arch"])
        [node] = arch.xpath("//field[@name='invoice_date'][@required]")
        return bool(safe_eval(node.get("required"), {
            "move_type": bill.move_type, "invoice_line_ids": bill.invoice_line_ids.ids,
            "ow_ocr_state": bill.ow_ocr_state, "ow_ocr_can_digitize": bill.ow_ocr_can_digitize,
        }))

    def test_button_works_without_bill_date(self):
        """The web client saves before every button; a required date blocks it."""
        account_view = self.env.ref("account.view_move_form").sudo()
        purchase = "move_type in ('in_invoice', 'in_refund', 'in_receipt')"
        bill = self._bill()
        bill.invoice_line_ids = [(0, 0, {"name": "x", "price_unit": 1})]
        # Older 19.0 builds always require the date, newer ones only with lines.
        for required in (purchase, purchase + " and invoice_line_ids"):
            arch = etree.fromstring(account_view.arch_db)
            [node] = arch.xpath("//field[@name='invoice_date'][@required]")
            node.set("required", required)
            account_view.arch_db = etree.tostring(arch, encoding="unicode")
            for state in (False, "queued", "processing", "failed"):
                bill.sudo().ow_ocr_state = state
                with self.subTest(required=required, state=state):
                    self.assertFalse(self._bill_date_required(bill))
            # After that, Odoo's own rule applies again.
            bill.sudo().ow_ocr_state = "done"
            self.assertTrue(self._bill_date_required(bill))

    def test_form_and_settings_load(self):
        bill = self._bill()
        with Form(bill.with_user(self.accountant)) as form:
            self.assertTrue(form.ow_ocr_can_digitize)
        settings = self.env["res.config.settings"].sudo().create({})
        settings.ow_ocr_mode = "auto"
        settings.execute()
        self.assertEqual(self.company.sudo().ow_ocr_mode, "auto")
