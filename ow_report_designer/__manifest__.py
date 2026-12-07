{
    "name": "OW Report Designer – Drag & Drop PDF Reports",
    "summary": "Design invoices, quotations, delivery slips and any other PDF report by drag & "
               "drop: live record data, ready-made templates, totals & taxes per rate, payment QR, "
               "conditions, translations - and use them instead of Odoo's standard reports.",
    "description": """
OW Report Designer - design PDF reports visually, without QWeb, XML or code.

Designer
    * Full-screen drag & drop canvas with millimetre rulers, zoom, snapping
      guides, resize handles, undo/redo and keyboard shortcuts.
    * Any field of any model, relations included, from a searchable field
      tree; x2many fields become tables.
    * The canvas shows the values of a record you choose; Preview renders the
      real PDF.
    * Components: Text, Field, Table, Totals & Taxes, Image, Rectangle,
      Circle, Line, Barcode, QR Code, Payment QR, Signature, Page Break,
      Company Logo, Company Info, Header, Footer, Page Number.
    * A4, A5 and US Letter, portrait or landscape.

Templates
    * Built-in: Quotation / Sales Order, Invoice / Credit Note, Delivery
      Slip, Request for Quotation, Purchase Order, Contact Details Card,
      Product Pricelist Sheet (shown for the apps that are installed).
    * Save any design as a template.

Printing
    * Every design is a regular report in the Print menu of its model.
    * "Use instead of": a design replaces a standard report (e.g. the
      invoice) per company, in the Print menu, Send & Print, e-mail, the
      customer portal and stored invoice PDFs.
    * File name pattern ("Invoice {name}") and optional storage of the PDF
      as attachment.
    * Tables continue over several pages with a repeated header row;
      section and note lines print as full-width rows.

Business documents
    * Totals & Taxes: untaxed amount, tax per rate, cash rounding, total and
      amount due, from Odoo's own tax totals.
    * Payment QR code of invoices (SEPA/EPC and the other formats Odoo
      supports); company and customer VAT numbers.
    * Conditions per element ("show only if"), hide-when-empty, prefix,
      suffix, decimals, date without time, capitals.

Languages
    * Documents print in the language of their contact (or the user's, or a
      fixed language); texts are translatable per installed language.
    * Built-in templates translated into Dutch, German, French and Spanish.

Management
    * Version history (last 30 saves) with restore; export / import of
      designs as JSON.
    * Report Designer User and Manager groups, company-bound designs;
      printing runs with the rights of the current user.

""",
    "category": "Productivity",
    "version": "19.0.1.0.0",
    "author": "Openworx",
    "website": "https://www.openworx.nl",
    "license": "LGPL-3",
    "application": True,
    "depends": ["base", "web"],
    "data": [
        "security/report_designer_security.xml",
        "security/ir.model.access.csv",
        "views/report_designer_report_views.xml",
        "views/report_dynamic_templates.xml",
        "views/report_designer_menus.xml",
    ],
    "demo": [
        "demo/reports.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "ow_report_designer/static/src/core/**/*.js",
            "ow_report_designer/static/src/components/**/*.js",
            "ow_report_designer/static/src/**/*.xml",
            "ow_report_designer/static/src/**/*.scss",
        ],
    },
    "images": [
        "static/description/screenshot_designer.png",
        "static/description/screenshot_invoice_pdf.png",
        "static/description/screenshot_conditions.png",
        "static/description/screenshot_printing.png",
        "static/description/screenshot_translations.png",
        "static/description/screenshot_templates.png",
    ],
}
