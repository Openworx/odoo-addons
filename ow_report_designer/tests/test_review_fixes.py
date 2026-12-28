import base64
import io
import json

from PIL import Image

from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools.pdf import PdfFileReader

from ..models import builtin_templates
from .common import ReportDesignerCase


def png(color="red", size=(40, 20)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


@tagged("post_install", "-at_install")
class TestReportActionRights(ReportDesignerCase):
    """Designs are synced to their print action with sudo: a designer must never
    be able to point a design at somebody else's action."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.standard = cls.env["ir.actions.report"].create(
            {
                "name": "Standard Partner Sheet",
                "model": "res.partner",
                "report_name": "ow_report_designer.rd_test_foreign",
                "report_type": "qweb-html",
            }
        )

    def assertStandardUntouched(self):
        self.assertTrue(self.standard.exists())
        self.assertEqual(self.standard.name, "Standard Partner Sheet")
        self.assertEqual(self.standard.report_name, "ow_report_designer.rd_test_foreign")

    def test_designer_cannot_write_the_print_action(self):
        with self.assertRaises(AccessError):
            self.report.with_user(self.designer).write({"report_action_id": self.standard.id, "name": "x"})
        self.assertStandardUntouched()

    def test_designer_cannot_create_with_a_print_action(self):
        Report = self.env["report.designer.report"].with_user(self.designer)
        with self.assertRaises(AccessError):
            Report.create(
                {"name": "x", "model_id": self.partner_model.id, "report_action_id": self.standard.id}
            )
        self.assertStandardUntouched()

    def test_context_default_does_not_hijack_the_action(self):
        Report = self.env["report.designer.report"].with_user(self.designer)
        report = Report.with_context(default_report_action_id=self.standard.id).create(
            {"name": "x", "model_id": self.partner_model.id}
        )
        self.assertNotEqual(report.sudo().report_action_id, self.standard)
        self.assertEqual(report.sudo().report_action_id.report_designer_report_id, report.sudo())
        report.unlink()
        self.assertStandardUntouched()

    def test_context_default_does_not_bypass_the_replace_rights(self):
        Report = self.env["report.designer.report"].with_user(self.designer)
        with self.assertRaises(AccessError):
            Report.with_context(default_replaces_report_id=self.standard.id).create(
                {"name": "x", "model_id": self.partner_model.id}
            )

    def test_foreign_action_already_stored_is_left_alone(self):
        """Databases where the action was hijacked before this check existed."""
        for operation in ("archive", "unlink"):
            report = self.env["report.designer.report"].create(
                {"name": operation, "model_id": self.partner_model.id}
            )
            self.env.flush_all()
            self.env.cr.execute(
                "UPDATE report_designer_report SET report_action_id = %s WHERE id = %s", (self.standard.id, report.id)
            )
            report.invalidate_recordset()
            if operation == "archive":
                report.active = False
            else:
                report.unlink()
            self.assertStandardUntouched()

    def test_own_action_is_still_synced_and_removed(self):
        report = self.report.with_user(self.designer)
        action = report.sudo().report_action_id
        report.write({"name": "Renamed"})
        self.assertEqual(report.sudo().report_action_id, action)
        self.assertEqual(action.name, "Renamed")
        report.unlink()
        self.assertFalse(action.exists())


@tagged("post_install", "-at_install")
class TestImages(ReportDesignerCase):
    """Binary fields hold base64, not the image itself."""

    def setUp(self):
        super().setUp()
        self.renderer = self.env["report.designer.renderer"]
        self.partner.image_1920 = base64.b64encode(png("blue"))

    def test_company_logo(self):
        company = self.env.company
        company.logo = base64.b64encode(png())
        uri = self.renderer._company_logo_uri(company)
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(uri.split(",", 1)[1]), base64.b64decode(company.logo))
        header = {"id": "h", "type": "header", "x": 0, "y": 0, "w": 210, "h": 25}
        logo = {"id": "l", "type": "companylogo", "x": 10, "y": 40, "w": 40, "h": 20}
        rendered = self.render(self.make_design([header, logo]))
        self.assertIn(uri, rendered["header"])
        self.assertIn(uri, rendered["body"])

    def test_image_and_signature_fields(self):
        html = self.renderer._image_html({"image": {"kind": "field", "field": "image_1920"}}, self.partner)
        self.assertIn("data:image/png;base64,", html)
        html = self.renderer._signature_html({"imageField": "image_1920"}, self.partner)
        self.assertIn("data:image/png;base64,", html)

    def test_no_image(self):
        self.partner.image_1920 = False
        html = self.renderer._image_html({"image": {"kind": "field", "field": "image_1920"}}, self.partner)
        self.assertEqual(html, "")
        # a text field is no image
        html = self.renderer._image_html({"image": {"kind": "field", "field": "name"}}, self.partner)
        self.assertEqual(html, "")


@tagged("post_install", "-at_install")
class TestImageProportions(ReportDesignerCase):
    """wkhtmltopdf ignores object-fit: the renderer sizes the images itself."""

    def setUp(self):
        super().setUp()
        self.renderer = self.env["report.designer.renderer"]
        self.data = "data:image/png;base64," + base64.b64encode(png(size=(400, 100))).decode()

    def image(self, fit=None, w=40, h=40):
        el = {"type": "image", "w": w, "h": h, "image": {"kind": "static", "data": self.data}}
        return self.renderer._image_html(dict(el, style={"objectFit": fit} if fit else {}), self.partner)

    def test_static_image(self):
        self.assertIn("left:0mm;top:15mm;width:40mm;height:10mm;", self.image())
        self.assertIn("left:20mm;top:0mm;width:40mm;height:10mm;", self.image(w=80, h=10))
        self.assertIn("left:-60mm;top:0mm;width:160mm;height:40mm;", self.image("cover"))
        self.assertIn("width:105.833mm;height:26.458mm;", self.image("none"))
        self.assertIn("width:40mm;height:10mm;", self.image("scale-down"))
        self.assertIn("width:105.833mm;height:26.458mm;", self.image("scale-down", w=200, h=200))
        self.assertIn("width:100%;height:100%;object-fit:fill;", self.image("fill"))

    def test_logo_field_and_signature(self):
        logo = base64.b64encode(png(size=(400, 100)))
        self.env.company.logo = logo
        self.partner.image_1920 = logo
        box = {"w": 40, "h": 40}
        html = self.renderer._company_logo_html(box, self.env.company)
        self.assertIn("left:0mm;top:15mm;width:40mm;height:10mm;", html)
        html = self.renderer._image_html(dict(box, image={"kind": "field", "field": "image_1920"}), self.partner)
        self.assertIn("left:0mm;top:15mm;width:40mm;height:10mm;", html)
        # a signature uses the upper three quarters of its box
        html = self.renderer._signature_html(dict(box, imageField="image_1920"), self.partner)
        self.assertIn("left:0mm;top:10mm;width:40mm;height:10mm;", html)

    def test_qr_code_stays_square(self):
        html = self.renderer._barcode_html({"type": "qrcode", "value": "x", "w": 60, "h": 20}, self.partner)
        self.assertIn("left:20mm;top:0mm;width:20mm;height:20mm;", html)

    def test_svg_has_no_pixel_size(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 1"><rect width="4" height="1"/></svg>'
        self.data = "data:image/svg+xml;base64," + base64.b64encode(svg).decode()
        self.assertIn("width:100%;height:100%;", self.image())


@tagged("post_install", "-at_install")
class TestHeaderBand(ReportDesignerCase):
    """wkhtmltopdf knows no flexbox: the band is a table within the margins."""

    def setUp(self):
        super().setUp()
        self.env.company.write({"name": "RD Company", "logo": base64.b64encode(png(size=(400, 100)))})

    def header(self, style=None, x=0, w=210, **settings):
        el = {"id": "h", "type": "header", "x": x, "y": 0, "w": w, "h": 25, "style": style or {}}
        return self.render(self.make_design([el], **settings))["header"]

    def test_no_flexbox(self):
        self.assertNotIn("flex", self.header())
        self.assertNotIn("object-fit", self.header())

    def test_content_within_the_page_margins(self):
        self.assertIn("width:183mm;height:25mm;margin:0 0 0 12mm;", self.header(margin_left=12, margin_right=15))
        # the default margins
        self.assertIn("width:190mm;height:25mm;margin:0 0 0 10mm;", self.header())
        # a band that already starts at the margins needs no padding
        self.assertIn("width:190mm;height:25mm;margin:0 0 0 0mm;", self.header(x=10, w=190))

    def test_logo_side(self):
        right, left, none = self.header(), self.header({"logoLeft": True}), self.header({"logo": False})
        self.assertGreater(right.index("<img"), right.index("RD Company"))
        self.assertLess(left.index("<img"), left.index("RD Company"))
        self.assertNotIn("<img", none)
        self.assertIn("RD Company", none)


@tagged("post_install", "-at_install")
class TestBarcodeValue(ReportDesignerCase):
    def barcode(self, **el):
        base = {"type": "barcode", "symbology": "code128", "w": 60, "h": 15}
        return self.env["report.designer.renderer"]._barcode_html(dict(base, **el), self.partner)

    def test_field_wins_over_the_static_value(self):
        self.partner.ref = "REF-42"
        self.assertEqual(self.barcode(field="ref", value="1234567"), self.barcode(value="REF-42"))
        self.assertNotEqual(self.barcode(field="ref", value="1234567"), self.barcode(value="1234567"))

    def test_static_value_without_a_field(self):
        self.assertIn("data:image/png;base64,", self.barcode(field="", value="1234567"))

    def test_empty_field_prints_no_code(self):
        self.partner.ref = False
        self.assertEqual(self.barcode(field="ref", value="1234567"), "")
        self.assertEqual(self.barcode(field="ref"), "")

    def test_zero_is_a_value(self):
        self.partner.color = 0
        self.assertEqual(self.barcode(field="color", value="1234567"), self.barcode(value="0"))


@tagged("post_install", "-at_install")
class TestBatchPdf(ReportDesignerCase):
    """Odoo splits the PDF of several records on the outline of their headings."""

    def setUp(self):
        super().setUp()
        if self.env["ir.actions.report"].get_wkhtmltopdf_state() not in ("ok", "workers"):
            self.skipTest("wkhtmltopdf is not installed")

    def _streams(self, action, records):
        Reports = self.env["ir.actions.report"].with_context(force_report_rendering=True)
        with self.allow_pdf_render():
            streams, _type = Reports._pre_render_qweb_pdf(action.report_name, res_ids=records.ids)
        return {res_id: PdfFileReader(io.BytesIO(data["stream"].getvalue())) for res_id, data in streams.items()}

    def test_one_heading_per_document(self):
        body = self.render(self.make_design([self.text_el("t", "x")]))["body"]
        self.assertEqual(body.count("<h1"), 1)
        self.assertIn(self.partner.display_name, body.split("</h1>")[0])

    def test_batch_with_a_multi_page_document_is_split(self):
        table = {"id": "tb", "type": "table", "x": 12, "y": 60, "w": 150, "h": 20, "source": "child_ids",
                 "columns": [{"field": "name", "label": "Name"}], "style": {"fontSize": 10}}
        self.report.write({"design": json.dumps(self.make_design([self.text_el("t", "Title"), table]))})
        long, short, medium = self.env["res.partner"].create([{"name": n} for n in ("Long", "Short", "Medium")])
        for partner, count in ((long, 150), (medium, 80)):
            self.env["res.partner"].create(
                [{"name": "%s %03d" % (partner.name, i), "parent_id": partner.id} for i in range(count)]
            )
        streams = self._streams(self.report.report_action_id, long | short | medium)
        self.assertEqual(set(streams), set((long | short | medium).ids))
        self.assertGreater(streams[long.id].numPages, 1)
        self.assertEqual(streams[short.id].numPages, 1)
        self.assertGreater(streams[medium.id].numPages, 1)

    def test_send_and_print_of_several_invoices(self):
        if "account.move.send" not in self.env:
            self.skipTest("account is not installed")
        self.env.user.group_ids += self.env.ref("account.group_account_manager")
        if not self.env.company.chart_template:
            self.env["account.chart.template"].try_loading("generic_coa", company=self.env.company, install_demo=False)
        standard = self.env.ref("account.account_invoices")
        self.env["report.designer.report"].create(
            {
                "name": "Invoice design",
                "model_id": self.env["ir.model"]._get("account.move").id,
                "design": json.dumps(builtin_templates.invoice()),
                "replaces_report_id": standard.id,
            }
        )
        invoices = self.env["account.move"].create(
            [
                {
                    "move_type": "out_invoice",
                    "partner_id": self.partner.id,
                    "invoice_line_ids": [
                        (0, 0, {"name": "Line %s" % i, "quantity": 1, "price_unit": 10}) for i in range(count)
                    ],
                }
                for count in (90, 2)
            ]
        )
        invoices.action_post()
        data = {move: {"pdf_report": standard} for move in invoices}
        with self.allow_pdf_render():
            self.env["account.move.send"].with_context(force_report_rendering=True)._prepare_invoice_pdf_report(data)
        pages = [
            PdfFileReader(io.BytesIO(data[move]["pdf_attachment_values"]["raw"])).numPages for move in invoices
        ]
        self.assertGreater(pages[0], 1)
        self.assertEqual(pages[1], 1)


@tagged("post_install", "-at_install")
class TestDeliverySlipBarcode(ReportDesignerCase):
    def test_builtin_slip_encodes_the_picking(self):
        barcode = next(el for el in builtin_templates.delivery_slip()["elements"] if el["type"] == "barcode")
        self.assertEqual(barcode["field"], "name")
        renderer = self.env["report.designer.renderer"]
        # any record with a name: the template's example value must not be printed
        self.assertEqual(
            renderer._barcode_html(barcode, self.partner),
            renderer._barcode_html(dict(barcode, field="", value=self.partner.name), self.partner),
        )
