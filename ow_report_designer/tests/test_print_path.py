import json
from unittest.mock import patch

from odoo.addons.base.models.ir_actions_report import IrActionsReport as BaseIrActionsReport
from odoo.tests import tagged

from ..models.ir_actions_report import _BAND_CSS
from .common import ReportDesignerCase


class _Captured(Exception):
    pass


@tagged("post_install", "-at_install")
class TestPrintPath(ReportDesignerCase):
    def setUp(self):
        super().setUp()
        design = self.make_design(
            [
                {"id": "h", "type": "header", "x": 0, "y": 0, "w": 210, "h": 30, "style": {"logo": False}},
                {"id": "f", "type": "footer", "x": 10, "y": 280, "w": 190, "h": 10},
                self.text_el("t", "Body"),
            ]
        )
        self.report.with_user(self.designer).write({"design": json.dumps(design)})
        self.action = self.report.report_action_id
        self.assertTrue(self.action)

    def test_designer_design_found_through_report_ref(self):
        """The print routes render on an EMPTY ir.actions.report + report_ref."""
        found = self.env["ir.actions.report"]._designer_design(self.action.id)
        self.assertTrue(found)
        self.assertFalse(self.env["ir.actions.report"]._designer_design(False))

    def test_print_menu_rendering_gets_band_margins(self):
        captured = {}

        def fake_run(self_, bodies, report_ref=False, header=None, footer=None, landscape=None,
                     specific_paperformat_args=None, set_viewport_size=False):
            captured.update(args=specific_paperformat_args, header=header, footer=footer)
            raise _Captured()

        with patch.object(BaseIrActionsReport, "_run_wkhtmltopdf", fake_run), self.assertRaises(_Captured):
            # exactly what /report/pdf/<report_name>/<id> does
            self.env["ir.actions.report"].with_user(self.designer).with_context(
                force_report_rendering=True
            )._render_qweb_pdf(self.action.report_name, res_ids=[self.partner.id])
        args = captured["args"]
        self.assertEqual(args["data-report-margin-top"], 30.0)
        self.assertEqual(args["data-report-header-spacing"], 30.0)
        self.assertEqual(args["data-report-margin-bottom"], 17.0)
        self.assertIn(_BAND_CSS, captured["header"])
