import json

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tools.safe_eval import safe_eval

from ..models.report_designer_report import filename_expression
from ..models.report_designer_version import MAX_VERSIONS
from .common import ReportDesignerCase


@tagged("post_install", "-at_install")
class TestFeatures(ReportDesignerCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(
            cls.env, login="rd_manager", groups="base.group_user,ow_report_designer.group_report_designer_manager"
        )
        # a "standard" report of the partner model a design can replace
        cls.standard = cls.env["ir.actions.report"].create(
            {
                "name": "Standard Partner Sheet",
                "model": "res.partner",
                "report_name": "ow_report_designer.rd_test_standard",
                "report_type": "qweb-html",
            }
        )

    def test_filename_pattern(self):
        expr = filename_expression("Sheet {name} - {country_id.code}", "X")
        partner = self.env["res.partner"].create({"name": "Acme", "country_id": self.env.ref("base.be").id})
        self.assertEqual(safe_eval(expr, {"object": partner}), "Sheet Acme - BE")
        # literal text only: quotes, code and private names stay text
        expr = filename_expression("It's {__class__} {name}) + __import__('os')", "X")
        self.assertEqual(
            safe_eval(expr, {"object": partner}), "It's {__class__} Acme) + __import__('os')"
        )
        self.assertEqual(safe_eval(filename_expression("", "My Report"), {"object": partner}), "My Report")

    def test_filename_and_attachment_reach_the_action(self):
        design = self.make_design([self.text_el("t1", "Hi")], filename="Card {name}", attachment=True)
        self.report.write({"design": json.dumps(design)})
        action = self.report.report_action_id.sudo()
        self.assertEqual(safe_eval(action.print_report_name, {"object": self.partner}), "Card RD Test Partner")
        self.assertTrue(action.attachment_use)
        self.assertEqual(safe_eval(action.attachment, {"object": self.partner}), "Card RD Test Partner.pdf")

    def _replacing_report(self, user=None, **vals):
        Report = self.env["report.designer.report"].with_user(user or self.manager)
        return Report.create(
            dict(
                {
                    "name": "Partner sheet v2",
                    "model_id": self.partner_model.id,
                    "design": json.dumps(self.make_design([self.text_el("t1", "REPLACED DESIGN")])),
                    "replaces_report_id": self.standard.id,
                },
                **vals,
            )
        )

    def test_replacement_renders_the_design(self):
        design = self._replacing_report()
        Reports = self.env["ir.actions.report"]
        self.assertEqual(Reports._designer_replacement(self.standard.id, self.partner.ids), design.report_action_id.id)
        self.assertEqual(
            Reports._designer_replacement("ow_report_designer.rd_test_standard", self.partner.ids),
            design.report_action_id.id,
        )
        html, _fmt = Reports._render_qweb_html(self.standard.id, self.partner.ids)
        self.assertIn("REPLACED DESIGN", html.decode() if isinstance(html, bytes) else str(html))
        # no second Print menu entry, printable by everybody
        action = design.report_action_id.sudo()
        self.assertFalse(action.binding_model_id)
        self.assertFalse(action.group_ids)
        # the design's own action is never replaced
        self.assertIsNone(Reports._designer_replacement(action.id, self.partner.ids))
        # switched off again
        design.replaces_report_id = False
        self.assertIsNone(Reports._designer_replacement(self.standard.id, self.partner.ids))
        self.assertTrue(design.report_action_id.sudo().binding_model_id)

    def test_replacement_is_per_company(self):
        other = self.env["res.company"].create({"name": "RD Other Co"})
        self._replacing_report(user=self.env.user, company_id=other.id)
        self.assertIsNone(self.env["ir.actions.report"]._designer_replacement(self.standard.id, self.partner.ids))

    def test_only_managers_replace_and_only_once(self):
        with self.assertRaises(AccessError):
            self._replacing_report(user=self.designer)
        self._replacing_report()
        with self.assertRaises(ValidationError):
            self._replacing_report(name="second")
        # a design cannot replace a report of another model
        users_report = self.env["ir.actions.report"].create(
            {"name": "U", "model": "res.users", "report_name": "ow_report_designer.rd_u", "report_type": "qweb-pdf"}
        )
        with self.assertRaises(ValidationError):
            self._replacing_report(name="third", replaces_report_id=users_report.id)

    def test_only_managers_change_a_replacing_design(self):
        design = self._replacing_report()
        design.user_id = self.designer
        settings = {"model": "res.partner", "replaces_report_id": self.standard.id}
        # even its owner: what customers receive is the managers' call
        with self.assertRaises(AccessError):
            design.with_user(self.designer).save_design("x", json.dumps(self.make_design([])), settings)
        with self.assertRaises(AccessError):
            design.with_user(self.designer).unlink()
        design.with_user(self.manager).save_design("x", json.dumps(self.make_design([])), settings)
        self.assertEqual(design.replaces_report_id, self.standard)
        self.assertEqual(design.name, "x")

    def test_mixed_company_batch_prints_the_standard_report(self):
        self._replacing_report()
        other = self.env["res.company"].create({"name": "RD Other Co"})
        foreign = self.env["res.partner"].create({"name": "Other co partner", "company_id": other.id})
        Reports = self.env["ir.actions.report"]
        self.assertTrue(Reports._designer_replacement(self.standard.id, self.partner.ids))
        self.assertIsNone(Reports._designer_replacement(self.standard.id, (self.partner | foreign).ids))

    def test_visible_if_conditions(self):
        renderer = self.env["report.designer.renderer"]
        partner = self.env["res.partner"].create(
            {"name": "Cond", "email": "a@b.c", "type": "invoice", "color": 5, "comment": "<p><br></p>"}
        )

        def visible(cond, **el):
            return renderer._is_visible(dict({"type": "text", "visibleIf": cond}, **el), partner)

        self.assertTrue(visible({"field": "email", "op": "set"}))
        self.assertFalse(visible({"field": "phone", "op": "set"}))
        self.assertTrue(visible({"field": "phone", "op": "notset"}))
        self.assertFalse(visible({"field": "comment", "op": "set"}))  # empty html
        self.assertTrue(visible({"field": "type", "op": "eq", "value": "invoice"}))
        self.assertTrue(visible({"field": "type", "op": "ne", "value": "delivery"}))
        self.assertTrue(visible({"field": "color", "op": "gt", "value": "4"}))
        self.assertFalse(visible({"field": "color", "op": "lt", "value": "4"}))
        self.assertTrue(visible({"field": "color", "op": "eq", "value": "5.0"}))
        self.assertFalse(visible({"field": "color", "op": "ne", "value": "5"}))
        self.assertTrue(visible({"field": "company_id", "op": "notset"}) or partner.company_id)
        self.assertTrue(visible({"field": "nonexistent.field", "op": "notset"}))
        self.assertTrue(visible({}))  # no condition: always
        # Field element "Hide when empty"
        self.assertFalse(renderer._is_visible({"type": "field", "field": "phone", "hideEmpty": True}, partner))
        self.assertTrue(renderer._is_visible({"type": "field", "field": "email", "hideEmpty": True}, partner))
        html = self.render(
            self.make_design(
                [
                    self.text_el("t1", "SHOWN", visibleIf={"field": "email", "op": "set"}),
                    self.text_el("t2", "HIDDEN", visibleIf={"field": "phone", "op": "set"}),
                ]
            ),
            doc=partner,
        )["body"]
        self.assertIn("SHOWN", html)
        self.assertNotIn("HIDDEN", html)

    def test_field_formatting(self):
        renderer = self.env["report.designer.renderer"]
        partner = self.env["res.partner"].create({"name": "Fmt", "partner_latitude": 51.123456, "ref": ""})
        el = {"type": "field", "field": "partner_latitude", "decimals": 1, "prefix": "lat ", "suffix": "°"}
        self.assertEqual(renderer._field_text(el, partner), "lat 51.1°")
        el["decimals"] = 0
        self.assertEqual(renderer._field_text(el, partner), "lat 51°")
        # no prefix / suffix around an empty value
        self.assertEqual(renderer._field_text({"type": "field", "field": "ref", "prefix": "Ref: "}, partner), "")
        css = renderer._style_css({"style": {"uppercase": True}})
        self.assertIn("text-transform:uppercase", css)

    def test_tax_totals(self):
        if "sale.order" not in self.env:
            self.skipTest("sale not installed")
        tax = self.env["account.tax"].create({"name": "RD 21%", "amount": 21, "type_tax_use": "sale"})
        product = self.env["product.product"].create({"name": "Desk", "list_price": 100, "taxes_id": [(6, 0, tax.ids)]})
        order = self.env["sale.order"].create(
            {"partner_id": self.partner.id, "order_line": [(0, 0, {"product_id": product.id, "product_uom_qty": 2})]}
        )
        renderer = self.env["report.designer.renderer"]
        el = {
            "type": "taxtotals",
            "labels": {"total": {"content": "Grand total", "translations": {}}},
            "style": {"totalFill": "#16736b"},
        }
        rows = renderer._tax_totals_rows(el, order, order.company_id)
        kinds = [r[0] for r in rows]
        self.assertEqual(kinds[0], "subtotal")
        self.assertIn("tax", kinds)
        self.assertEqual(rows[-1][0], "total")
        self.assertEqual(rows[-1][1], "Grand total")
        self.assertIn("242", rows[-1][2])
        html = renderer._tax_totals_html(el, order, order.company_id)
        self.assertIn("background-color:#16736b", html)
        # models without tax_totals: nothing
        self.assertEqual(renderer._tax_totals_rows(el, self.partner, self.env.company), [])

    def test_payment_qr_without_invoice_or_setup(self):
        renderer = self.env["report.designer.renderer"]
        self.assertEqual(renderer._payment_qr_html({"type": "paymentqr"}, self.partner), "")
        if "account.move" in self.env:
            move = self.env["account.move"].create({"move_type": "out_invoice", "partner_id": self.partner.id})
            move.partner_bank_id = False
            # no bank account / QR method: no image, no error
            self.assertEqual(renderer._payment_qr_html({"type": "paymentqr"}, move), "")

    def test_preview_record(self):
        other = self.env["res.partner"].create({"name": "Preview Me"})
        self.env["res.partner"].create({"name": "Newest"})
        report = self.report.with_user(self.designer)
        design = self.make_design([{"id": "f1", "type": "field", "field": "name", "x": 0, "y": 30, "w": 50, "h": 8}])
        design["settings"].update(model="res.partner", preview_res_id=other.id)
        data = report.get_sample_data(json.dumps(design))
        self.assertEqual(data["doc_id"], other.id)
        self.assertEqual(data["fields"]["f1"], "Preview Me")
        # unknown id: back to the newest record
        design["settings"]["preview_res_id"] = 999999999
        self.assertNotEqual(report.get_sample_data(json.dumps(design))["doc_id"], 999999999)

    def test_sample_data_reports_hidden_elements(self):
        report = self.report.with_user(self.designer)
        design = self.make_design([self.text_el("t9", "X", visibleIf={"field": "phone", "op": "set"})])
        design["settings"].update(model="res.partner", preview_res_id=self.partner.id)
        self.assertIn("t9", report.get_sample_data(json.dumps(design))["hidden"])

    def test_versions(self):
        report = self.report.with_user(self.designer)
        for i in range(3):
            report.save_design("v%s" % i, json.dumps(self.make_design([self.text_el("t", "V%s" % i)])), {})
        versions = report.get_versions()
        self.assertEqual(len(versions), 3)
        self.assertEqual(versions[0]["name"], "v2")
        oldest = report.get_version(versions[-1]["id"])
        self.assertIn("V0", oldest["design"])
        # versions of another report are not readable through this one
        other = self.env["report.designer.report"].with_user(self.designer).create(
            {"name": "Other", "model_id": self.partner_model.id}
        )
        with self.assertRaises(Exception):
            other.get_version(versions[0]["id"])
        # only the last MAX_VERSIONS are kept
        for i in range(MAX_VERSIONS + 2):
            report.save_design("n%s" % i, json.dumps(self.make_design([])), {})
        self.assertEqual(len(report.get_versions()), MAX_VERSIONS)

    def test_address_block(self):
        company = self.env["res.partner"].create(
            {"name": "Addr BV", "is_company": True, "street": "Kerkstraat 12", "city": "Amsterdam", "zip": "1017"}
        )
        renderer = self.env["report.designer.renderer"]
        address = renderer.format_value(company, "contact_address")
        self.assertNotIn("Addr BV", address)  # printed by the name line already
        self.assertIn("Kerkstraat 12", address)
        body = self.render(
            self.make_design([{"id": "a", "type": "field", "field": "contact_address", "x": 0, "y": 30, "w": 80, "h": 20}]),
            doc=company,
        )["body"]
        self.assertIn("Kerkstraat 12<br>", body)  # line breaks kept, value still escaped

    def test_replacement_in_pre_render(self):
        """Send & Print (account) calls _pre_render_qweb_pdf directly."""
        design = self._replacing_report()
        Reports = self.env["ir.actions.report"]
        seen = []
        original = type(Reports)._render_qweb_pdf_prepare_streams

        def spy(self_, report_ref, data, res_ids=None):
            seen.append(self_._get_report(report_ref))
            return {}

        type(Reports)._render_qweb_pdf_prepare_streams = spy
        try:
            Reports.with_context(force_report_rendering=True)._pre_render_qweb_pdf(
                "ow_report_designer.rd_test_standard", res_ids=self.partner.ids
            )
        finally:
            type(Reports)._render_qweb_pdf_prepare_streams = original
        self.assertEqual(seen[0], design.report_action_id.sudo())

    def test_only_a_replacing_design_is_an_invoice_report(self):
        """account refuses to print journal entries with an invoice report."""
        if "account.move" not in self.env or "is_invoice_report" not in self.env["ir.actions.report"]._fields:
            self.skipTest("account is not installed")
        design = self.env["report.designer.report"].create(
            {
                "name": "Journal entry sheet",
                "model_id": self.env["ir.model"]._get("account.move").id,
                "design": json.dumps(self.make_design([self.text_el("t1", "x")])),
            }
        )
        self.assertFalse(design.report_action_id.sudo().is_invoice_report)
        design.replaces_report_id = self.env.ref("account.account_invoices")
        self.assertTrue(design.report_action_id.sudo().is_invoice_report)
