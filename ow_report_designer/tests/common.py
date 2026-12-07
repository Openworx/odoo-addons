import json

from odoo.tests.common import TransactionCase, new_test_user


class ReportDesignerCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.designer = new_test_user(
            cls.env, login="rd_designer", groups="base.group_user,ow_report_designer.group_report_designer_user"
        )
        cls.designer2 = new_test_user(
            cls.env, login="rd_designer2", groups="base.group_user,ow_report_designer.group_report_designer_user"
        )
        cls.employee = new_test_user(cls.env, login="rd_employee", groups="base.group_user")
        cls.partner = cls.env["res.partner"].create({"name": "RD Test Partner", "comment": "<p>Hello <b>world</b></p>"})
        cls.partner_model = cls.env["ir.model"]._get("res.partner")
        cls.report = (
            cls.env["report.designer.report"]
            .with_user(cls.designer)
            .create(
                {
                    "name": "RD Test Report",
                    "model_id": cls.partner_model.id,
                    "design": json.dumps(cls.make_design([cls.text_el("t1", "Hello")])),
                }
            )
        )

    @staticmethod
    def make_design(elements, **settings):
        base = {"paper_format": "a4", "margin_top": 15, "margin_bottom": 12}
        base.update(settings)
        return {"version": 1, "settings": base, "elements": elements}

    @staticmethod
    def text_el(eid, content, **kw):
        el = {"id": eid, "type": "text", "x": 10, "y": 30, "w": 60, "h": 8, "content": content, "style": {}}
        el.update(kw)
        return el

    def render(self, design, doc=None, report=None):
        renderer = self.env["report.designer.renderer"]
        return renderer.render_document(design, doc or self.partner, report or self.report)
