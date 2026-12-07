"""Ready-made designs shipped as *demo data*.

Loaded through ``report.designer.report._load_demo_designs`` (demo/reports.xml)
so the demo instances appear in the Report Designer app out of the box and can
be printed straight from every model's Print menu.

All coordinates are millimetres from the top-left corner of the paper, like the
designer canvas.
"""

ACCENT = "#16736b"
ACCENT_DARK = "#0f5750"
ACCENT_SOFT = "#eef6f4"
INK = "#2f343b"
INK_SOFT = "#6b6555"
HAIR = "#d9d2c0"


def _style(**kw):
    return {k: v for k, v in kw.items() if v is not None}


def _el(etype, eid, x, y, w, h, **kw):
    d = {"id": eid, "type": etype, "x": x, "y": y, "w": w, "h": h, "style": _style(**kw.pop("style", {}))}
    d.update(kw)
    return d


def _text(eid, x, y, w, h, content, **style):
    return _el("text", eid, x, y, w, h, content=content, **{"style": style})


def _field(eid, x, y, w, h, field, **style):
    return _el("field", eid, x, y, w, h, field=field, **{"style": style})


def _label(eid, x, y, text):
    return _text(eid, x, y, 60, 5, text, fontSize=8, bold=True, color=ACCENT)


def _settings(paper="a4", mt=25.0, mb=14.0, ml=10.0, mr=10.0, rtype="pdf"):
    return {
        "paper_format": paper,
        "report_type": rtype,
        "margin_top": mt,
        "margin_bottom": mb,
        "margin_left": ml,
        "margin_right": mr,
    }


def _footer(eid, y, content="", show_page=True, show_company=True, size=8.5, top_line=None):
    style = {"showPage": show_page, "showCompany": show_company, "fontSize": size, "color": INK_SOFT}
    if top_line:
        color, width = top_line
        style.update(topLine=True, topLineColor=color, topLineWidth=width)
    return _el("footer", eid, 0, y, 210, 297 - y, content=content, style=style)


def _line(eid, x, y, w, color=HAIR, thickness=0.35):
    return _el("line", eid, x, y, w, 0.35, style={"color": color, "thicknessMm": thickness})


def sales_order_classic():
    els = [
        _el("header", "h1", 0, 0, 210, 26, style={"logo": True, "logoLeft": False, "fontSize": 9}),
        _el("rectangle", "accent", 0, 26, 210, 1.6, style={"fill": ACCENT, "borderWidth": 0, "borderColor": ACCENT}),
        _text("t_title", 12, 33, 120, 11, "SALES ORDER", fontSize=22, bold=True, color=ACCENT),
        _field("f_name", 138, 34, 60, 6, "name", fontSize=13, bold=True, align="right", color=INK),
        _field("f_date", 138, 40, 60, 5, "date_order", fontSize=9.5, align="right", color=INK_SOFT),
        _line("ln_head", 12, 49, 186),
        _label("l_cust", 12, 52, "CUSTOMER"),
        _field("f_cname", 12, 57, 88, 5, "partner_id.name", fontSize=11, bold=True, color=INK),
        _field("f_cstreet", 12, 62, 88, 5, "partner_id.street", fontSize=9.5, color=INK_SOFT),
        _field("f_czip", 12, 67, 26, 5, "partner_id.zip", fontSize=9.5, color=INK_SOFT),
        _field("f_ccity", 40, 67, 60, 5, "partner_id.city", fontSize=9.5, color=INK_SOFT),
        _field("f_ccountry", 12, 72, 88, 5, "partner_id.country_id.name", fontSize=9.5, color=INK_SOFT),
        _field("f_cphone", 12, 77, 88, 5, "partner_id.phone", fontSize=9.5, color=INK_SOFT),
        _field("f_cemail", 12, 82, 88, 5, "partner_id.email", fontSize=9.5, color=INK_SOFT),
        _field("f_cvat", 12, 87, 88, 5, "partner_id.vat", fontSize=9, color=INK_SOFT),
        _label("l_from", 120, 52, "FROM"),
        _el("companyinfo", "co1", 120, 57, 78, 30, style={"fontSize": 9, "color": INK_SOFT}),
        _text("l_saleman", 120, 90, 38, 5, "Salesperson", fontSize=9, color=INK_SOFT),
        _field("f_user", 160, 90, 38, 5, "user_id.name", fontSize=9, align="right", color=INK),
        _text("l_pay", 120, 95, 38, 5, "Payment Terms", fontSize=9, color=INK_SOFT),
        _field("f_pay", 158, 95, 40, 5, "payment_term_id.name", fontSize=9, align="right", color=INK),
        _text("l_ref", 120, 100, 38, 5, "Your Order", fontSize=9, color=INK_SOFT),
        _field("f_ref", 158, 100, 40, 5, "client_order_ref", fontSize=9, align="right", color=INK),
        _el(
            "table",
            "tbl",
            12,
            110,
            186,
            54,
            source="order_line",
            rows=8,
            columns=[
                {"field": "name", "label": "Description", "width": 46, "align": "left"},
                {"field": "product_id.default_code", "label": "Code", "width": 10, "align": "center"},
                {"field": "product_uom_qty", "label": "Qty", "width": 8, "align": "right"},
                {"field": "product_uom_id.name", "label": "UoM", "width": 8, "align": "center"},
                {"field": "price_unit", "label": "Unit Price", "width": 14, "align": "right"},
                {"field": "price_subtotal", "label": "Subtotal", "width": 14, "align": "right"},
            ],
            style={
                "fontSize": 9,
                "borderColor": "#c4d9d5",
                "zebra": True,
                "zebraColor": ACCENT_SOFT,
                "tableHead": True,
                "tableBorderWidth": 0.5,
            },
        ),
        _text("t_sub", 104, 168, 56, 5, "Subtotal", fontSize=9.5, align="right", color=INK_SOFT),
        _field("f_sub", 162, 168, 36, 5, "amount_untaxed", fontSize=9.5, align="right", color=INK),
        _text("t_tax", 104, 173.5, 56, 5, "Taxes", fontSize=9.5, align="right", color=INK_SOFT),
        _field("f_tax", 162, 173.5, 36, 5, "amount_tax", fontSize=9.5, align="right", color=INK),
        _el("rectangle", "tot_bg", 104, 180, 94, 9, style={"fill": ACCENT, "borderWidth": 0, "borderColor": ACCENT}),
        _text("t_tot", 108, 182, 40, 6, "TOTAL", fontSize=11, bold=True, color="#ffffff"),
        _field("f_tot", 140, 181.5, 54, 7, "amount_total", fontSize=13, bold=True, align="right", color="#ffffff"),
        _label("l_note", 12, 168, "NOTES"),
        _field("f_note", 12, 173, 86, 20, "note", fontSize=9, color=INK_SOFT),
        _el("signature", "sig", 108, 205, 90, 15, content="Authorised Signature"),
        _el("barcode", "bc", 140, 240, 58, 13, symbology="code128", field="name", value="SO-DEMO"),
        # the accent rule is part of the footer: it repeats on every sheet and
        # never travels with the content below a long order-lines table
        _footer("ftr", 281.5, content="Thank you for your business!", show_page=True, show_company=True,
                top_line=(ACCENT, 1.0)),
    ]
    return {"version": 1, "settings": _settings(mt=26.0, mb=14.0), "elements": els}


def sales_acknowledgement():
    letter = (
        "Dear Customer,\n\n"
        "Thank you very much for your order. This note confirms that we have received it and "
        "put it into our preparation queue. Our logistics team will pick, pack and ship every "
        "line listed below; as soon as your parcel leaves our warehouse you will receive a "
        "separate e-mail with the tracking reference.\n\n"
        "If anything about this order needs to be changed, just reply to the confirmation "
        "e-mail or call your salesperson - we will happily take care of it before the goods "
        "leave the dock.\n\n"
        "We appreciate your trust and look forward to delivering a great result."
    )
    els = [
        _el("header", "h1", 0, 0, 210, 22, style={"logo": True, "logoLeft": True, "fontSize": 9}),
        _line("ln_top", 0, 22, 210, color=ACCENT, thickness=1.2),
        _text("t_thanks", 12, 30, 150, 10, "Thank you for your order!", fontSize=19, bold=True, color=ACCENT),
        _text("t_ref", 12, 40, 40, 5, "Order", fontSize=9, bold=True, color=INK_SOFT),
        _field("f_name", 52, 40, 60, 5, "name", fontSize=10, bold=True, color=INK),
        _text("t_date_lbl", 120, 40, 26, 5, "Received", fontSize=9, bold=True, color=INK_SOFT),
        _field("f_date", 148, 40, 50, 5, "date_order", fontSize=10, align="right", color=INK),
        _text("t_dear", 12, 50, 120, 6, "Dear", fontSize=10.5, color=INK),
        _field("f_partner", 32, 50, 120, 6, "partner_id.name", fontSize=10.5, bold=True, color=INK),
        _text("t_letter", 12, 58, 186, 52, letter, fontSize=9.5, color="#43484f", lineHeight=1.5),
        _label("l_summary", 12, 116, "ORDER SUMMARY"),
        _el(
            "table",
            "tbl",
            12,
            121,
            186,
            26,
            source="order_line",
            rows=4,
            columns=[
                {"field": "name", "label": "Product", "width": 64, "align": "left"},
                {"field": "product_uom_qty", "label": "Qty", "width": 12, "align": "right"},
                {"field": "price_subtotal", "label": "Subtotal", "width": 20, "align": "right"},
            ],
            style={"fontSize": 9, "borderColor": "#c4d9d5", "zebraColor": ACCENT_SOFT, "tableBorderWidth": 0.5},
        ),
        _el("rectangle", "tot_bg", 118, 150, 80, 8, style={"fill": ACCENT, "borderWidth": 0, "borderColor": ACCENT}),
        _text("t_tot", 121, 151.5, 30, 5, "TOTAL", fontSize=10, bold=True, color="#ffffff"),
        _field("f_tot", 144, 151, 50, 6, "amount_total", fontSize=11.5, bold=True, align="right", color="#ffffff"),
        _el("signature", "sig", 122, 175, 76, 14, content="Sales Team"),
        _el("pagebreak", "pb", 12, 214, 186, 4),
        # --- page 2 (content below the break prints on the next sheet) ---
        _text("t_prep", 12, 222, 160, 8, "WAREHOUSE PREPARATION CHECKLIST", fontSize=14, bold=True, color=ACCENT),
        _text("t_prep_sub", 12, 229, 186, 5, "Tick each line after it has been picked and verified against the order.", fontSize=9, color=INK_SOFT),
        _el(
            "table",
            "tbl2",
            12,
            237,
            186,
            40,
            source="order_line",
            rows=6,
            columns=[
                {"field": "", "label": "\u2713", "width": 5, "align": "center"},
                {"field": "product_id.default_code", "label": "Code", "width": 14, "align": "left"},
                {"field": "name", "label": "Product", "width": 47, "align": "left"},
                {"field": "product_uom_qty", "label": "Qty", "width": 8, "align": "right"},
                {"field": "product_uom_id.name", "label": "UoM", "width": 8, "align": "center"},
            ],
            style={"fontSize": 9, "borderColor": "#c4d9d5", "zebraColor": ACCENT_SOFT, "tableBorderWidth": 0.5},
        ),
        _text("l_ship_lbl", 12, 280, 14, 5, "Ship to", fontSize=9, bold=True, color=INK_SOFT),
        _field("f_ship", 28, 280, 110, 5, "partner_id.street", fontSize=9, color=INK),
        _field("f_ship2", 12, 285, 110, 5, "partner_id.zip", fontSize=9, color=INK),
        _field("f_ship3", 28, 285, 110, 5, "partner_id.city", fontSize=9, color=INK),
        _el("signature", "sig2", 140, 276, 58, 14, content="Picked by"),
    ]
    return {"version": 1, "settings": _settings(mt=22.0, mb=14.0), "elements": els}


def modern_sales_order():
    w = 215.9  # US Letter width
    els = [
        _el("companylogo", "logo", 14, 8, 52, 13, style={"objectFit": "contain"}),
        _text("t_title", w - 90, 10, 76, 10, "Order", fontSize=24, italic=True, align="right", color=INK),
        _field("f_name", w - 90, 22, 76, 6, "name", fontSize=12, align="right", color=ACCENT, bold=True),
        _line("ln1", 14, 32, w - 28, color=INK, thickness=0.5),
        _line("ln2", 14, 33.2, w - 28, color=INK, thickness=0.25),
        _label("l_bill", 14, 38, "BILLED TO"),
        _field("f_bname", 14, 43, 90, 5, "partner_id.name", fontSize=10.5, bold=True, color=INK),
        _field("f_bstreet", 14, 48, 90, 5, "partner_id.street", fontSize=9, color=INK_SOFT),
        _field("f_bcity", 14, 53, 90, 5, "partner_id.zip", fontSize=9, color=INK_SOFT),
        _field("f_bcity2", 32, 53, 72, 5, "partner_id.city", fontSize=9, color=INK_SOFT),
        _field("f_bcountry", 14, 58, 90, 5, "partner_id.country_id.name", fontSize=9, color=INK_SOFT),
        _label("l_date", w - 84, 38, "DETAILS"),
        _text("l_d1", w - 84, 43, 40, 5, "Order date", fontSize=9, color=INK_SOFT),
        _field("f_d1", w - 46, 43, 40, 5, "date_order", fontSize=9, align="right", color=INK),
        _text("l_d2", w - 84, 48, 40, 5, "Valid until", fontSize=9, color=INK_SOFT),
        _field("f_d2", w - 46, 48, 40, 5, "validity_date", fontSize=9, align="right", color=INK),
        _text("l_d3", w - 84, 53, 40, 5, "Contact", fontSize=9, color=INK_SOFT),
        _field("f_d3", w - 60, 53, 54, 5, "user_id.name", fontSize=9, align="right", color=INK),
        _el(
            "table",
            "tbl",
            14,
            70,
            w - 28,
            60,
            source="order_line",
            rows=9,
            columns=[
                {"field": "name", "label": "Item", "width": 52, "align": "left"},
                {"field": "product_uom_qty", "label": "Qty", "width": 10, "align": "right"},
                {"field": "price_unit", "label": "Price", "width": 16, "align": "right"},
                {"field": "price_subtotal", "label": "Amount", "width": 18, "align": "right"},
            ],
            style={
                "fontSize": 9.5,
                "borderColor": "#d7dde3",
                "zebra": True,
                "zebraColor": "#f4f7f9",
                "tableBorderWidth": 0.5,
            },
        ),
        _text("t_taxlbl", w - 78, 134, 42, 5, "Taxes", fontSize=9, align="right", color=INK_SOFT),
        _field("f_tax", w - 34, 134, 34, 5, "amount_tax", fontSize=9, align="right", color=INK),
        _el("circle", "c_total", w - 76, 152, 62, 62, style={"fill": ACCENT, "borderWidth": 0, "borderColor": ACCENT}),
        _text("t_total_lbl", w - 76, 165, 62, 5, "TOTAL DUE", fontSize=9, bold=True, align="center", color="#cfe8e4"),
        _field("f_total", w - 76, 171, 62, 9, "amount_total", fontSize=15, bold=True, align="center", color="#ffffff"),
        _field("f_note", 14, 152, 100, 20, "note", fontSize=8.5, color=INK_SOFT),
        _el("qrcode", "qr", 14, 228, 22, 22, field="name", value="MODERN"),
        _text("t_thanks", 14, 252, 100, 5, "Thank you — we truly appreciate your business.", fontSize=9, italic=True, color=INK_SOFT),
        _el("signature", "sig", w - 92, 232, 78, 14, content="Authorised Signature"),
        _el(
            "footer",
            "ftr",
            0,
            265,
            w,
            279.4 - 265,
            content="Modern Sales Order",
            style={"showPage": True, "showCompany": True, "fontSize": 8, "color": "#9aa3ad"},
        ),
    ]
    return {"version": 1, "settings": _settings(paper="letter", mt=20.0, mb=14.4), "elements": els}


def customer_sheet():
    els = [
        _el("header", "h1", 0, 0, 210, 26, style={"logo": True, "logoLeft": False, "fontSize": 9}),
        _text("t_title", 12, 32, 120, 8, "CUSTOMER PROFILE", fontSize=15, bold=True, color=ACCENT),
        _el(
            "image",
            "photo",
            12,
            44,
            36,
            36,
            image={"kind": "field", "field": "image_1920", "data": ""},
            style={"objectFit": "contain", "borderColor": "#d7dde3", "borderWidth": 1},
        ),
        _field("f_name", 54, 44, 144, 9, "name", fontSize=17, bold=True, color=INK),
        _field("f_vat", 54, 53, 144, 5, "vat", fontSize=9, color=INK_SOFT),
        _label("l_addr", 54, 60, "ADDRESS"),
        _field("f_street", 54, 65, 84, 5, "street", fontSize=9.5, color=INK_SOFT),
        _field("f_street2", 54, 70, 20, 5, "zip", fontSize=9.5, color=INK_SOFT),
        _field("f_city", 76, 70, 62, 5, "city", fontSize=9.5, color=INK_SOFT),
        _field("f_country", 54, 75, 84, 5, "country_id.name", fontSize=9.5, color=INK_SOFT),
        _line("ln_prof", 12, 84, 186),
        _label("l_orders", 12, 87, "SALES ORDERS"),
        _el(
            "table",
            "tbl_so",
            12,
            93,
            186,
            46,
            source="sale_order_ids",
            rows=7,
            columns=[
                {"field": "name", "label": "Number", "width": 26, "align": "left"},
                {"field": "date_order", "label": "Date", "width": 24, "align": "center"},
                {"field": "amount_total", "label": "Total", "width": 24, "align": "right"},
            ],
            style={"fontSize": 9, "borderColor": "#c4d9d5", "zebraColor": ACCENT_SOFT, "tableBorderWidth": 0.5},
        ),
        _label("l_cat", 12, 143, "TAGS"),
        _field("f_tags", 12, 148, 186, 5, "category_id.name", fontSize=9.5, color=INK_SOFT),
        _label("l_phone", 12, 156, "PHONE"),
        _field("f_phone", 12, 161, 88, 5, "phone", fontSize=9.5, color=INK),
        _label("l_email", 102, 156, "EMAIL"),
        _field("f_email", 102, 161, 96, 5, "email", fontSize=9.5, color=INK),
        _label("l_web", 102, 166, "WEBSITE"),
        _field("f_web", 102, 171, 96, 5, "website", fontSize=9.5, color=ACCENT),
        _label("l_salesman", 12, 166, "SALESPERSON"),
        _field("f_salesman", 12, 171, 88, 5, "user_id.name", fontSize=9.5, color=INK),
        _label("l_contacts", 12, 180, "CONTACTS"),
        _el(
            "table",
            "tbl_c",
            12,
            186,
            186,
            34,
            source="child_ids",
            rows=5,
            columns=[
                {"field": "name", "label": "Name", "width": 30, "align": "left"},
                {"field": "function", "label": "Job Position", "width": 24, "align": "left"},
                {"field": "email", "label": "Email", "width": 30, "align": "left"},
                {"field": "phone", "label": "Phone", "width": 16, "align": "left"},
            ],
            style={"fontSize": 9, "borderColor": "#c4d9d5", "zebraColor": ACCENT_SOFT, "tableBorderWidth": 0.5},
        ),
        _el("qrcode", "qr", 168, 240, 30, 30, field="vat", value="PARTNER"),
    ]
    els.append(_footer("ftr", 281.5, content="Customer Profile", show_page=True, show_company=True,
                       top_line=(ACCENT, 1.0)))
    return {"version": 1, "settings": _settings(mt=26.0, mb=13.5), "elements": els}


def product_price_sheet():
    els = [
        _el("header", "h1", 0, 0, 210, 24, style={"logo": True, "logoLeft": False, "fontSize": 9}),
        _text("t_title", 12, 30, 140, 8, "PRODUCT PRICE SHEET", fontSize=15, bold=True, color=ACCENT),
        _el(
            "image",
            "photo",
            12,
            42,
            58,
            44,
            image={"kind": "field", "field": "image_1920", "data": ""},
            style={"objectFit": "contain", "borderColor": "#d7dde3", "borderWidth": 1},
        ),
        _field("f_name", 76, 42, 76, 9, "name", fontSize=16, bold=True, color=INK),
        _text("l_code", 76, 52, 18, 5, "Code", fontSize=9, bold=True, color=INK_SOFT),
        _field("f_code", 96, 52, 56, 5, "default_code", fontSize=9.5, color=INK),
        _text("l_cat", 76, 57, 18, 5, "Category", fontSize=9, bold=True, color=INK_SOFT),
        _field("f_cat", 96, 57, 56, 5, "categ_id.name", fontSize=9.5, color=INK),
        _el("circle", "c_price", 160, 42, 38, 38, style={"fill": ACCENT, "borderWidth": 0, "borderColor": ACCENT}),
        _text("t_price_lbl", 160, 50, 38, 5, "PRICE", fontSize=8.5, bold=True, align="center", color="#cfe8e4"),
        _field("f_price", 160, 55, 38, 8, "list_price", fontSize=13, bold=True, align="center", color="#ffffff"),
        _line("ln_specs", 12, 92, 186),
        _label("l_desc", 12, 95, "DESCRIPTION"),
        _field("f_desc", 12, 100, 186, 18, "description_sale", fontSize=9.5, color="#43484f"),
        _label("l_vol", 12, 122, "VOLUME (m\u00b3)"),
        _field("f_vol", 12, 127, 42, 5, "volume", fontSize=9.5, color=INK),
        _label("l_wgt", 58, 122, "WEIGHT (kg)"),
        _field("f_wgt", 58, 127, 42, 5, "weight", fontSize=9.5, color=INK),
        _label("l_barcode_t", 104, 122, "BARCODE"),
        _field("f_barcode_txt", 104, 127, 60, 5, "barcode", fontSize=9.5, color=INK),
        _el("barcode", "bc", 150, 140, 48, 14, symbology="code128", field="barcode", value="PD-DEMO-001"),
        _el(
            "rectangle",
            "terms_bg",
            12,
            164,
            124,
            26,
            style={"fill": ACCENT_SOFT, "borderWidth": 0.5, "borderColor": "#bcd6d1"},
        ),
        _text("t_terms", 16, 167, 116, 20,
              "Prices in EUR, VAT reserved, EXW warehouse.\nValidity: 30 days from the date on this sheet.\nBulk pricing on request - talk to your account manager.",
              fontSize=9, color=INK_SOFT, lineHeight=1.5),
        _el("signature", "sig", 140, 172, 58, 15, content="Sales Manager"),
        _footer("ftr", 281.5, content="Product Price Sheet", show_page=True, show_company=True,
                top_line=(ACCENT, 1.0)),
    ]
    return {"version": 1, "settings": _settings(mt=24.0, mb=13.5), "elements": els}


def customer_invoice():
    els = [
        _el("header", "h1", 0, 0, 210, 26, style={"logo": True, "logoLeft": False, "fontSize": 9}),
        _el("rectangle", "accent", 0, 26, 210, 1.6, style={"fill": ACCENT_DARK, "borderWidth": 0, "borderColor": ACCENT_DARK}),
        _text("t_title", 12, 33, 120, 11, "INVOICE", fontSize=22, bold=True, color=ACCENT_DARK),
        _field("f_name", 132, 34, 66, 6, "name", fontSize=13, bold=True, align="right", color=INK),
        _field("f_ref", 132, 40, 66, 5, "ref", fontSize=9, align="right", color=INK_SOFT),
        _line("ln_head", 12, 49, 186),
        _label("l_bill", 12, 52, "INVOICE TO"),
        _field("f_bname", 12, 57, 88, 5, "partner_id.name", fontSize=11, bold=True, color=INK),
        _field("f_bstreet", 12, 62, 88, 5, "partner_id.street", fontSize=9.5, color=INK_SOFT),
        _field("f_bzip", 12, 67, 26, 5, "partner_id.zip", fontSize=9.5, color=INK_SOFT),
        _field("f_bcity", 40, 67, 60, 5, "partner_id.city", fontSize=9.5, color=INK_SOFT),
        _field("f_bcountry", 12, 72, 88, 5, "partner_id.country_id.name", fontSize=9.5, color=INK_SOFT),
        _field("f_bvat", 12, 77, 88, 5, "partner_id.vat", fontSize=9, color=INK_SOFT),
        _label("l_dates", 120, 52, "INVOICE DETAILS"),
        _text("l_issue", 120, 57, 36, 5, "Issued", fontSize=9, color=INK_SOFT),
        _field("f_issue", 158, 57, 40, 5, "invoice_date", fontSize=9, align="right", color=INK),
        _text("l_due", 120, 62, 36, 5, "Due", fontSize=9, color=INK_SOFT),
        _field("f_due", 158, 62, 40, 5, "invoice_date_due", fontSize=9, align="right", color="#b3403a", bold=True),
        _text("l_journal", 120, 67, 36, 5, "Journal", fontSize=9, color=INK_SOFT),
        _field("f_journal", 158, 67, 40, 5, "journal_id.name", fontSize=9, align="right", color=INK),
        _text("l_src", 120, 72, 36, 5, "Origin", fontSize=9, color=INK_SOFT),
        _field("f_src", 140, 72, 58, 5, "ref", fontSize=9, align="right", color=INK),
        _el(
            "table",
            "tbl",
            12,
            92,
            186,
            52,
            source="invoice_line_ids",
            rows=8,
            columns=[
                {"field": "name", "label": "Description", "width": 58, "align": "left"},
                {"field": "quantity", "label": "Qty", "width": 10, "align": "right"},
                {"field": "price_unit", "label": "Unit", "width": 15, "align": "right"},
                {"field": "price_subtotal", "label": "Subtotal", "width": 17, "align": "right"},
            ],
            style={
                "fontSize": 9,
                "borderColor": "#c9cfd6",
                "zebra": True,
                "zebraColor": "#f1f4f7",
                "tableBorderWidth": 0.5,
            },
        ),
        _text("t_sub", 104, 148, 56, 5, "Untaxed", fontSize=9.5, align="right", color=INK_SOFT),
        _field("f_sub", 162, 148, 36, 5, "amount_untaxed", fontSize=9.5, align="right", color=INK),
        _text("t_tax", 104, 153.5, 56, 5, "Taxes", fontSize=9.5, align="right", color=INK_SOFT),
        _field("f_tax", 162, 153.5, 36, 5, "amount_tax", fontSize=9.5, align="right", color=INK),
        _el("rectangle", "tot_bg", 104, 160, 94, 9, style={"fill": ACCENT_DARK, "borderWidth": 0, "borderColor": ACCENT_DARK}),
        _text("t_tot", 108, 162, 42, 6, "TOTAL", fontSize=11, bold=True, color="#ffffff"),
        _field("f_tot", 140, 161.5, 54, 7, "amount_total", fontSize=13, bold=True, align="right", color="#ffffff"),
        _label("l_dueamt", 12, 174, "AMOUNT DUE"),
        _field("f_dueamt", 12, 179, 70, 8, "amount_residual", fontSize=14, bold=True, color=ACCENT_DARK),
        _label("l_narr", 12, 192, "NOTES"),
        _field("f_narr", 12, 197, 86, 22, "narration", fontSize=9, color=INK_SOFT),
        _el("signature", "sig", 110, 205, 88, 15, content="Payment Authorised Signature"),
        _footer("ftr", 281.5, content="Please include the invoice number in your payment.", show_page=True,
                show_company=True, top_line=(ACCENT_DARK, 1.0)),
    ]
    return {"version": 1, "settings": _settings(mt=26.0, mb=14.0), "elements": els}


def get_demo_specs():
    """name, model, description, is_template and design builder per demo."""
    return [
        {
            "name": "Sales Order — Classic",
            "model": "sale.order",
            "requires": "sale",
            "description": "Full-featured quotation/order: header band, customer & company blocks, line table, accent totals bar, notes, signature and barcode.",
            "is_template": False,
            "design": sales_order_classic,
        },
        {
            "name": "Sales Acknowledgement — 2 Pages",
            "model": "sale.order",
            "requires": "sale",
            "description": "Two-sheet confirmation letter plus a warehouse preparation checklist; shows the Page Break element.",
            "is_template": False,
            "design": sales_acknowledgement,
        },
        {
            "name": "Modern Sales Order (Template)",
            "model": "sale.order",
            "requires": "sale",
            "description": "Editorial US-Letter layout with double rules and a circular total badge. Shipped as a reusable template.",
            "is_template": True,
            "design": modern_sales_order,
        },
        {
            "name": "Customer Sheet",
            "model": "res.partner",
            "requires": None,
            "description": "Partner profile: photo, address, sales history, contacts, tags and a VAT QR code.",
            "is_template": False,
            "design": customer_sheet,
        },
        {
            "name": "Product Price Sheet",
            "model": "product.product",
            "requires": "product",
            "description": "Shoppable product sheet: photo, price badge, description, logistics specs, barcode and terms box.",
            "is_template": False,
            "design": product_price_sheet,
        },
        {
            "name": "Customer Invoice — Classic",
            "model": "account.move",
            "requires": "account",
            "description": "Customer invoice: invoice lines, due-date highlight, amount due, narrative terms and signature.",
            "is_template": False,
            "design": customer_invoice,
        },
    ]
