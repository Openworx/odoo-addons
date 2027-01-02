from odoo import SUPERUSER_ID, api

PREFIX = 'ow_invoice_ocr.'


def migrate(cr, version):
    """Convert the global OpenRouter settings into a provider for every company."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    params = env['ir.config_parameter'].search([('key', '=like', PREFIX + '%')])
    values = {param.key.removeprefix(PREFIX): param.value for param in params}
    if values.get('openrouter_api_key'):
        vals = {
            'name': 'OpenRouter',
            'provider_type': 'openrouter',
            'api_key': values['openrouter_api_key'],
            'pdf_engine': values.get('pdf_engine') or 'auto',
            'privacy_strict': (values.get('privacy_strict') or '').lower() in ('1', 'true', 'yes'),
        }
        # Leave out empty values, so that the defaults of the provider apply.
        vals.update({key: values[key] for key in ('model', 'base_url') if values.get(key)})
        provider = env['ow.ocr.provider'].create(vals)
        env['res.company'].with_context(active_test=False).search([]).write({
            'ow_ocr_provider_id': provider.id,
        })
    params.unlink()

    # The scan wizard is gone. Odoo does not clean up its table and the PDFs
    # uploaded to it; SQL because the model no longer exists.
    env['ir.attachment'].search([
        ('res_model', '=', 'ow.invoice.ocr.import'), ('res_field', '!=', False),
    ]).unlink()
    cr.execute('DROP TABLE IF EXISTS ow_invoice_ocr_import')
