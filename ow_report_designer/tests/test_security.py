import json

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import ReportDesignerCase


@tagged("post_install", "-at_install")
class TestSecurity(ReportDesignerCase):
    def test_designer_rpc_methods_need_the_designer_group(self):
        report = self.report.with_user(self.employee)
        design = json.dumps(self.make_design([{"id": "f", "type": "field", "field": "name"}]))
        with self.assertRaises(AccessError):
            report.get_sample_data(design)
        with self.assertRaises(AccessError):
            report.action_preview(design)
        with self.assertRaises(AccessError):
            report.get_model_field_tree()
        # still readable (printing templates needs it)
        self.assertTrue(report.design)

    def test_sample_data_for_the_owner(self):
        design = json.dumps(self.make_design([{"id": "f", "type": "field", "field": "name"}]))
        out = self.report.with_user(self.designer).get_sample_data(design)
        self.assertIn("f", out["fields"])

    def test_design_override_is_scoped_and_needs_write_access(self):
        evil = json.dumps(self.make_design([self.text_el("t", "EVIL")]))
        ctx = {"rp_design": evil, "rp_design_report_id": self.report.id}
        # reader: stored design
        as_employee = self.report.with_user(self.employee).with_context(**ctx)
        self.assertEqual(as_employee._get_design_raw(), self.report.design)
        # other designer without write access on it: stored design
        as_other = self.report.with_user(self.designer2).with_context(**ctx)
        self.assertEqual(as_other._get_design_raw(), self.report.design)
        # owner, but override aimed at another report id: stored design
        as_owner = self.report.with_user(self.designer).with_context(rp_design=evil, rp_design_report_id=-1)
        self.assertEqual(as_owner._get_design_raw(), self.report.design)
        # owner, scoped override: honoured (designer preview)
        self.assertEqual(self.report.with_user(self.designer).with_context(**ctx)._get_design_raw(), evil)

    def test_designers_only_edit_their_own_reports(self):
        with self.assertRaises(AccessError):
            self.report.with_user(self.designer2).write({"name": "hijacked"})
        with self.assertRaises(AccessError):
            self.report.with_user(self.designer2).save_design("hijacked", self.report.design, {})
        self.report.with_user(self.designer).write({"name": "renamed"})
        self.assertEqual(self.report.name, "renamed")

    def test_report_values_are_not_rpc_callable(self):
        self.assertTrue(getattr(type(self.report).get_report_values, "_api_private", False))
        renderer = type(self.env["report.designer.renderer"])
        self.assertTrue(getattr(renderer.render_document, "_api_private", False))
        self.assertTrue(getattr(renderer.format_value, "_api_private", False))

    def test_non_admin_designer_can_create_and_save(self):
        """ir.model / ir.actions.report are not readable by plain users in v19."""
        Report = self.env["report.designer.report"].with_user(self.designer2)
        action = Report.action_new_designer()
        report = Report.browse(action["params"]["report_id"])
        res = report.save_design("Mine", self.report.design, {"model": "res.partner", "paper_format": "a5"})
        self.assertEqual(res["name"], "Mine")
        self.assertTrue(report.sudo().report_action_id)
        self.assertEqual(report.sudo().report_action_id.paperformat_id.format, "A5")
        print_action = report.action_print_directly()
        # a fresh db first opens the document-layout wizard (act_window)
        self.assertIn(print_action["type"], ("ir.actions.report", "ir.actions.act_window"))
