# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl-3.0).
import json
from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.ow_payment_mollie_sepa.models.payment_provider import (
    PaymentProvider as SepaProvider,
)

from .common import SepaCommon


@tagged("post_install", "-at_install")
class TestSepaHttpLayer(SepaCommon):
    """Only the HTTP request itself is faked: API key access and the error
    handling of `payment.provider._send_api_request` are the real ones."""

    def _patch_mollie_api(self):
        self.failures = []  # one entry per POST /payments: None, exception or HTTP status
        self.startPatcher(patch(
            "odoo.addons.payment.models.payment_provider.requests.request",
            side_effect=self._fake_request,
        ))
        self.startPatcher(patch(
            "odoo.addons.ow_payment_mollie_sepa.models.payment_provider.requests.get",
            side_effect=lambda url, **kwargs: self._response(200, {}),
        ))

    def _response(self, status, content):
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(content).encode()
        return response

    def _fake_request(self, method, url, json=None, **kwargs):
        endpoint = url.split("/v2", 1)[1]
        if method == "POST" and endpoint.endswith("/mandates"):
            return self._response(201, self._mandate(mandate_id="mdt_wizard"))
        failure = None
        if method == "POST" and endpoint == "/payments" and self.failures:
            failure = self.failures.pop(0)
        if isinstance(failure, int):
            return self._response(failure, {"detail": "Refused"})
        content = self.api(None, method, endpoint, json=json)
        if failure:
            raise failure  # Mollie did process the request, the answer got lost
        return self._response(200, content)

    def _accountant(self):
        return self.env["res.users"].create({
            "name": "Accountant", "login": "accountant_http",
            "group_ids": [Command.set([
                self.env.ref("account.group_account_manager").id,
                self.env.ref("base.group_partner_manager").id,
            ])],
        })

    @mute_logger(
        "odoo.addons.payment.models.payment_provider",
        "odoo.addons.ow_payment_mollie_sepa.models.payment_transaction",
    )
    def _collect_failing(self, *failures, amount=100.0):
        self._create_mandate_token()
        invoice = self._create_invoice(amount)
        batch = self._new_batch()
        batch.action_generate_lines()
        self.failures = list(failures)
        self._collect(batch)
        return invoice, batch

    def _next_run(self, batch):
        batch.line_ids.last_attempt = fields.Datetime.now() - timedelta(hours=1)
        self.env["mollie.sepa.batch"]._sepa_cron_process_collections()

    def test_lost_answer_never_debits_twice(self):
        invoice, batch = self._collect_failing(requests.exceptions.ReadTimeout())
        line = batch.line_ids
        self.assertEqual(len(self.api.payments), 1)
        self.assertEqual(line.transaction_id.state, "draft")
        self.assertEqual(line.state, "draft")
        self.assertTrue(line.message)
        self.assertEqual(batch.state, "collecting")
        # The invoice stays blocked, for a new batch as well.
        self.assertTrue(line._sepa_get_blocking_reason(invoice))
        self.assertFalse(self._new_batch()._sepa_generate_lines())

        self._next_run(batch)
        self.assertEqual(len(self.api.payments), 1)
        self.assertEqual(line.transaction_id.provider_reference, "tr_fake1")
        self.assertEqual(line.state, "pending")
        self.assertFalse(line.message)
        self.assertEqual(batch.state, "collected")

    def test_lost_answer_recovered_by_refresh_button(self):
        _invoice, batch = self._collect_failing(requests.exceptions.ConnectionError())
        batch.with_user(self._accountant()).action_refresh()
        self.assertEqual(batch.line_ids.state, "pending")
        self.assertEqual(batch.state, "collected")
        self.assertEqual(len(self.api.payments), 1)

    def test_server_error_is_sent_again(self):
        for status in (503, 429):
            with self.subTest(status=status):
                self.api.payments.clear()
                _invoice, batch = self._collect_failing(status)
                self.assertEqual(batch.line_ids.state, "draft")
                self.assertFalse(self.api.payments)
                batch.action_refresh()  # looks it up, never sends
                self.assertFalse(self.api.payments)
                self._next_run(batch)
                self.assertEqual(batch.line_ids.state, "pending")
                self.assertEqual(len(self.api.payments), 1)

    def test_refusal_fails(self):
        _invoice, batch = self._collect_failing(422)
        self.assertEqual(batch.line_ids.state, "failed")
        self.assertEqual(batch.state, "done")

    def test_paid_meanwhile_is_not_sent_again(self):
        for paid in (100.0, 30.0):
            with self.subTest(paid=paid):
                self.api.payments.clear()
                invoice, batch = self._collect_failing(503)
                self.env["account.payment.register"].with_context(
                    active_model="account.move", active_ids=invoice.ids,
                ).create({"amount": paid})._create_payments()
                self._next_run(batch)
                self.assertEqual(batch.line_ids.state, "cancel")
                self.assertTrue(batch.line_ids.message)
                self.assertFalse(self.api.payments)

    def test_cancel_keeps_unconfirmed_debit_recoverable(self):
        _invoice, batch = self._collect_failing(requests.exceptions.ReadTimeout())
        action = batch.action_cancel()
        self.assertEqual(action["params"]["type"], "warning")
        self.assertEqual(batch.state, "collecting")
        self._next_run(batch)
        self.assertEqual(batch.line_ids.state, "pending")

    def test_accountant_registers_mandate(self):
        accountant = self._accountant()
        bank = self.env["res.partner.bank"].create({
            "acc_number": "NL91ABNA0417164300", "partner_id": self.company_partner.id,
        })
        self.env.invalidate_all()
        wizard = self.env["mollie.sepa.mandate.wizard"].with_user(accountant).with_context(
            default_partner_id=self.company_partner.id,
        ).create({
            "partner_id": self.company_partner.id, "bank_id": bank.id,
            "consumer_name": "Klant BV",
        })
        wizard.action_create_mandate()
        self.assertTrue(self.company_partner.has_sepa_mandate)

    def test_accountant_syncs_mandates(self):
        accountant = self._accountant()
        self.mollie._sepa_store_customer(self.company_partner, "cst_1")
        self._mandate()
        self.env.invalidate_all()
        self.company_partner.with_user(accountant).action_sync_sepa_mandates()
        self.assertTrue(self.company_partner.has_sepa_mandate)
        with self.assertRaises(AccessError):
            self.company_partner.with_user(self.internal_user).action_sync_sepa_mandates()

    def test_accountant_looks_up_unknown_mandate(self):
        accountant = self._accountant()
        self.mollie._sepa_store_customer(self.company_partner, "cst_1")
        self._mandate(mandate_id="mdt_dashboard")
        self.env.invalidate_all()
        token = self.env["payment.token"].with_user(accountant)._get_sepa_token_for_partner(
            self.contact, self.mollie.with_user(accountant),
        )
        self.assertEqual(token.provider_ref, "mdt_dashboard")


@tagged("post_install", "-at_install")
class TestSepaOtherMandates(SepaCommon):
    """Cards and PayPal have "mdt_" mandates at Mollie too."""

    def _other_token(self, method="payment.payment_method_card", oneoff=False):
        return self.env["payment.token"].create({
            "provider_id": self.mollie.id,
            "payment_method_id": self.env.ref(method).id,
            "partner_id": self.contact.id,
            "provider_ref": "mdt_other",
            "payment_details": "1111",
            "mollie_customer_id": "cst_1",
            "mollie_is_oneoff_token": oneoff,
        })

    def test_never_collected(self):
        invoice = self._create_invoice(100.0)
        for method in ("payment.payment_method_card", "payment.payment_method_paypal"):
            with self.subTest(method=method):
                token = self._other_token(method)
                self.assertFalse(token.is_sepa_mandate)
                self.assertFalse(token._sepa_is_chargeable())
                self.assertFalse(self.company_partner.sepa_collect_enabled)
                self.assertFalse(self.company_partner.has_sepa_mandate)
                self.assertFalse(invoice.sepa_mandate_available)
                self.company_partner.sepa_collect_enabled = True
                self.assertFalse(self._new_batch()._sepa_generate_lines())
                self.company_partner.sepa_collect_enabled = False

    def test_search_matches_compute(self):
        sepa = self._create_mandate_token()
        other = self._other_token()
        tokens = sepa | other
        Token = self.env["payment.token"]
        domain = [("id", "in", tokens.ids)]
        self.assertEqual(Token.search(domain + [("is_sepa_mandate", "=", True)]), sepa)
        self.assertEqual(Token.search(domain + [("is_sepa_mandate", "=", False)]), other)

    def test_sepa_mandate_preferred_and_card_kept(self):
        sepa = self._create_mandate_token(mandate_id="mdt_sepa")
        card = self._other_token(oneoff=True)
        self.mollie._sepa_cron_sync_mandates()
        self.assertFalse(card.sepa_status)
        self.assertEqual(
            self.env["payment.token"]._get_sepa_token_for_partner(self.contact, self.mollie), sepa,
        )

        ideal = self.env.ref("payment.payment_method_ideal")
        ideal.active = True
        self.mollie.payment_method_ids = [Command.link(ideal.id)]
        tx = self.mollie._sepa_create_mandate_transaction(self.contact, ideal, "/my/sepa_mandate")
        self._mandate(mandate_id="mdt_new")
        tx.provider_reference = "tr_new"
        tx._process("mollie", {
            "resource": "payment", "id": "tr_new", "status": "paid",
            "amount": {"currency": "EUR", "value": "0.01"}, "method": "ideal",
            "customerId": "cst_1", "mandateId": "mdt_new", "sequenceType": "first",
        })
        tx._post_process()
        self.assertTrue(tx.token_id.is_sepa_mandate)
        self.assertFalse(sepa.active)
        self.assertTrue(card.active)


@tagged("post_install", "-at_install")
class TestSepaCronTime(SepaCommon):
    """Odoo gives a job about 10 seconds: every run must continue where the
    previous one stopped. Here the time is up after every record."""

    def setUp(self):
        super().setUp()
        self.remaining = 0

        def commit(provider, processed=1, remaining=None):
            self.remaining = self.remaining - processed if remaining is None else remaining
            return 0

        self.startPatcher(patch.object(
            SepaProvider, "_sepa_commit", autospec=True, side_effect=commit,
        ))

    def _run(self, model, method):
        """Run a job like ir.cron: again while records remain. Return the number of runs."""
        for run in range(1, 20):
            getattr(model, method)()
            if self.remaining <= 0:
                return run
        self.fail("The job never finishes")

    def _collected_batch(self, count=4):
        self._create_mandate_token()
        for index in range(count):
            self._create_invoice(100.0 + index)
        batch = self._new_batch()
        batch.action_generate_lines()
        batch.action_collect()
        self.assertEqual(
            self._run(self.env["mollie.sepa.batch"], "_sepa_cron_process_collections"), count,
        )
        return batch

    def test_all_records_are_handled(self):
        batch = self._collected_batch()
        self.assertEqual(set(batch.line_ids.mapped("state")), {"pending"})
        self.assertEqual(batch.state, "collected")

        self._set_mollie_status("paid")
        self._run(self.mollie, "_sepa_cron_refresh_pending_transactions")
        self.assertEqual(set(batch.line_ids.mapped("state")), {"done"})
        self.assertEqual(batch.state, "done")

        for payment in self.api.payments.values():
            payment["amountChargedBack"] = payment["amount"]
        batch.line_ids.transaction_id.sepa_last_check = fields.Datetime.now() - timedelta(days=1)
        self._run(self.mollie, "_sepa_cron_sync_mandates")
        self.assertEqual(set(batch.line_ids.mapped("state")), {"charged_back"})

    def test_failing_record_does_not_block_the_others(self):
        batch = self._collected_batch()
        self._set_mollie_status("paid")
        broken = batch.line_ids[0].transaction_id
        payment = self.api.payments.pop(broken.provider_reference)
        with self.assertLogs("odoo.addons.ow_payment_mollie_sepa.models.payment_provider", "ERROR"):
            self._run(self.mollie, "_sepa_cron_refresh_pending_transactions")
        self.assertEqual(batch.line_ids[0].state, "pending")
        self.assertEqual(set(batch.line_ids[1:].mapped("state")), {"done"})

        # The failed check is done again an hour later.
        self.api.payments[broken.provider_reference] = payment
        broken.sepa_last_check = fields.Datetime.now() - timedelta(hours=1)
        self._run(self.mollie, "_sepa_cron_refresh_pending_transactions")
        self.assertEqual(batch.line_ids[0].state, "done")
