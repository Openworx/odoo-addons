import json
from unittest.mock import patch

from odoo.tests import tagged

from ..models import builtin_templates
from .common import ReportDesignerCase


@tagged("post_install", "-at_install")
class TestBuiltinTemplates(ReportDesignerCase):
    def _field_paths(self, design):
        """(model-relative path, is_table_column, table source) of every field
        used by a design."""
        for el in design["elements"]:
            if el.get("field") and el.get("type") in ("field", "barcode", "qrcode"):
                yield el["field"], None
            if el.get("type") == "table":
                yield el["source"], None
                for col in el.get("columns") or []:
                    yield col["field"], el["source"]

    def _check_path(self, model, path):
        Model = self.env[model]
        for part in path.split("."):
            self.assertIn(part, Model._fields, "%s: unknown field %r in %r" % (model, part, path))
            field = Model._fields[part]
            if field.relational:
                Model = self.env[field.comodel_name]
        return Model

    def test_template_fields_exist(self):
        """Every field path of every template exists in Odoo (for the apps
        installed in this database)."""
        for spec in builtin_templates.get_builtin_specs():
            if spec["model"] not in self.env:
                continue
            design = spec["design"]()
            for path, source in self._field_paths(design):
                if source:
                    line_model = self._check_path(spec["model"], source)._name
                    self._check_path(line_model, path)
                else:
                    self._check_path(spec["model"], path)

    def test_templates_render_and_translate_their_texts(self):
        renderer = self.env["report.designer.renderer"]
        for spec in builtin_templates.get_builtin_specs():
            if spec["model"] not in self.env:
                continue
            design = spec["design"]()
            for el in design["elements"]:
                if el.get("type") == "text" and el.get("content") in builtin_templates.TRANSLATIONS:
                    self.assertIn("nl_NL", el["translations"], el["content"])
            record = self.env[spec["model"]].search([], limit=1)
            if record:
                html = renderer.render_document(design, record, self.report)
                self.assertTrue(html["body"], spec["id"])

    def test_uninstalled_models_are_hidden(self):
        specs = builtin_templates.get_builtin_specs() + [
            {"id": "x", "name": "X", "model": "x.not.installed", "description": "", "design": builtin_templates.invoice}
        ]
        with patch.object(builtin_templates, "get_builtin_specs", return_value=specs):
            templates = self.env["report.designer.report"].with_user(self.designer).get_builtin_templates()
        ids = [t["id"] for t in templates]
        self.assertNotIn("x", ids)
        self.assertIn("builtin_partner", ids)
        for tpl in templates:
            self.assertTrue(tpl["model_name"])
            design = json.loads(tpl["design"]) if isinstance(tpl["design"], str) else tpl["design"]
            self.assertTrue(design["elements"], tpl["id"])

    def test_section_and_note_lines(self):
        if "sale.order" not in self.env:
            self.skipTest("sale not installed")
        self.env["res.lang"]._activate_lang("nl_NL")
        partner = self.env["res.partner"].create({"name": "Klant NL", "lang": "nl_NL"})
        product = self.env["product.product"].create({"name": "Desk", "list_price": 100})
        order = self.env["sale.order"].create(
            {
                "partner_id": partner.id,
                "order_line": [
                    (0, 0, {"display_type": "line_section", "name": "Office furniture"}),
                    (0, 0, {"product_id": product.id, "product_uom_qty": 2, "price_unit": 100}),
                    (0, 0, {"display_type": "line_note", "name": "Assembly\nincluded"}),
                ],
            }
        )
        report = self.env["report.designer.report"].create(
            {
                "name": "SO",
                "model_id": self.env["ir.model"]._get("sale.order").id,
                "design": json.dumps(builtin_templates.sale_order()),
            }
        )
        # rendered in the customer's language (report language "auto")
        body = str(report.get_report_values(order, report.id)[order.id]["body"])
        self.assertIn('colspan="7"', body)
        self.assertIn("Office furniture", body)
        self.assertIn("Assembly<br>included", body)
        self.assertIn("Omschrijving", body)  # column label in the customer's language
        # the section / note rows carry no quantities or prices
        section_row = body.split("Office furniture")[0].rsplit("<tr", 1)[1]
        self.assertNotIn("0.00", section_row + body.split("Office furniture")[1].split("</tr>")[0])

    def test_date_only(self):
        renderer = self.env["report.designer.renderer"]
        # write_date: a datetime field every model has
        full = renderer.format_value(self.partner, "write_date")
        short = renderer.format_value(self.partner, "write_date", date_only=True)
        self.assertIn(":", full)
        self.assertNotIn(":", short)
        self.assertTrue(short)

    def test_canvas_sample_rows_mark_section_lines(self):
        if "sale.order" not in self.env:
            self.skipTest("sale not installed")
        partner = self.env["res.partner"].create({"name": "Canvas"})
        self.env["sale.order"].create(
            {
                "partner_id": partner.id,
                "order_line": [
                    (0, 0, {"display_type": "line_section", "name": "Zone A"}),
                    (0, 0, {"product_id": self.env["product.product"].create({"name": "Lamp"}).id}),
                ],
            }
        )
        design = builtin_templates.sale_order()
        design["settings"]["model"] = "sale.order"
        report = self.env["report.designer.report"].create(
            {"name": "SO canvas", "model_id": self.env["ir.model"]._get("sale.order").id}
        )
        rows = report.get_sample_data(json.dumps(design))["tables"]["tbl"]
        self.assertEqual(rows[0], {"kind": "line_section", "text": "Zone A"})
        self.assertIsInstance(rows[1], list)
