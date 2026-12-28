"""Built-in starting points for the most common business documents.

Offered under *Start from Template* in the designer (only for models that are
installed). Unlike the demo designs these are always available, also without
demo data. Static texts carry translations for the most common languages; the
renderer picks the one of the report language (``_tr``, nl_BE -> nl_NL, ...).

All coordinates are millimetres on A4 portrait, like the designer canvas.
"""

from .demo_designs import ACCENT, ACCENT_SOFT, HAIR, INK, INK_SOFT, _el, _field, _footer, _settings

TRANSLATIONS = {
    "Customer": {"nl_NL": "Klant", "de_DE": "Kunde", "fr_FR": "Client", "es_ES": "Cliente"},
    "Vendor": {"nl_NL": "Leverancier", "de_DE": "Lieferant", "fr_FR": "Fournisseur", "es_ES": "Proveedor"},
    "Delivery Address": {
        "nl_NL": "Afleveradres", "de_DE": "Lieferadresse", "fr_FR": "Adresse de livraison",
        "es_ES": "Dirección de entrega",
    },
    "Date": {"nl_NL": "Datum", "de_DE": "Datum", "fr_FR": "Date", "es_ES": "Fecha"},
    "Expiration": {"nl_NL": "Geldig tot", "de_DE": "Gültig bis", "fr_FR": "Expiration", "es_ES": "Vencimiento"},
    "Salesperson": {"nl_NL": "Verkoper", "de_DE": "Verkäufer", "fr_FR": "Vendeur", "es_ES": "Comercial"},
    "Your Reference": {
        "nl_NL": "Uw referentie", "de_DE": "Ihre Referenz", "fr_FR": "Votre référence", "es_ES": "Su referencia",
    },
    "Payment Terms": {
        "nl_NL": "Betalingstermijn", "de_DE": "Zahlungsbedingungen", "fr_FR": "Conditions de paiement",
        "es_ES": "Condiciones de pago",
    },
    "Invoice Date": {
        "nl_NL": "Factuurdatum", "de_DE": "Rechnungsdatum", "fr_FR": "Date de facturation", "es_ES": "Fecha de factura",
    },
    "Due Date": {"nl_NL": "Vervaldatum", "de_DE": "Fälligkeitsdatum", "fr_FR": "Échéance", "es_ES": "Vencimiento"},
    "Source": {"nl_NL": "Bron", "de_DE": "Herkunft", "fr_FR": "Origine", "es_ES": "Origen"},
    "Order": {"nl_NL": "Order", "de_DE": "Auftrag", "fr_FR": "Commande", "es_ES": "Pedido"},
    "Order Date": {"nl_NL": "Orderdatum", "de_DE": "Bestelldatum", "fr_FR": "Date de commande", "es_ES": "Fecha de pedido"},
    "Buyer": {"nl_NL": "Inkoper", "de_DE": "Einkäufer", "fr_FR": "Acheteur", "es_ES": "Comprador"},
    "Scheduled Date": {
        "nl_NL": "Geplande datum", "de_DE": "Geplantes Datum", "fr_FR": "Date prévue", "es_ES": "Fecha prevista",
    },
    "Delivery Date": {
        "nl_NL": "Leverdatum", "de_DE": "Lieferdatum", "fr_FR": "Date de livraison", "es_ES": "Fecha de entrega",
    },
    "Description": {"nl_NL": "Omschrijving", "de_DE": "Beschreibung", "fr_FR": "Description", "es_ES": "Descripción"},
    "Product": {"nl_NL": "Product", "de_DE": "Produkt", "fr_FR": "Produit", "es_ES": "Producto"},
    "Quantity": {"nl_NL": "Aantal", "de_DE": "Menge", "fr_FR": "Quantité", "es_ES": "Cantidad"},
    "Unit": {"nl_NL": "Eenheid", "de_DE": "Einheit", "fr_FR": "Unité", "es_ES": "Unidad"},
    "Unit Price": {"nl_NL": "Prijs", "de_DE": "Einzelpreis", "fr_FR": "Prix unitaire", "es_ES": "Precio unitario"},
    "Disc.%": {"nl_NL": "Korting", "de_DE": "Rabatt %", "fr_FR": "Rem.%", "es_ES": "Desc.%"},
    "Taxes": {"nl_NL": "Btw", "de_DE": "Steuern", "fr_FR": "Taxes", "es_ES": "Impuestos"},
    "Amount": {"nl_NL": "Bedrag", "de_DE": "Betrag", "fr_FR": "Montant", "es_ES": "Importe"},
    "Expected Date": {
        "nl_NL": "Verwachte datum", "de_DE": "Erwartetes Datum", "fr_FR": "Date prévue", "es_ES": "Fecha esperada",
    },
    "Ordered": {"nl_NL": "Besteld", "de_DE": "Bestellt", "fr_FR": "Commandé", "es_ES": "Pedido"},
    "Delivered": {"nl_NL": "Geleverd", "de_DE": "Geliefert", "fr_FR": "Livré", "es_ES": "Entregado"},
    "Subtotal": {"nl_NL": "Subtotaal", "de_DE": "Zwischensumme", "fr_FR": "Sous-total", "es_ES": "Subtotal"},
    "Total": {"nl_NL": "Totaal", "de_DE": "Gesamt", "fr_FR": "Total", "es_ES": "Total"},
    "Amount Due": {
        "nl_NL": "Openstaand bedrag", "de_DE": "Offener Betrag", "fr_FR": "Montant dû", "es_ES": "Importe adeudado",
    },
    "Terms & Conditions": {
        "nl_NL": "Voorwaarden", "de_DE": "Bedingungen", "fr_FR": "Conditions", "es_ES": "Términos y condiciones",
    },
    "Notes": {"nl_NL": "Opmerkingen", "de_DE": "Bemerkungen", "fr_FR": "Remarques", "es_ES": "Notas"},
    "Payment Reference": {
        "nl_NL": "Betalingskenmerk", "de_DE": "Verwendungszweck", "fr_FR": "Communication", "es_ES": "Referencia de pago",
    },
    "Bank Account": {"nl_NL": "Bankrekening", "de_DE": "Bankkonto", "fr_FR": "Compte bancaire", "es_ES": "Cuenta bancaria"},
    "Signature": {"nl_NL": "Handtekening", "de_DE": "Unterschrift", "fr_FR": "Signature", "es_ES": "Firma"},
    "Received by": {"nl_NL": "Ontvangen door", "de_DE": "Empfangen von", "fr_FR": "Reçu par", "es_ES": "Recibido por"},
    "Delivery Slip": {"nl_NL": "Pakbon", "de_DE": "Lieferschein", "fr_FR": "Bon de livraison", "es_ES": "Albarán"},
    "Request for Quotation": {
        "nl_NL": "Offerteaanvraag", "de_DE": "Angebotsanfrage", "fr_FR": "Demande de prix",
        "es_ES": "Solicitud de presupuesto",
    },
    "Purchase Order": {
        "nl_NL": "Inkooporder", "de_DE": "Bestellung", "fr_FR": "Bon de commande", "es_ES": "Pedido de compra",
    },
    "VAT": {"nl_NL": "Btw-nr.", "de_DE": "USt-IdNr.", "fr_FR": "N° TVA", "es_ES": "NIF-IVA"},
    "on": {"nl_NL": "over", "de_DE": "auf", "fr_FR": "sur", "es_ES": "sobre"},
    "Rounding": {"nl_NL": "Afronding", "de_DE": "Rundung", "fr_FR": "Arrondi", "es_ES": "Redondeo"},
    "Thank you for your business!": {
        "nl_NL": "Bedankt voor uw vertrouwen!", "de_DE": "Vielen Dank für Ihren Auftrag!",
        "fr_FR": "Merci pour votre confiance !", "es_ES": "¡Gracias por su confianza!",
    },
}

LEFT, WIDTH = 12, 186  # content column, also the page margins: the header lines up with it
TABLE_Y, TABLE_H = 96, 56
BELOW = TABLE_Y + TABLE_H + 4  # first element below the table


def _tr(text):
    return dict(TRANSLATIONS.get(text, {}))


def _text(eid, x, y, w, h, content, **style):
    el = _el("text", eid, x, y, w, h, content=content, style=style)
    if TRANSLATIONS.get(content):
        el["translations"] = _tr(content)
    return el


def _caption(eid, x, y, text, w=80):
    return _text(eid, x, y, w, 5, text, fontSize=8, bold=True, color=ACCENT)


def _col(field, label, width, align="left", date_only=False):
    col = {"field": field, "label": label, "width": width, "align": align}
    if date_only:
        col["dateOnly"] = True
    if TRANSLATIONS.get(label):
        col["translations"] = _tr(label)
    return col


def _only_if(el, field):
    """Print ``el`` only when ``field`` has a value."""
    el["visibleIf"] = {"field": field, "op": "set"}
    return el


def _frame(title_els, info_rows, address_caption, address_field="partner_id", vat=False):
    """Shared top of every document: header band, accent rule, title, the
    label/value block on the right and the address block on the left. Empty
    values print nothing, their label neither."""
    els = [
        _el("header", "h1", 0, 0, 210, 26, style={"logo": True, "logoLeft": False, "fontSize": 9, "showVat": vat}),
        _el("rectangle", "accent", 0, 26, 210, 1.2, style={"fill": ACCENT, "borderWidth": 0, "borderColor": ACCENT}),
    ]
    els += title_els
    for i, (label, field) in enumerate(info_rows):
        y = 34 + i * 5.5
        els.append(_only_if(_text("l_info%s" % i, 118, y, 38, 5, label, fontSize=9, color=INK_SOFT), field))
        value = _field("f_info%s" % i, 156, y, 42, 5, field, fontSize=9, align="right", color=INK)
        value["dateOnly"] = True  # datetimes (order date, ...) without the time
        value["hideEmpty"] = True
        els.append(value)
    els += [
        _caption("l_addr", LEFT, 60, address_caption),
        _field("f_addr_name", LEFT, 65, 90, 6, "%s.display_name" % address_field, fontSize=11, bold=True, color=INK),
        _field("f_addr", LEFT, 71, 90, 18, "%s.contact_address" % address_field, fontSize=9.5, color=INK_SOFT),
    ]
    if vat:  # the customer's / vendor's VAT number (legally required on invoices)
        vat_field = "%s.vat" % address_field
        els += [
            _only_if(_text("l_vat", LEFT, 89.5, 20, 4.5, "VAT", fontSize=8.5, color=INK_SOFT), vat_field),
            dict(_field("f_vat", LEFT + 20, 89.5, 70, 4.5, vat_field, fontSize=8.5, color=INK), hideEmpty=True),
        ]
    return els


def _title(type_field=None, text=None):
    """Big document title (a field like type_name, or a fixed text) + number."""
    if type_field:
        title = _field("f_title", LEFT, 33, 100, 10, type_field, fontSize=20, bold=True, color=ACCENT)
    else:
        title = _text("t_title", LEFT, 33, 100, 10, text, fontSize=20, bold=True, color=ACCENT)
    return [title, _field("f_number", LEFT, 43.5, 100, 7, "name", fontSize=13, bold=True, color=INK)]


def _table(source, columns):
    return _el(
        "table",
        "tbl",
        LEFT,
        TABLE_Y,
        WIDTH,
        TABLE_H,
        source=source,
        rows=8,
        flow=True,
        columns=columns,
        style={
            "fontSize": 9,
            "borderColor": "#e3dfd5",
            "zebra": True,
            "zebraColor": ACCENT_SOFT,
            "tableHead": True,
            "tableBorderWidth": 0.4,
        },
    )


def _totals(y=BELOW):
    """Odoo's totals on the right below the table: untaxed amount, the tax per
    rate (legally required on invoices), accent total bar, amount due."""
    labels = {
        key: {"content": text, "translations": _tr(text)}
        for key, text in (("total", "Total"), ("due", "Amount Due"), ("on", "on"), ("rounding", "Rounding"))
    }
    return [
        _el(
            "taxtotals",
            "totals",
            112,
            y,
            86,
            32,
            labels=labels,
            style={
                "fontSize": 9.5,
                "color": INK,
                "totalFill": ACCENT,
                "totalColor": "#ffffff",
                "totalFontSize": 12,
                "showTotal": True,
                "showDue": True,
            },
        )
    ]


def _notes(caption, field, y=BELOW, w=92, h=26):
    return [
        _only_if(_caption("l_notes", LEFT, y, caption), field),
        dict(_field("f_notes", LEFT, y + 5, w, h, field, fontSize=8.5, color=INK_SOFT), hideEmpty=True),
    ]


def _signature(label, x=118, y=BELOW + 42, w=80):
    sig = _el("signature", "sig", x, y, w, 15, content=label)
    if TRANSLATIONS.get(label):
        sig["translations"] = _tr(label)
    return sig


def _page_footer(content=""):
    footer = _footer("ftr", 281.5, content=content, show_page=True, show_company=True, top_line=(HAIR, 0.5))
    if TRANSLATIONS.get(content):
        footer["translations"] = _tr(content)
    return footer


def _design(els):
    return {"version": 1, "settings": _settings(mt=27.5, mb=15.5, ml=LEFT, mr=LEFT), "elements": els}


def sale_order():
    els = _frame(
        _title(type_field="type_name"),
        [
            ("Date", "date_order"),
            ("Expiration", "validity_date"),
            ("Salesperson", "user_id.name"),
            ("Your Reference", "client_order_ref"),
            ("Payment Terms", "payment_term_id.name"),
        ],
        "Customer",
        vat=True,
    )
    els.append(
        _table(
            "order_line",
            [
                _col("name", "Description", 35),
                _col("product_uom_qty", "Quantity", 9, "right"),
                _col("product_uom_id.name", "Unit", 8),
                _col("price_unit", "Unit Price", 11, "right"),
                _col("discount", "Disc.%", 9, "right"),
                _col("tax_ids", "Taxes", 14, "right"),
                _col("price_subtotal", "Amount", 14, "right"),
            ],
        )
    )
    els += _totals()
    els += _notes("Terms & Conditions", "note")
    els.append(_signature("Signature"))
    els.append(_page_footer("Thank you for your business!"))
    return _design(els)


def invoice():
    els = _frame(
        _title(type_field="type_name"),
        [
            ("Invoice Date", "invoice_date"),
            ("Due Date", "invoice_date_due"),
            ("Source", "invoice_origin"),
            ("Your Reference", "ref"),
        ],
        "Customer",
        vat=True,
    )
    els.append(
        _table(
            "invoice_line_ids",
            [
                _col("name", "Description", 40),
                _col("quantity", "Quantity", 10, "right"),
                _col("product_uom_id.name", "Unit", 8),
                _col("price_unit", "Unit Price", 12, "right"),
                _col("tax_ids", "Taxes", 15, "right"),
                _col("price_subtotal", "Amount", 15, "right"),
            ],
        )
    )
    els += _totals()
    els += [
        _only_if(_caption("l_payref", LEFT, BELOW, "Payment Reference", w=66), "payment_reference"),
        dict(
            _field("f_payref", LEFT, BELOW + 5, 66, 5, "payment_reference", fontSize=9.5, bold=True, color=INK),
            hideEmpty=True,
        ),
        _only_if(_caption("l_bank", LEFT, BELOW + 11, "Bank Account", w=66), "partner_bank_id"),
        dict(
            _field("f_bank", LEFT, BELOW + 16, 66, 5, "partner_bank_id.acc_number", fontSize=9.5, color=INK),
            hideEmpty=True,
        ),
        # SEPA / EPC payment QR code (when enabled in the Accounting settings)
        _el("paymentqr", "payqr", LEFT + 68, BELOW, 22, 22),
    ]
    els += _notes("Notes", "narration", y=BELOW + 23, h=20)
    els.append(_page_footer("Thank you for your business!"))
    return _design(els)


def delivery_slip():
    els = _frame(
        _title(text="Delivery Slip"),
        [
            ("Order", "origin"),
            ("Scheduled Date", "scheduled_date"),
            ("Delivery Date", "date_done"),
        ],
        "Delivery Address",
    )
    els.append(_el("barcode", "bc", 140, 52, 58, 12, symbology="code128", field="name", value="WH/OUT/00001"))
    els.append(
        _table(
            "move_ids",
            [
                _col("product_id.display_name", "Product", 58),
                _col("product_uom_qty", "Ordered", 14, "right"),
                _col("quantity", "Delivered", 14, "right"),
                _col("product_uom.name", "Unit", 14),
            ],
        )
    )
    els += _notes("Notes", "note")
    els.append(_signature("Received by", y=BELOW))
    els.append(_page_footer())
    return _design(els)


def _purchase_info():
    return [
        ("Order Date", "date_order"),
        ("Your Reference", "partner_ref"),
        ("Buyer", "user_id.name"),
        ("Payment Terms", "payment_term_id.name"),
    ]


def request_for_quotation():
    els = _frame(_title(text="Request for Quotation"), _purchase_info(), "Vendor")
    els.append(
        _table(
            "order_line",
            [
                _col("name", "Description", 56),
                _col("date_planned", "Expected Date", 20, "center", date_only=True),
                _col("product_qty", "Quantity", 12, "right"),
                _col("product_uom_id.name", "Unit", 12),
            ],
        )
    )
    els += _notes("Notes", "note", w=WIDTH)
    els.append(_page_footer())
    return _design(els)


def purchase_order():
    els = _frame(_title(text="Purchase Order"), _purchase_info(), "Vendor", vat=True)
    els.append(
        _table(
            "order_line",
            [
                _col("name", "Description", 29),
                _col("date_planned", "Expected Date", 13, "center", date_only=True),
                _col("product_qty", "Quantity", 9, "right"),
                _col("product_uom_id.name", "Unit", 8),
                _col("price_unit", "Unit Price", 11, "right"),
                _col("tax_ids", "Taxes", 15, "right"),
                _col("price_subtotal", "Amount", 15, "right"),
            ],
        )
    )
    els += _totals()
    els += _notes("Notes", "note")
    els.append(_page_footer())
    return _design(els)


def get_builtin_specs():
    """id, name, description, model and design builder per built-in template."""
    return [
        {
            "id": "builtin_sale_order",
            "name": "Quotation / Sales Order",
            "model": "sale.order",
            "description": "Quotation or order (title follows the state): customer, order details, lines "
            "with sections and notes, totals, terms and signature.",
            "design": sale_order,
        },
        {
            "id": "builtin_invoice",
            "name": "Invoice / Credit Note",
            "model": "account.move",
            "description": "Customer invoice, credit note or vendor bill (title follows the type): lines, "
            "totals, amount due, payment reference and bank account.",
            "design": invoice,
        },
        {
            "id": "builtin_delivery_slip",
            "name": "Delivery Slip",
            "model": "stock.picking",
            "description": "Delivery slip with barcode, delivery address, ordered and delivered quantities "
            "and a 'Received by' signature.",
            "design": delivery_slip,
        },
        {
            "id": "builtin_rfq",
            "name": "Request for Quotation",
            "model": "purchase.order",
            "description": "Request for quotation to a vendor: products, expected dates and quantities, no prices.",
            "design": request_for_quotation,
        },
        {
            "id": "builtin_purchase_order",
            "name": "Purchase Order",
            "model": "purchase.order",
            "description": "Purchase order to a vendor: lines with prices and taxes, totals.",
            "design": purchase_order,
        },
    ]
