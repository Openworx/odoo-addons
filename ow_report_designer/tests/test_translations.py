import json

from odoo.tests import tagged

from .common import ReportDesignerCase


@tagged("post_install", "-at_install")
class TestTranslations(ReportDesignerCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("nl_NL")
        cls.env["res.lang"]._activate_lang("fr_FR")
        cls.nl_partner = cls.env["res.partner"].create({"name": "NL Klant", "lang": "nl_NL"})
        cls.en_partner = cls.env["res.partner"].create({"name": "EN Customer", "lang": "en_US"})
        cls.child = cls.env["res.partner"].create({"name": "Kind", "parent_id": cls.nl_partner.id})

    def design(self, lang=None):
        title = self.text_el("t", "INVOICE", translations={"nl_NL": "FACTUUR <b>", "fr_FR": ""})
        table = {
            "id": "tb", "type": "table", "x": 0, "y": 50, "w": 100, "h": 60, "source": "child_ids",
            "columns": [{"field": "name", "label": "Name", "translations": {"nl_NL": "Naam"}}],
        }
        footer = {"id": "f", "type": "footer", "x": 0, "y": 280, "w": 190, "h": 10,
                  "content": "Thank you", "translations": {"nl_NL": "Bedankt"},
                  "style": {"showCompany": False, "showPage": False}}
        settings = {"lang": lang} if lang else {}
        return self.make_design([title, table, footer], **settings)

    def render_values(self, design, partner):
        """Through get_report_values, exactly like a print."""
        self.report.write({"design": json.dumps(design)})
        Report = self.env["report.designer.report"]
        return Report.get_report_values(partner, self.report.id)[partner.id]

    def test_auto_prints_in_the_customers_language(self):
        values = self.render_values(self.design(), self.nl_partner)
        self.assertIn("FACTUUR &lt;b&gt;", values["body"])  # translated, still escaped
        self.assertNotIn("INVOICE", values["body"])
        self.assertIn("Naam", values["body"])
        self.assertIn("Bedankt", values["footer"])

    def test_language_without_translation_uses_default_text(self):
        values = self.render_values(self.design(), self.en_partner)
        self.assertIn("INVOICE", values["body"])
        self.assertIn("Name", values["body"])
        self.assertIn("Thank you", values["footer"])
        # empty translation (fr_FR) also falls back
        values = self.render_values(self.design(lang="fr_FR"), self.nl_partner)
        self.assertIn("INVOICE", values["body"])

    def test_fixed_language_wins_over_customer_language(self):
        values = self.render_values(self.design(lang="nl_NL"), self.en_partner)
        self.assertIn("FACTUUR", values["body"])

    def test_user_language_setting(self):
        report = self.report.with_user(self.designer)
        self.designer.lang = "en_US"
        report.write({"design": json.dumps(self.design(lang="user"))})
        values = report.env["report.designer.report"].get_report_values(self.nl_partner, report.id)
        self.assertIn("INVOICE", values[self.nl_partner.id]["body"])

    def test_document_uses_partner_id_language(self):
        renderer = self.env["report.designer.renderer"]
        # unknown / uninstalled language code: back to auto
        self.assertEqual(renderer._doc_lang({"settings": {}}, self.nl_partner), "nl_NL")
        self.assertEqual(renderer._doc_lang({"settings": {"lang": "xx_XX"}}, self.nl_partner), "nl_NL")
        # a model with partner_id -> res.partner (res.users here)
        user = self.env["res.users"].create({"name": "U", "login": "rd_u_lang", "partner_id": self.nl_partner.id})
        self.assertEqual(renderer._doc_lang({"settings": {}}, user), "nl_NL")

    def test_designer_preview_language_override(self):
        self.report.write({"design": json.dumps(self.design())})
        values = (
            self.env["report.designer.report"]
            .with_context(rp_lang="nl_NL")
            .get_report_values(self.en_partner, self.report.id)
        )
        self.assertIn("FACTUUR", values[self.en_partner.id]["body"])
        # not installed: ignored
        values = (
            self.env["report.designer.report"]
            .with_context(rp_lang="xx_XX")
            .get_report_values(self.en_partner, self.report.id)
        )
        self.assertIn("INVOICE", values[self.en_partner.id]["body"])

    def test_same_language_fallback(self):
        self.env["res.lang"]._activate_lang("nl_BE")
        renderer = self.env["report.designer.renderer"].with_context(lang="nl_BE")
        self.assertEqual(renderer._tr({"content": "X", "translations": {"nl_NL": "Y"}}, "content"), "Y")
