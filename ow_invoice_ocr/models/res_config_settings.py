from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ow_ocr_provider_id = fields.Many2one(
        related='company_id.ow_ocr_provider_id', readonly=False)
    ow_ocr_mode = fields.Selection(
        related='company_id.ow_ocr_mode', readonly=False, required=True)
    ow_ocr_single_line_per_tax = fields.Boolean(
        related='company_id.ow_ocr_single_line_per_tax', readonly=False)
