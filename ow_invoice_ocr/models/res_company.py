from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    ow_ocr_provider_id = fields.Many2one(
        'ow.ocr.provider', string="AI Provider for Bills",
        ondelete='restrict', groups='base.group_system',
    )
    ow_ocr_mode = fields.Selection(
        selection=[
            ('no', "Do not digitize"),
            ('manual', "On demand only"),
            ('auto', "Automatically"),
        ],
        string="Digitize Vendor Bills", required=True, default='manual',
    )
    ow_ocr_single_line_per_tax = fields.Boolean(string="One Line per Tax Rate")
