from odoo import api, fields, models

MAX_VERSIONS = 30  # kept per report; older ones are pruned on save


class ReportDesignerVersion(models.Model):
    """A saved state of a design: written on every Save in the designer, so a
    previous version can be restored."""

    _name = "report.designer.version"
    _description = "Report Designer Version"
    _order = "id desc"

    report_id = fields.Many2one("report.designer.report", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="report_id.company_id", store=True)
    name = fields.Char(string="Report Name")
    design = fields.Text(required=True)
    model = fields.Char()
    paper_format = fields.Char()

    @api.model
    def _prune(self, report):
        old = self.sudo().search([("report_id", "=", report.id)], offset=MAX_VERSIONS)
        old.unlink()
