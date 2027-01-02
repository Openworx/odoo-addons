import json

from odoo.tests import tagged

from .common import SAMPLE, OcrCommon

IBAN = "NL44RABO0123456789"
OTHER_IBAN = "NL91ABNA0417164300"


@tagged("post_install", "-at_install")
class TestInvoiceData(OcrCommon):
    """Converting the extracted data into a bill."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.account_fiscal_country_id = cls.env.ref("base.nl")
        cls.env.ref("base.EUR").active = True
        cls.tax_group = cls.env["account.tax.group"].create({
            "name": "VAT", "company_id": cls.company.id,
            "country_id": cls.company.account_fiscal_country_id.id})
        # Reverse charge deliberately comes first: it must not be chosen.
        cls.tax_reverse = cls._create_tax("21% reverse charge", 21, 0, reverse=True)
        cls.tax_21 = cls._create_tax("21%", 21, 1)
        cls.tax_21_other = cls._create_tax("21% services", 21, 2)
        cls.tax_0 = cls._create_tax("0% export", 0, 1)

    @classmethod
    def _create_tax(cls, name, amount, sequence, reverse=False, **kwargs):
        factors = [100, -100] if reverse else [100]
        lines = [(0, 0, {"repartition_type": "base"})] + [
            (0, 0, {"repartition_type": "tax", "factor_percent": factor}) for factor in factors]
        return cls.env["account.tax"].create({
            "name": name, "amount": amount, "amount_type": "percent", "sequence": sequence,
            "type_tax_use": "purchase", "company_id": cls.company.id,
            "country_id": cls.company.account_fiscal_country_id.id,
            "tax_group_id": cls.tax_group.id,
            "invoice_repartition_line_ids": lines, "refund_repartition_line_ids": lines, **kwargs,
        })

    def _fill(self, bill=None, lines=None, **changes):
        data = {**json.loads(SAMPLE), **changes}
        if lines is not None:
            data["lines"] = [
                {"description": "x", "quantity": 1, "unit_price": None,
                 "tax_percent": None, "line_total": None, **line} for line in lines]
        bill = bill or self.env["account.move"].create({"move_type": "in_invoice"})
        bill._ow_ocr_fill(data)
        return bill

    # -- Tax ---------------------------------------------------------------- #
    def test_tax_charged_is_not_reverse_charge(self):
        self._partner(IBAN)
        bill = self._fill()
        self.assertEqual(bill.invoice_line_ids.tax_ids, self.tax_21)
        self.assertEqual((bill.amount_tax, bill.amount_total), (42, 242))
        self.assertFalse(bill.ow_ocr_warnings)

    def test_tax_prefers_company_default(self):
        self.company.account_purchase_tax_id = self.tax_21_other
        self.assertEqual(self._fill().invoice_line_ids.tax_ids, self.tax_21_other)

    def test_zero_percent_is_left_to_the_user(self):
        bill = self._fill(
            lines=[{"unit_price": 200, "tax_percent": 0}], tax_amount=0, total_amount=200)
        self.assertFalse(bill.invoice_line_ids.tax_ids)
        self.assertIn("0%", bill.ow_ocr_warnings)

    def test_zero_percent_follows_fiscal_position(self):
        position = self.env["account.fiscal.position"].create({
            "name": "Reverse charge", "company_id": self.company.id})
        self.tax_reverse.write({
            "fiscal_position_ids": position.ids, "original_tax_ids": self.tax_21.ids})
        self.company.account_purchase_tax_id = self.tax_21
        self.env["res.partner"].create({
            "name": "ACME BV", "property_account_position_id": position.id})
        bill = self._fill(
            lines=[{"unit_price": 200, "tax_percent": 0}], tax_amount=0, total_amount=200,
            supplier_iban=None)
        self.assertEqual(bill.invoice_line_ids.tax_ids, self.tax_reverse)
        self.assertEqual(bill.amount_total, 200)

    def test_missing_percent_gets_no_default_tax(self):
        self.company.account_purchase_tax_id = self.tax_21
        bill = self._fill(
            lines=[{"unit_price": 200}], tax_amount=None, untaxed_amount=None, total_amount=200)
        self.assertFalse(bill.invoice_line_ids.tax_ids)
        self.assertIn("tax rate could not be read", bill.ow_ocr_warnings)

    def test_missing_percent_is_derived_from_totals(self):
        for lines in ([{"unit_price": 200}], []):
            with self.subTest(lines=lines):
                bill = self._fill(lines=lines)
                self.assertEqual(bill.invoice_line_ids.tax_ids, self.tax_21)
                self.assertEqual(bill.amount_total, 242)

    def test_foreign_vat_is_not_deducted(self):
        bill = self._fill(supplier_vat="BE0477472701")
        self.assertFalse(bill.invoice_line_ids.tax_ids)
        self.assertIn("BE0477472701", bill.ow_ocr_warnings)

    def test_price_included_tax(self):
        (self.tax_21 | self.tax_21_other).active = False
        tax = self._create_tax("21% incl", 21, 1, price_include_override="tax_included")
        bill = self._fill()
        self.assertEqual(bill.invoice_line_ids.tax_ids, tax)
        self.assertEqual((bill.amount_untaxed, bill.amount_total), (200, 242))

    # -- Credit note -------------------------------------------------------- #
    def test_credit_note(self):
        negative = {"untaxed_amount": -200, "tax_amount": -42, "total_amount": -242}
        cases = {
            "positive": {"document_type": "credit_note"},
            "negative quantity": {
                "document_type": "credit_note", **negative,
                "lines": [{"quantity": -2, "unit_price": 100, "tax_percent": 21}]},
            "negative price, unknown type": {
                "document_type": None, **negative,
                "lines": [{"quantity": 2, "unit_price": -100, "tax_percent": 21}]},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                bill = self._fill(**changes)
                self.assertRecordValues(bill, [{
                    "move_type": "in_refund", "amount_untaxed": 200, "amount_total": 242,
                }])
                self.assertEqual(bill.invoice_line_ids.quantity, 2)
                self.assertIn("credit note", bill.ow_ocr_warnings)
                # On a credit note this is our own account, not the vendor's.
                self.assertNotEqual(bill.partner_bank_id.sanitized_acc_number, IBAN)
                bill.action_post()

    def test_credit_note_keeps_filled_bill(self):
        bill = self.init_invoice("in_invoice", amounts=[50])
        self._fill(bill, document_type="credit_note")
        self.assertEqual((bill.move_type, bill.amount_untaxed), ("in_invoice", 50))
        self.assertIn("credit note", bill.ow_ocr_warnings)

    def test_discount_line_stays_negative(self):
        self._partner(IBAN)
        bill = self._fill(
            lines=[{"unit_price": 250, "tax_percent": 21}, {"unit_price": -50, "tax_percent": 21}])
        self.assertEqual((bill.move_type, bill.amount_total), ("in_invoice", 242))
        self.assertFalse(bill.ow_ocr_warnings)

    def test_single_line_credit_note(self):
        self.company.sudo().ow_ocr_single_line_per_tax = True
        bill = self._fill(
            document_type="credit_note", untaxed_amount=-200, tax_amount=-42, total_amount=-242,
            lines=[{"line_total": -150, "tax_percent": 21}, {"line_total": -50, "tax_percent": 21}])
        self.assertEqual(len(bill.invoice_line_ids), 1)
        self.assertEqual((bill.move_type, bill.amount_total), ("in_refund", 242))

    # -- IBAN --------------------------------------------------------------- #
    def _partner(self, *ibans):
        partner = self.env["res.partner"].create({"name": "ACME BV"})
        return partner, self.env["res.partner.bank"].create([
            {"acc_number": iban, "partner_id": partner.id} for iban in ibans])

    def test_known_iban(self):
        _partner, banks = self._partner(OTHER_IBAN, IBAN)
        bill = self._fill(supplier_iban="NL44 RABO 0123 4567 89")
        self.assertEqual(bill.partner_bank_id, banks[1])
        self.assertFalse(bill.ow_ocr_warnings)

    def test_different_iban_is_not_linked(self):
        partner, bank = self._partner(OTHER_IBAN)
        bill = self._fill()
        self.assertEqual(bill.partner_bank_id, bank)
        self.assertEqual(partner.bank_ids, bank)
        self.assertIn(IBAN, bill.ow_ocr_warnings)

    def test_first_iban_of_known_partner(self):
        self._partner()
        bill = self._fill()
        self.assertEqual(bill.partner_bank_id.sanitized_acc_number, IBAN)
        self.assertFalse(bill.partner_bank_id.allow_out_payment)
        self.assertIn(IBAN, bill.ow_ocr_warnings)

    def test_archived_iban(self):
        _partner, bank = self._partner(IBAN)
        bank.active = False
        bill = self._fill()
        self.assertFalse(bill.partner_bank_id)
        self.assertIn(IBAN, bill.ow_ocr_warnings)

    def test_misread_iban(self):
        bill = self._fill(supplier_iban="NL45RABO0123456789")
        self.assertFalse(bill.partner_bank_id)
        self.assertIn("NL45RABO0123456789", bill.ow_ocr_warnings)

    # -- Amounts ------------------------------------------------------------ #
    def test_amount_parsing(self):
        parse = self.env["account.move"]._ow_ocr_to_float
        for value, expected in {
            "1234.56": 1234.56, "1,234.56": 1234.56, "1.234,56": 1234.56, "1.234.567": 1234567,
            "1,234,567.8": 1234567.8, "1 234,56": 1234.56, "1\u00a0234,56": 1234.56,
            "1'234.56": 1234.56, "12,5": 12.5, "1,234": 1234, "21%": 21, "€ 100,00": 100,
            "EUR 1.234,56": 1234.56, "100,-": 100, "-12,50": -12.5, "12,50-": -12.5,
            "(12.50)": -12.5, "−5": -5, 7: 7, "abc": None, "": None, None: None, True: None,
            "nan": None, "inf": None,
        }.items():
            with self.subTest(value=value):
                self.assertEqual(parse(value), expected)
        self.assertIsNone(parse(float("nan")))
        self.assertEqual(parse("abc", default=1.0), 1.0)

    def test_totals_are_always_checked(self):
        self._partner(IBAN)
        cases = [
            ({"lines": [{"unit_price": 0, "tax_percent": 21}]}, "Total differs"),
            ({"total_amount": 250}, "Total differs"),
            ({"tax_amount": 40}, "Tax amount differs"),
            ({"total_amount": None}, "total amount could not be read"),
        ]
        for changes, warning in cases:
            with self.subTest(changes=changes):
                self.assertIn(warning, self._fill(**changes).ow_ocr_warnings or "")
        self.assertFalse(self._fill().ow_ocr_warnings)
