import base64
import secrets

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..services import ocr_client


class OwOcrProvider(models.Model):
    _name = 'ow.ocr.provider'
    _description = 'AI Provider for Invoice Recognition'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    provider_type = fields.Selection(
        selection=[
            ('openrouter', "OpenRouter"),
            ('mistral', "Mistral"),
            ('openai', "OpenAI-compatible"),
        ],
        string="Type", required=True, default='openrouter',
    )
    base_url = fields.Char(
        string="Base URL", required=True,
        compute='_compute_connection_defaults', store=True, readonly=False, precompute=True,
    )
    model = fields.Char(
        string="Model", required=True,
        compute='_compute_connection_defaults', store=True, readonly=False, precompute=True,
        help="Technical name of the model at this provider. The model must be able "
             "to read PDFs; check that with 'Test Connection'.",
    )
    api_key = fields.Char(string="API Key", copy=False, groups='base.group_system')
    pdf_engine = fields.Selection(
        selection=[
            ('auto', "Automatic"),
            ('native', "Native (the model reads the PDF itself)"),
            ('mistral-ocr', "mistral-ocr (paid OCR, also for scans)"),
            ('cloudflare-ai', "cloudflare-ai (free, text PDFs only)"),
        ],
        string="PDF Engine", required=True, default='auto',
    )
    privacy_strict = fields.Boolean(
        string="Strict Privacy",
        help="Only use underlying providers without data retention "
             "(zdr and data_collection=deny). Limits the choice of models.",
    )

    @api.depends('provider_type')
    def _compute_connection_defaults(self):
        for provider in self:
            client = ocr_client.CLIENTS.get(provider.provider_type)
            provider.base_url = client and client.default_base_url
            provider.model = client and client.default_model

    @api.onchange('provider_type')
    def _onchange_provider_type(self):
        # Prevent the key of one provider from being sent to another.
        self.api_key = False

    def _get_client(self):
        self.ensure_one()
        return ocr_client.CLIENTS[self.provider_type](
            base_url=self.base_url,
            api_key=self.api_key,
            model=self.model,
            pdf_engine=self.pdf_engine,
            privacy_strict=self.privacy_strict,
            translate=self.env._,
        )

    def _extract_invoice(self, content_b64, filename, mimetype='application/pdf'):
        """Read a PDF or image (base64) and return the invoice data as a dict."""
        try:
            return self._get_client().extract(content_b64, filename, mimetype)
        except ocr_client.OcrError as e:
            raise UserError(str(e)) from e

    def action_test_connection(self):
        """Let the model read a sample PDF.

        The invoice number is random, so a model that does not really read the
        PDF cannot make it up.
        """
        self.ensure_one()
        number = 'TEST-%06d' % secrets.randbelow(10 ** 6)
        pdf = ocr_client.build_sample_pdf([
            'Sample Vendor Ltd',
            'INVOICE',
            'Invoice number: %s' % number,
            'Invoice date: 2026-01-15',
            'Services  1 x 100.00  VAT 21%',
            'Subtotal EUR 100.00',
            'VAT 21% EUR 21.00',
            'Total EUR 121.00',
        ])
        data = self._extract_invoice(base64.b64encode(pdf), 'test.pdf')
        if str(data.get('invoice_number') or '').strip() != number:
            raise UserError(_(
                "The connection works, but model %s did not read the sample PDF "
                "correctly. Choose a model that can read PDFs.", self.model))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.name,
                'message': _("Connection OK. The model read the sample PDF correctly."),
                'type': 'success',
                'sticky': False,
            },
        }
