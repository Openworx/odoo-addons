from odoo.tests import tagged

from ..models.designer_renderer import barcode_png
from ..models.report_designer_report import compute_band_margins
from .common import ReportDesignerCase


@tagged("post_install", "-at_install")
class TestRenderer(ReportDesignerCase):
    def test_style_values_cannot_break_out_of_attributes(self):
        payload = 'red"><script>alert(1)</script><x y="'
        design = self.make_design(
            [
                self.text_el(
                    "t1",
                    "<b>content</b>",
                    style={
                        "color": payload,
                        "fill": payload,
                        "fontFamily": payload,
                        "align": payload,
                        "fontSize": payload,
                        "lineHeight": payload,
                    },
                ),
                {"id": "r1", "type": "rectangle", "x": 0, "y": 40, "w": 10, "h": 10,
                 "style": {"borderColor": payload, "borderWidth": payload, "fill": payload}},
                {"id": "l1", "type": "line", "x": 0, "y": 50, "w": 10, "h": 1, "style": {"color": payload}},
                {"id": "i1", "type": "image", "x": 0, "y": 60, "w": 10, "h": 10,
                 "image": {"kind": "static", "data": 'data:image/png;base64,AAAA" onerror="alert(1)'},
                 "style": {"objectFit": payload}},
                {"id": "tb", "type": "table", "x": 0, "y": 80, "w": 100, "h": 40, "source": "child_ids",
                 "columns": [{"field": "name", "label": payload, "width": payload, "align": payload}],
                 "style": {"borderColor": payload, "zebraColor": payload, "tableBorderWidth": payload}},
                {"id": "f1", "type": "footer", "x": 0, "y": 280, "w": 190, "h": 10, "content": payload,
                 "style": {"color": payload, "align": payload, "fontSize": payload}},
                {"id": "p1", "type": "page_number", "x": 0, "y": 285, "w": 40, "h": 6,
                 "style": {"color": payload, "align": payload, "format": payload}},
                {"id": "s1", "type": "signature", "x": 0, "y": 120, "w": 40, "h": 10, "content": payload,
                 "style": {"color": payload}},
            ]
        )
        rendered = self.render(design)
        html = rendered["body"] + (rendered["footer"] or "")
        self.assertNotIn("<script", html)
        self.assertNotIn("onerror", html)
        self.assertNotIn('<x y="', html)
        # text content is escaped, not dropped
        self.assertIn("&lt;b&gt;content&lt;/b&gt;", html)

    def test_valid_styles_are_kept(self):
        design = self.make_design(
            [self.text_el("t1", "x", style={"color": "#ff0000", "align": "right", "fill": "rgb(1, 2, 3)",
                                            "fontFamily": "Georgia, 'Times New Roman', serif"})]
        )
        body = self.render(design)["body"]
        self.assertIn("color:#ff0000", body)
        self.assertIn("text-align:right", body)
        self.assertIn("background-color:rgb(1, 2, 3)", body)
        self.assertIn("font-family:Georgia, 'Times New Roman', serif", body)

    def test_malformed_numbers_do_not_break_the_report(self):
        design = self.make_design(
            [
                self.text_el("t1", "still here", x="abc", y=None, w="nan", h={}),
                {"id": "pb", "type": "pagebreak", "y": "oops"},
            ],
            margin_top="x",
        )
        self.assertIn("still here", self.render(design)["body"])

    def test_html_field_is_rendered_as_text(self):
        value = self.env["report.designer.renderer"].format_value(self.partner, "comment")
        self.assertNotIn("<", value)
        self.assertIn("Hello", value)
        self.assertIn("world", value)

    def test_band_margins_follow_the_record_paper_format(self):
        # no paper_format in the design settings: the record's (landscape, 210 mm high) wins
        design = {"settings": {}, "elements": [{"id": "f", "type": "footer", "x": 0, "y": 200, "w": 10, "h": 5}]}
        _mt, mb = compute_band_margins(design, "a4_landscape")
        self.assertAlmostEqual(mb, 10.0)
        self.report.paper_format = "a4_landscape"
        rendered = self.render(design)
        self.assertEqual(rendered["mb"], "10")

    def test_table_flags_rows_that_do_not_fit(self):
        self.env["res.partner"].create([{"name": "Child %s" % i, "parent_id": self.partner.id} for i in range(30)])
        table = {"id": "tb", "type": "table", "x": 0, "y": 30, "w": 100, "h": 15, "source": "child_ids",
                 "flow": False, "columns": [{"field": "name", "label": "Name"}], "style": {"fontSize": 10}}
        body = self.render(self.make_design([table]))["body"]
        self.assertIn("more lines not shown", body)
        table["h"] = 250
        body = self.render(self.make_design([table]))["body"]
        self.assertNotIn("more lines not shown", body)

    def test_table_rows_are_not_read_as_superuser(self):
        rows = self.env["report.designer.renderer"]._resolve_recordset(
            self.partner.with_user(self.employee), "child_ids"
        )
        self.assertFalse(rows.env.su)

    def _flow_design(self, **table_kw):
        table = {"id": "tb", "type": "table", "x": 12, "y": 60, "w": 150, "h": 20, "source": "child_ids",
                 "columns": [{"field": "name", "label": "Name"}], "style": {"fontSize": 10}}
        table.update(table_kw)
        return self.make_design([
            self.text_el("title", "TITLE", y=20),
            table,
            self.text_el("side", "SIDE", x=170, y=65),  # beside the table: stays put
            self.text_el("total", "TOTAL", y=85),        # below the table: moves along
        ])

    def test_long_table_flows_and_pushes_the_content_below(self):
        names = ["Line %03d" % i for i in range(120)]
        self.env["res.partner"].create([{"name": n, "parent_id": self.partner.id} for n in names])
        body = self.render(self._flow_design())["body"]
        self.assertIn("rp-flow", body)
        self.assertNotIn("more lines not shown", body)
        for name in names:
            self.assertIn(name, body)
        # header row repeated on every sheet, rows never split
        self.assertIn('<thead style="display:table-header-group;">', body)
        self.assertIn('<tr style="page-break-inside:avoid;">', body)
        # TITLE/SIDE above the table bottom keep their absolute place, TOTAL follows the table
        above = body.index("rp-flow-above")
        table = body.index("rp-flow-table")
        below = body.index("rp-flow-below")
        self.assertTrue(above < body.index("TITLE") < table)
        self.assertTrue(above < body.index("SIDE") < table)
        self.assertGreater(body.index("TOTAL"), body.index(names[-1]))
        self.assertGreater(body.index("TOTAL"), below)
        # TOTAL sits 5 mm below the table's design bottom (60 + 20)
        self.assertIn("top:5mm", body[below:])
        # table keeps its design position and minimum height
        self.assertIn("margin-left:12mm;width:150mm;min-height:20mm", body)

    def test_flow_can_be_switched_off(self):
        body = self.render(self._flow_design(flow=False))["body"]
        self.assertNotIn("rp-flow", body)
        self.assertNotIn("display:table-header-group", body)

    def test_flow_page_keeps_page_breaks(self):
        design = self._flow_design()
        design["elements"].append({"id": "pb", "type": "pagebreak", "x": 0, "y": 150, "w": 190, "h": 4})
        design["elements"].append(self.text_el("p2", "PAGE TWO", y=170))
        body = self.render(design)["body"]
        self.assertEqual(body.count("rp-page-wrap"), 2)
        self.assertIn("page-break-after:always", body.split("PAGE TWO")[0])
        self.assertIn("PAGE TWO", body)

    def test_page_counters_stay_raw_html(self):
        """wkhtmltopdf only fills real <span class="page"/> elements."""
        design = self.make_design([
            {"id": "f", "type": "footer", "x": 0, "y": 283, "w": 210, "h": 14, "content": "Thanks <b>",
             "style": {"showPage": True}},
            {"id": "p", "type": "page_number", "x": 150, "y": 290, "w": 40, "h": 6, "style": {"format": "page_of"}},
        ])
        footer = self.render(design)["footer"]
        self.assertEqual(footer.count('<span class="page"/>'), 2)
        self.assertEqual(footer.count('<span class="topage"/>'), 2)
        self.assertNotIn("&lt;span", footer)
        self.assertIn("Thanks &lt;b&gt;", footer)  # user text still escaped

    def test_footer_top_line(self):
        footer_el = {"id": "f", "type": "footer", "x": 0, "y": 281.5, "w": 210, "h": 15.5,
                     "style": {"topLine": True, "topLineColor": "#16736b", "topLineWidth": 1}}
        footer = self.render(self.make_design([footer_el]))["footer"]
        self.assertIn("border-top:1mm solid #16736b", footer)
        footer_el["style"]["topLineColor"] = 'red;"><script>'
        footer = self.render(self.make_design([footer_el]))["footer"]
        self.assertNotIn("<script", footer)

    def test_demo_designs_keep_footer_rules_in_the_footer(self):
        """A loose line just above the footer would travel with the content
        below a flowing table; the demo designs use the footer's own rule."""
        from ..models import demo_designs

        for spec in demo_designs.get_demo_specs():
            design = spec["design"]()
            ids = [e.get("id") for e in design["elements"]]
            self.assertNotIn("ln_foot", ids, spec["name"])

    def test_zero_numbers_are_printed(self):
        renderer = self.env["report.designer.renderer"]
        partner = self.env["res.partner"].create({"name": "Zero", "partner_latitude": 0.0, "color": 0})
        self.assertTrue(renderer.format_value(partner, "partner_latitude").startswith("0"))
        self.assertEqual(renderer.format_value(partner, "color"), "0")
        # empty non-numeric values stay empty
        self.assertEqual(renderer.format_value(partner, "email"), "")

    def test_barcodes_need_no_extra_package(self):
        png = b"\x89PNG"
        for symbology, value in [
            ("code128", "S00042"), ("code39", "ABC-1"), ("ean13", "5901234123457"), ("ean8", "96385074"),
            ("upca", "042100005264"), ("itf", "12345678"), ("pzn", "12345678"),
        ]:
            self.assertTrue(barcode_png(self.env, "barcode", symbology, value, 60, 15).startswith(png), symbology)
        self.assertTrue(barcode_png(self.env, "qrcode", None, "https://example.com").startswith(png))
        html = self.env["report.designer.renderer"]._barcode_html(
            {"type": "barcode", "symbology": "ean13", "value": "5901234123457", "w": 60, "h": 15}, self.partner
        )
        self.assertIn("data:image/png;base64,", html)
