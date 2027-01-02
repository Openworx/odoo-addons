{
    'name': 'Invoice OCR',
    'version': '19.0.2.2.0',
    'category': 'Accounting',
    'summary': 'Read vendor bills from PDF or image with AI',
    'description': """
Invoice OCR
===========

Reads vendor bills (PDF or image) with an AI model and fills in the draft bill,
for you to check before posting.

- "Digitize Document" button on draft vendor bills.
- Optionally automatic for uploads, drag-and-drop and email; runs in the background.
- Vendor, dates, reference, lines, taxes and IBAN; existing input is kept.
- One provider per company: OpenRouter, Mistral or any OpenAI-compatible server.
""",
    'author': 'Openworx',
    'website': 'https://www.openworx.nl',
    'depends': ['account'],
    'data': [
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'views/ow_ocr_provider_views.xml',
        'views/res_config_settings_views.xml',
        'views/account_move_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ow_invoice_ocr/static/src/**/*',
        ],
        'web.assets_unit_tests': [
            'ow_invoice_ocr/static/tests/**/*.test.js',
        ],
    },
    'application': True,
    'installable': True,
    'license': 'LGPL-3',
}
