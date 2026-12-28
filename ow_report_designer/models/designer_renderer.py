"""Turn a design JSON document into the HTML consumed by the QWeb PDF report.

All positioning is expressed in millimetres and rendered with CSS absolute
positioning, which wkhtmltopdf renders faithfully (paperformat DPI 96 +
--disable-smart-shrinking keeps 1 mm = 96/25.4 px exactly, the same ratio used
by the on-screen designer).
"""
import base64
import binascii
import io
import logging
import math
import re

from PIL import Image

from odoo import _, api, fields, models
from odoo.tools import format_date, format_datetime, html2plaintext, html_escape

from .report_designer_report import PAPER_FORMATS, SECTION_LINE_TYPES, compute_band_margins, design_paper_key

_logger = logging.getLogger(__name__)

MAX_TABLE_ROWS = 500  # fixed-height table: it clips what does not fit anyway
MAX_FLOW_TABLE_ROWS = 5000
MAX_BARCODE_DATA = 500
PT_TO_MM = 25.4 / 72
CONDITION_OPS = ("set", "notset", "eq", "ne", "gt", "lt")
TAX_TOTALS_LABELS = {"total": "Total", "due": "Amount Due", "on": "on", "rounding": "Rounding"}
LINE_SECTION_STYLES = {
    "line_section": "font-weight:bold;background-color:%(bg)s;",
    "line_subsection": "font-weight:bold;",
    "line_note": "font-style:italic;",
}
assert set(LINE_SECTION_STYLES) == set(SECTION_LINE_TYPES)
# wkhtmltopdf fills these spans with the page numbers. NOTE: build it with str
# formatting - Markup + str would HTML-escape the spans.
PAGE_COUNTER = '%s <span class="page"/> / <span class="topage"/>'


# designer symbology -> reportlab barcode type of ir.actions.report.barcode()
BARCODE_TYPES = {
    "code128": "Code128",
    "code39": "Standard39",
    "ean13": "EAN13",
    "ean8": "EAN8",
    "upca": "UPCA",
    "itf": "I2of5",
    "usps": "USPS_4State",
    "pzn": "Standard39",  # PZN is Code 39 of "-" + the number
}


def barcode_png(env, kind, symbology, value, width_mm=0, height_mm=0):
    """PNG bytes of a barcode / QR code, drawn by Odoo's own generator (the
    one its standard reports use), or b"" for a value the symbology cannot
    encode."""
    value = str(value or "").strip()[:MAX_BARCODE_DATA] or "0"
    Reports = env["ir.actions.report"]
    try:
        if kind == "qrcode":
            return Reports.barcode("QR", value, width=600, height=600, quiet=0)
        if symbology == "pzn" and not value.startswith("-"):
            value = "-" + value
        # keep the element's proportions so the bars fill it
        ratio = (height_mm / width_mm) if width_mm and height_mm else 0.25
        height = int(min(max(600 * ratio, 60), 1200))
        return Reports.barcode(BARCODE_TYPES.get(symbology, "Code128"), value, width=600, height=height, quiet=0)
    except Exception:  # noqa: BLE001 - invalid value for this symbology
        _logger.debug("Report Designer: barcode rendering failed", exc_info=True)
        return b""


def hesc(value):
    """HTML-escape any dynamic value before embedding it in generated HTML."""
    return html_escape(str(value if value is not None else ""))


def nl2br(value):
    # NOTE: html_escape returns a Markup whose methods auto-escape their
    # arguments -> str() first so the <br> we insert stays raw HTML.
    return str(html_escape(str(value if value is not None else ""))).replace("\n", "<br>")


# CSS value sanitizers. The design JSON is user input: every value that ends
# up inside a style="" or src="" attribute goes through one of these, so a
# design can never break out of the attribute (HTML/script injection).
_COLOR_RE = re.compile(
    r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,30}|rgba?\(\s*[\d.]+%?\s*(,\s*[\d.]+%?\s*){2,3}\))$"
)
_FONT_RE = re.compile(r"^[A-Za-z0-9 ,'_-]{1,120}$")
_DATA_IMAGE_RE = re.compile(r"^data:image/(png|jpeg|jpg|gif|webp|svg\+xml);base64,[A-Za-z0-9+/=\s]+$")
ALIGNS = ("left", "center", "right", "justify")
OBJECT_FITS = ("contain", "cover", "fill", "none", "scale-down")


def css_num(value, default, lo=None, hi=None):
    """``value`` as a finite float clamped to [lo, hi], else ``default``."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    if lo is not None:
        num = max(num, lo)
    if hi is not None:
        num = min(num, hi)
    return num


def css_color(value, default="#000000"):
    value = str(value).strip() if value not in (None, False) else ""
    return value if value and _COLOR_RE.match(value) else default


def css_enum(value, allowed, default):
    return value if value in allowed else default


def css_font(value, default="Helvetica, Arial, sans-serif"):
    value = str(value).strip() if value else ""
    return value if value and _FONT_RE.match(value) else default


def safe_data_image(value):
    """A ``data:image/...;base64,...`` URI, or '' when it is anything else."""
    value = value if isinstance(value, str) else ""
    return value if _DATA_IMAGE_RE.match(value) else ""


def binary_field_bytes(value):
    """The content of a binary field value: Odoo hands those out base64
    encoded. Anything that is not base64 is returned as it is."""
    if not value:
        return b""
    raw = value.encode() if isinstance(value, str) else value
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        return b""
    raw = bytes(raw)
    try:
        return base64.b64decode(b"".join(raw.split()), validate=True)
    except (binascii.Error, ValueError):
        return raw


def image_size(uri):
    """(width, height) in pixels of a base64 image data URI, or None when it is
    unknown (an SVG keeps its proportions by itself)."""
    try:
        with Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))) as img:
            width, height = img.size
    except Exception:  # noqa: BLE001 - not a raster image PIL can read
        return None
    return (width, height) if width and height else None


class ReportDesignerRenderer(models.AbstractModel):
    _name = "report.designer.renderer"
    _description = "Report Designer HTML Renderer"

    @api.private
    @api.model
    def render_document(self, design, doc, designer_report):
        paper_key = design_paper_key(design, designer_report.paper_format)
        _label, page_w, page_h, _landscape = PAPER_FORMATS[paper_key]

        elements = [e for e in (design.get("elements") or []) if isinstance(e, dict) and e.get("type")]
        company = self._company_for(doc)

        header_els = [e for e in elements if e.get("type") == "header"]
        footer_els = [e for e in elements if e.get("type") in ("footer", "page_number")]
        body_els = [e for e in elements if e.get("type") not in ("header", "footer", "page_number")]

        mt, mb = compute_band_margins(design, designer_report.paper_format)

        # in-flow footprint of one sheet: the printable content box height minus a
        # safety millimetre so pagination never spills a design page onto a
        # second sheet (mm -> px rounding at 96 dpi).
        flow_h = max(page_h - mt - mb - 1.0, 10.0)

        breaks = sorted(css_num(e.get("y"), 0.0) for e in body_els if e.get("type") == "pagebreak")
        body_els = [e for e in body_els if e.get("type") != "pagebreak"]
        pages = [[] for _ in range(len(breaks) + 1)]

        def page_index_for(el):
            y = css_num(el.get("y"), 0.0)
            idx = 0
            for by in breaks:
                if y >= by - 0.5:
                    idx += 1
                else:
                    break
            return idx

        for el in body_els:
            pages[page_index_for(el)].append(el)

        page_divs = []
        for idx, page in enumerate(pages):
            # The paper has zero left/right margins, so the printable content box
            # spans the full sheet width and canvas x maps 1:1. Vertically the
            # content box starts below the header band, hence the y-shift. The
            # wrapper keeps the flow footprint exactly one sheet tall (negative
            # offsets would make wkhtmltopdf tile extra blank sheets).
            # Sheets after a Page Break re-baseline: the break marker becomes the
            # top of the next sheet (top = y - break + mt), so multi-page designs
            # start at the header edge instead of keeping page-1 offsets.
            shift = mt if idx == 0 else breaks[idx - 1] - mt
            page_break = "page-break-after:always;" if idx < len(pages) - 1 else ""
            flow_table = self._flow_table(page)
            if flow_table:
                page_divs.append(
                    self._flow_page_html(page, flow_table, doc, company, shift, page_break)
                )
                continue
            inner = "".join(self._element_html(el, doc, company, 0.0, shift) for el in page)
            page_divs.append(
                '<div class="rp-page-wrap" style="position:relative;height:%smm;'
                'page-break-inside:avoid;%s">'
                '<div class="rp-page" style="position:absolute;left:0;top:0;width:100%%;'
                'height:100%%;overflow:visible;">%s</div>'
                '</div>'
                % (
                    self._f(flow_h),
                    page_break,
                    inner,
                )
            )
        body_html = self._outline_heading_html(doc) + "".join(page_divs)

        header_html = False
        if header_els:
            settings = design.get("settings") if isinstance(design.get("settings"), dict) else {}
            inner = "".join(
                self._element_html(
                    dict(el, bandPadding=self._header_band_padding(el, settings, page_w)), doc, company, 0.0, 0.0
                )
                for el in header_els
            )
            header_html = (
                '<div style="position:relative;width:%smm;height:%smm;overflow:hidden;">%s</div>'
                % (self._f(page_w), self._f(mt), inner)
            )

        footer_html = False
        if footer_els:
            parts = []
            for el in footer_els:
                # band div covers the full sheet width, so page-relative again
                dx, dy = 0.0, page_h - mb
                if el.get("type") == "page_number":
                    parts.append(self._page_number_html(el, dx, dy))
                else:
                    parts.append(self._footer_band_html(el, company, dx, dy))
            footer_html = (
                '<div style="position:relative;width:%smm;height:%smm;overflow:hidden;">%s</div>'
                % (self._f(page_w), self._f(mb), "".join(parts))
            )

        return {
            "mt": self._f(mt),
            "mb": self._f(mb),
            "body": body_html,
            "header": header_html,
            "footer": footer_html,
        }

    @staticmethod
    def _outline_heading_html(doc):
        """An invisible heading at the top of the first sheet. Odoo splits the
        PDF of a batch (Send & Print of several invoices, attachments) per
        record on the outline wkhtmltopdf makes of the headings: every document
        needs exactly one, on its first page."""
        return (
            '<h1 style="position:absolute;left:0;top:0;width:1mm;height:1mm;margin:0;padding:0;border:0;'
            'overflow:hidden;font-size:1px;line-height:1px;color:#ffffff;">%s</h1>'
            % hesc(doc.display_name or "%s,%s" % (doc._name, doc.id))
        )

    @staticmethod
    def _flow_table(page):
        """The table of this design page that continues over the next sheets:
        the topmost table with ``flow`` enabled (the default), or None."""
        tables = [
            el for el in page
            if el.get("type") == "table" and el.get("source") and el.get("flow", True) is not False
        ]
        return min(tables, key=lambda el: css_num(el.get("y"), 0.0)) if tables else None

    def _flow_page_html(self, page, table, doc, company, shift, page_break):
        """A design page whose ``table`` grows with its rows, in document flow:

        * elements starting above the table's (design) bottom edge keep their
          absolute place on the first sheet;
        * the table follows in flow at its x / y; wkhtmltopdf breaks it over
          as many sheets as needed and repeats its header row on each of them.
          It keeps at least its design height, so short tables look exactly as
          designed;
        * elements below the table (totals, notes, signature...) move down as
          one block that follows the table, at their design distance from the
          table's bottom edge, and are never split over two sheets.
        """
        x = css_num(table.get("x"), 0.0)
        y = css_num(table.get("y"), 0.0)
        w = css_num(table.get("w"), 190.0, 0.0)
        h = css_num(table.get("h"), 50.0, 0.0)
        bottom = y + h
        others = [el for el in page if el is not table]
        above = [el for el in others if css_num(el.get("y"), 0.0) < bottom - 0.5]
        below = [el for el in others if css_num(el.get("y"), 0.0) >= bottom - 0.5]
        below_h = max(
            (css_num(el.get("y"), 0.0) + css_num(el.get("h"), 8.0, 0.0) - bottom for el in below),
            default=0.0,
        )
        above_html = "".join(self._element_html(el, doc, company, 0.0, shift) for el in above)
        below_html = "".join(self._element_html(el, doc, company, 0.0, bottom) for el in below)
        return (
            '<div class="rp-page-wrap rp-flow" style="position:relative;%s">'
            '<div class="rp-flow-above" style="position:relative;height:%smm;">%s</div>'
            '<div class="rp-flow-table" style="position:relative;margin-left:%smm;width:%smm;'
            'min-height:%smm;%s;">%s</div>'
            '<div class="rp-flow-below" style="position:relative;height:%smm;'
            'page-break-inside:avoid;">%s</div>'
            "</div>"
            % (
                page_break,
                self._f(max(y - shift, 0.0)),
                above_html,
                self._f(x),
                self._f(w),
                self._f(h),
                self._style_css(table),
                self._table_html(table, doc, flow=True),
                self._f(max(below_h, 0.0)),
                below_html,
            )
        )

    @api.model
    def _installed_lang_codes(self):
        return {code for code, _name in self.env["res.lang"].get_installed()}

    @api.private
    @api.model
    def _doc_lang(self, design, doc):
        """The language ``doc`` is printed in, from ``settings.lang``:

        * ``"auto"`` (default) - the customer's language, like Odoo's own
          reports: ``doc.lang`` for partners, else ``doc.partner_id.lang``;
        * ``"user"`` - the language of the user printing;
        * an installed language code - always that language.

        Falls back to the printing user's language.
        """
        settings = design.get("settings") if isinstance(design.get("settings"), dict) else {}
        setting = settings.get("lang") or "auto"
        installed = self._installed_lang_codes()
        user_lang = doc.env.context.get("lang") or self.env.user.lang
        if setting in installed:
            return setting
        if setting != "user":  # "auto", or a language that is no longer installed
            partner = False
            if doc._name == "res.partner":
                partner = doc
            elif "partner_id" in doc._fields and doc._fields["partner_id"].comodel_name == "res.partner":
                try:
                    partner = doc.partner_id
                except Exception:  # noqa: BLE001 - no read access on the partner
                    partner = False
            try:
                partner_lang = partner.lang if partner else False
            except Exception:  # noqa: BLE001
                partner_lang = False
            if partner_lang in installed:
                return partner_lang
        return user_lang if user_lang in installed else (next(iter(sorted(installed)), "en_US"))

    def _tr(self, obj, key):
        """``obj[key]`` (a static design text) in the report language: the
        exact translation, else one of the same language (nl_BE -> nl_NL),
        else the default text itself."""
        default = obj.get(key) or ""
        translations = obj.get("translations")
        if not isinstance(translations, dict) or not translations:
            return str(default)
        lang = self.env.context.get("lang") or ""
        value = translations.get(lang)
        if not value and lang:
            prefix = lang.split("_")[0] + "_"
            value = next(
                (v for code, v in sorted(translations.items()) if code.startswith(prefix) and v), None
            )
        return str(value) if value else str(default)

    def _company_for(self, doc):
        company = doc.env.company
        if "company_id" in doc._fields:
            try:
                company = doc.company_id or company
            except Exception:  # noqa: BLE001
                pass
        return company

    @staticmethod
    def _style_of(el):
        style = el.get("style")
        return style if isinstance(style, dict) else {}

    def _position_css(self, el, dx, dy):
        x = css_num(el.get("x"), 0.0) - dx
        y = css_num(el.get("y"), 0.0) - dy
        w = css_num(el.get("w"), 40.0, 0.0)
        h = css_num(el.get("h"), 8.0, 0.0)
        return "left:%smm;top:%smm;width:%smm;height:%smm;" % (self._f(x), self._f(y), self._f(w), self._f(h))

    def _style_css(self, el):
        style = self._style_of(el)
        bits = [
            "font-size:%spt" % self._f(css_num(style.get("fontSize"), 11, 1, 300)),
            "color:%s" % css_color(style.get("color")),
            "text-align:%s" % css_enum(style.get("align"), ALIGNS, "left"),
            "font-family:%s" % css_font(style.get("fontFamily")),
            "line-height:%s" % self._f(css_num(style.get("lineHeight"), 1.3, 0.5, 5)),
        ]
        if style.get("bold"):
            bits.append("font-weight:bold")
        if style.get("italic"):
            bits.append("font-style:italic")
        if style.get("underline"):
            bits.append("text-decoration:underline")
        if style.get("uppercase"):
            bits.append("text-transform:uppercase")
        if style.get("fill"):
            bits.append("background-color:%s" % css_color(style["fill"], "transparent"))
        return ";".join(bits)

    def _element_html(self, el, doc, company, dx, dy):
        if not self._is_visible(el, doc):
            return ""
        etype = el.get("type")
        pos = self._position_css(el, dx, dy)
        css = self._style_css(el)
        style = self._style_of(el)

        if etype in ("rectangle", "circle"):
            shape = "border-radius:50%;" if etype == "circle" else ""
            border = "border:%spx solid %s;" % (
                self._f(css_num(style.get("borderWidth"), 1, 0, 50)),
                css_color(style.get("borderColor")),
            )
            fill = "background-color:%s;" % css_color(style["fill"], "transparent") if style.get("fill") else ""
            return '<div style="position:absolute;%s%s%s%s"></div>' % (pos, shape, border, fill)

        if etype == "line":
            thickness_mm = css_num(style.get("thicknessMm") or el.get("h"), 0.5)
            return (
                '<div style="position:absolute;left:%smm;top:%smm;width:%smm;height:%smm;'
                'background-color:%s;"></div>'
                % (
                    self._f(css_num(el.get("x"), 0.0) - dx),
                    self._f(css_num(el.get("y"), 0.0) - dy),
                    self._f(css_num(el.get("w"), 40.0, 0.0)),
                    self._f(max(thickness_mm, 0.2)),
                    css_color(style.get("color")),
                )
            )

        content = ""
        if etype == "text":
            content = nl2br(self._tr(el, "content"))
        elif etype == "field":
            content = "<span>%s</span>" % nl2br(self._field_text(el, doc))
        elif etype == "companyinfo":
            content = self._company_info_html(company)
        elif etype == "companylogo":
            content = self._company_logo_html(el, company)
        elif etype == "header":
            content = self._header_band_html(el, company)
        elif etype == "image":
            content = self._image_html(el, doc)
        elif etype == "table":
            content = self._table_html(el, doc)
        elif etype in ("barcode", "qrcode"):
            content = self._barcode_html(el, doc)
        elif etype == "signature":
            content = self._signature_html(el, doc)
        elif etype == "taxtotals":
            # grows with the number of tax groups: never clip it
            return '<div style="position:absolute;%s%s;">%s</div>' % (
                pos, css, self._tax_totals_html(el, doc, company)
            )
        elif etype == "paymentqr":
            content = self._payment_qr_html(el, doc)
        else:
            return ""
        return (
            '<div style="position:absolute;%s%s;overflow:hidden;">%s</div>' % (pos, css, content)
        )

    def _field_text(self, el, doc):
        """The value of a Field element: formatted, with its prefix / suffix."""
        value = self.format_value(
            doc, el.get("field", ""), date_only=bool(el.get("dateOnly")), decimals=el.get("decimals")
        )
        if value == "":
            return ""
        return "%s%s%s" % (el.get("prefix") or "", value, el.get("suffix") or "")

    def _is_visible(self, el, doc):
        """``hideEmpty`` (Field elements) and the ``visibleIf`` condition:
        ``{"field": path, "op": set|notset|eq|ne|gt|lt, "value": "..."}``."""
        if el.get("type") == "field" and el.get("hideEmpty") and not self._field_text(el, doc).strip():
            return False
        cond = el.get("visibleIf")
        if not isinstance(cond, dict) or not cond.get("field"):
            return True
        op = cond.get("op") if cond.get("op") in CONDITION_OPS else "set"
        try:
            raw = self._resolve_raw(doc, str(cond["field"]))
        except Exception:  # noqa: BLE001
            raw = None
        if isinstance(raw, models.BaseModel):
            is_set = bool(raw)
            texts = {str(i) for i in raw.ids} | {(n or "").lower() for n in raw.mapped("display_name")}
            number = len(raw)
        elif isinstance(raw, bool):
            is_set = raw
            texts = {"true", "1", "yes"} if raw else {"false", "0", "no", ""}
            number = int(raw)
        else:
            if isinstance(raw, str) and "<" in raw:
                raw = html2plaintext(raw).strip()
            is_set = raw not in (None, "") and raw != 0
            texts = {str(raw).lower()} if raw is not None else {""}
            number = raw
        if op == "set":
            return is_set
        if op == "notset":
            return not is_set
        target = str(cond.get("value") if cond.get("value") is not None else "").strip().lower()
        if op in ("eq", "ne"):
            equal = target in texts
            if not equal and isinstance(number, (int, float)) and not isinstance(raw, bool):
                try:  # 21.0 = "21"
                    equal = float(number) == float(target)
                except ValueError:
                    pass
            return equal if op == "eq" else not equal
        try:  # gt / lt: numbers, else text (ISO dates compare fine as text)
            left, right = float(number), float(target)
        except (TypeError, ValueError):
            left, right = str(number if number is not None else ""), target
        return left > right if op == "gt" else left < right

    def _money(self, amount, currency, lang):
        try:
            return currency.with_context(lang=lang).format(amount)
        except Exception:  # noqa: BLE001
            return self._format_number(amount, currency.decimal_places if currency else 2, lang)

    def _tax_totals_rows(self, el, doc, company):
        """Odoo's own totals block (``tax_totals``) as ``(kind, label, amount)``
        rows: untaxed amount, every tax group (``21% on 100.00`` when the bases
        differ), rounding, total and, for invoices, the amount still due."""
        totals = doc.tax_totals if "tax_totals" in doc._fields else None
        if not isinstance(totals, dict) or "total_amount_currency" not in totals:
            return []
        env = doc.env
        lang = env.lang or env.user.lang or "en_US"
        currency = env["res.currency"].browse(totals.get("currency_id")).exists() or company.currency_id
        style = self._style_of(el)
        labels = el.get("labels") if isinstance(el.get("labels"), dict) else {}

        def label(key):
            obj = labels.get(key)
            text = self._tr(obj, "content") if isinstance(obj, dict) else ""
            return text or TAX_TOTALS_LABELS[key]

        def money(amount):
            return self._money(amount or 0.0, currency, lang)

        rows = []
        same_base = totals.get("same_tax_base")
        for subtotal in totals.get("subtotals") or []:
            if not subtotal.get("tax_groups"):
                continue
            rows.append(("subtotal", subtotal.get("name") or "", money(subtotal.get("base_amount_currency"))))
            for group in subtotal["tax_groups"]:
                name = group.get("group_name") or ""
                base = group.get("display_base_amount_currency")
                if not same_base and base is not False and base is not None:
                    name = "%s %s %s" % (name, label("on"), money(base))
                rows.append(("tax", name, money(group.get("tax_amount_currency"))))
        if "cash_rounding_base_amount_currency" in totals:
            rows.append(("rounding", label("rounding"), money(totals["cash_rounding_base_amount_currency"])))
        total = totals.get("total_amount_currency") or 0.0
        if style.get("showTotal", True) is not False:
            rows.append(("total", label("total"), money(total)))
        if (
            style.get("showDue", True) is not False
            and "amount_residual" in doc._fields
            and getattr(doc, "state", "posted") == "posted"
            and currency.compare_amounts(doc.amount_residual, total) != 0
        ):
            rows.append(("due", label("due"), money(doc.amount_residual)))
        return rows

    def _tax_totals_html(self, el, doc, company):
        style = self._style_of(el)
        color = css_color(style.get("color"))
        out = []
        for kind, left, right in self._tax_totals_rows(el, doc, company):
            if kind == "total":
                cell = "padding:1.5mm 2mm;font-weight:bold;background-color:%s;color:%s;font-size:%spt;" % (
                    css_color(style.get("totalFill"), "transparent") if style.get("totalFill") else "transparent",
                    css_color(style.get("totalColor"), color),
                    self._f(css_num(style.get("totalFontSize"), css_num(style.get("fontSize"), 10) * 1.2, 1, 300)),
                )
            elif kind == "due":
                cell = "padding:0.8mm 0;font-weight:bold;border:0;border-top:0.3mm solid %s;" % color
            else:
                cell = "padding:0.6mm 0;"
            # the report layout's table CSS must not add cell borders
            if kind != "due":
                cell = "border:0;" + cell
            out.append(
                '<tr style="border:0;"><td style="%s">%s</td>'
                '<td style="%stext-align:right;white-space:nowrap;">%s</td></tr>'
                % (cell, hesc(left), cell, hesc(right))
            )
        return (
            '<table style="width:100%%;border-collapse:collapse;border:0;">'
            '<tbody style="border:0;">%s</tbody></table>' % "".join(out)
        )

    def _payment_qr_uri(self, doc):
        """The payment QR code Odoo prints on invoices (SEPA / EPC, Swiss QR,
        ...), when the company enabled QR codes and the bank account supports
        it, as a data URI - or ''."""
        if not hasattr(doc, "_generate_qr_code"):
            return ""
        try:
            return safe_data_image(doc._generate_qr_code(silent_errors=True) or "")
        except Exception:  # noqa: BLE001 - misconfigured bank / method: no QR
            _logger.debug("Report Designer: payment QR not available for %s", doc, exc_info=True)
            return ""

    def _payment_qr_html(self, el, doc):
        uri = self._payment_qr_uri(doc)
        if not uri:
            return ""
        return self._fitted_image_html(uri, el)

    @staticmethod
    def _header_band_padding(el, settings, page_w):
        """(left, right) padding in mm that keeps the content of a header band
        within the page margins: the band itself spans the whole sheet, whose
        edge printers cannot reach. canvas.js does the same."""
        x, w = css_num(el.get("x"), 0.0), css_num(el.get("w"), 40.0, 0.0)
        left = css_num(settings.get("margin_left"), 10.0, 0.0) - x
        right = x + w - (page_w - css_num(settings.get("margin_right"), 10.0, 0.0))
        return max(min(left, w / 3), 0.0), max(min(right, w / 3), 0.0)

    def _header_band_html(self, el, company):
        """Company lines and logo next to each other. A table: the WebKit of
        wkhtmltopdf knows neither flexbox nor object-fit."""
        style = self._style_of(el)
        font = self._f(css_num(style.get("fontSize"), 9, 1, 300))
        color = css_color(style.get("color"), "#4d4d4d")
        logo_on_left = bool(style.get("logoLeft"))
        pad_left, pad_right = el.get("bandPadding") or (0.0, 0.0)
        band_h = css_num(el.get("h"), 25.0, 0.0)
        inner_w = max(css_num(el.get("w"), 40.0, 0.0) - pad_left - pad_right, 1.0)
        logo_w = min(55.0, inner_w / 2)
        lines = [company.name or ""]
        if company.phone:
            lines.append(company.phone)
        if company.email:
            lines.append(company.email)
        addr = " ".join(p for p in [company.street, company.zip, company.city] if p)
        if company.country_id and company.country_id.name:
            addr = (addr + " " + company.country_id.name).strip()
        if addr:
            lines.append(addr)
        if style.get("showVat") and company.vat:
            label = company._fields["vat"].get_description(self.env).get("string") or "VAT"
            lines.append("%s: %s" % (label, company.vat))
        text_html = "".join(
            '<div style="font-size:%spt;color:%s;line-height:1.35;">%s</div>' % (font, color, hesc(line))
            for line in lines
        )
        logo_html = ""
        if style.get("logo", True) is not False:
            logo_uri = self._company_logo_uri(company)
            if logo_uri:
                # only maximums: width and height stay auto, so the proportions are kept
                logo_html = (
                    '<img src="%s" style="max-height:%smm;max-width:%smm;width:auto;height:auto;'
                    'display:block;margin:0;">'
                    % (logo_uri, self._f(max(band_h - 4, 4)), self._f(logo_w))
                )
        cell = '<td style="border:0;padding:0;vertical-align:middle;%s">%s</td>'
        cells = [cell % ("text-align:left;", text_html)]
        if logo_html:
            gap = "padding-right:4mm;" if logo_on_left else "padding-left:4mm;"
            # 1px: as narrow as the logo, the company lines get the rest
            cells.insert(0 if logo_on_left else 1, cell % ("width:1px;" + gap, logo_html))
        return (
            '<table style="width:%smm;height:%smm;margin:0 0 0 %smm;border:0;border-collapse:collapse;">'
            '<tbody style="border:0;"><tr style="border:0;">%s</tr></tbody></table>'
            % (self._f(inner_w), self._f(band_h), self._f(pad_left), "".join(cells))
        )

    def _footer_band_html(self, el, company, dx, dy):
        style = self._style_of(el)
        font = self._f(css_num(style.get("fontSize"), 8, 1, 300))
        color = css_color(style.get("color"), "#666666")
        align = css_enum(style.get("align"), ALIGNS, "center")
        bits = []
        footer_text = self._tr(el, "content")
        if footer_text:
            bits.append(hesc(footer_text))
        if style.get("showCompany") is not False and company.name:
            bits.append(hesc(company.name))
        if style.get("showPage") is not False:
            bits.append(PAGE_COUNTER % str(hesc(_("Page"))))
        text = " - ".join(b for b in bits if b)
        # optional rule along the top edge: repeated with the footer on every
        # sheet (a loose line element in the body would stay on one sheet)
        top_line = ""
        if style.get("topLine"):
            top_line = "border-top:%smm solid %s;padding-top:1.2mm;box-sizing:border-box;" % (
                self._f(css_num(style.get("topLineWidth"), 0.35, 0.1, 5)),
                css_color(style.get("topLineColor"), color),
            )
        return (
            '<div style="position:absolute;%swidth:%smm;font-size:%spt;color:%s;text-align:%s;'
            'line-height:1.3;%s">%s</div>'
            % (
                self._position_css(el, dx, dy),
                self._f(css_num(el.get("w"), 190.0, 0.0)),
                font,
                color,
                align,
                top_line,
                text,
            )
        )

    def _page_number_html(self, el, dx, dy):
        style = self._style_of(el)
        fmt = str(style.get("format") or el.get("format") or "page_of").lower()
        inner = {
            "page": '<span class="page"/>',
            "num": '<span class="page"/>',
            "page_of": PAGE_COUNTER % str(hesc(_("Page"))),
            "page_of_total": '<span class="page"/> / <span class="topage"/>',
            "of": '<span class="page"/> / <span class="topage"/>',
        }.get(fmt, '<span class="page"/> / <span class="topage"/>')
        extra = ""
        if style.get("bold"):
            extra += "font-weight:bold;"
        if style.get("italic"):
            extra += "font-style:italic;"
        if style.get("underline"):
            extra += "text-decoration:underline;"
        return (
            '<div style="position:absolute;%swidth:%smm;height:%smm;font-size:%spt;color:%s;'
            'text-align:%s;%s">%s</div>'
            % (
                self._position_css(el, dx, dy),
                self._f(css_num(el.get("w"), 40.0, 0.0)),
                self._f(css_num(el.get("h"), 6.0, 0.0)),
                self._f(css_num(style.get("fontSize"), 10, 1, 300)),
                css_color(style.get("color")),
                css_enum(style.get("align"), ALIGNS, "center"),
                extra,
                inner,
            )
        )

    def _company_info_html(self, company):
        addr = " ".join(
            p for p in [company.street, company.zip, company.city, company.country_id.name or ""] if p
        )
        lines = [company.name or "", addr, company.phone or "", company.email or "", company.vat or ""]
        return "".join("<div>%s</div>" % hesc(line) for line in lines if line)

    def _company_logo_html(self, el, company):
        uri = self._company_logo_uri(company)
        if not uri:
            return ""
        return self._fitted_image_html(uri, el)

    def _fitted_image_html(self, uri, el, fit="contain", height_ratio=1.0):
        """The image, centered in the box of ``el`` like the CSS object-fit of
        the canvas does. The WebKit of wkhtmltopdf ignores object-fit and would
        stretch the image, so its size is worked out here."""
        box_w = css_num(el.get("w"), 40.0, 0.0)
        box_h = css_num(el.get("h"), 8.0, 0.0) * height_ratio
        size = image_size(uri) if fit != "fill" else None
        if not size or not box_w or not box_h:
            return '<img src="%s" style="width:100%%;height:%s%%;object-fit:%s;display:block;">' % (
                uri, self._f(100 * height_ratio), fit,
            )
        natural = 25.4 / 96  # mm per CSS pixel
        contain, cover = sorted((box_w / size[0], box_h / size[1]))
        scale = {"cover": cover, "none": natural, "scale-down": min(contain, natural)}.get(fit, contain)
        width, height = size[0] * scale, size[1] * scale
        return (
            '<div style="position:relative;width:%smm;height:%smm;overflow:hidden;">'
            '<img src="%s" style="position:absolute;left:%smm;top:%smm;width:%smm;height:%smm;'
            'max-width:none;max-height:none;"></div>'
            % (
                self._f(box_w), self._f(box_h), uri,
                self._f((box_w - width) / 2), self._f((box_h - height) / 2), self._f(width), self._f(height),
            )
        )

    def _company_logo_uri(self, company):
        try:
            raw = company.sudo().logo
        except Exception:  # noqa: BLE001
            return ""
        return self._binary_to_data_uri(binary_field_bytes(raw))

    def _image_html(self, el, doc):
        image = el.get("image") if isinstance(el.get("image"), dict) else {}
        kind = image.get("kind", "static")
        fit = css_enum(self._style_of(el).get("objectFit"), OBJECT_FITS, "contain")
        raw = b""
        if kind == "static":
            data = image.get("data") or ""
            if not isinstance(data, str):
                return ""
            if data.startswith("data:"):
                uri = safe_data_image(data)
                if not uri:
                    return ""
                return self._fitted_image_html(uri, el, fit)
            try:
                raw = base64.b64decode(data)
            except Exception:  # noqa: BLE001
                return ""
        elif kind == "field":
            raw = binary_field_bytes(self._resolve_raw(doc, image.get("field", "")))
        uri = self._binary_to_data_uri(raw)
        if not uri:
            return ""
        return self._fitted_image_html(uri, el, fit)

    def _binary_to_data_uri(self, raw):
        if not raw:
            return ""
        mime = ""
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            mime = "image/png"
        elif raw[:3] == b"\xff\xd8\xff":
            mime = "image/jpeg"
        elif raw[:6] in (b"GIF87a", b"GIF89a"):
            mime = "image/gif"
        elif raw[:5] == b"<?xml" or raw[:4] == b"<svg":
            mime = "image/svg+xml"
        if not mime:
            # Unknown (webp, tiff, bmp...) → normalise to PNG with PIL.
            try:
                img = Image.open(io.BytesIO(raw))
                if img.mode not in ("RGB", "RGBA", "L", "P"):
                    img = img.convert("RGB")
                out = io.BytesIO()
                img.convert("RGBA" if img.mode == "RGBA" else "RGB").save(out, format="PNG")
                raw = out.getvalue()
                mime = "image/png"
            except Exception:  # noqa: BLE001
                return ""
        return "data:%s;base64,%s" % (mime, base64.b64encode(raw).decode())

    def _barcode_html(self, el, doc):
        # a field overrides the static value (the example the canvas shows); an
        # empty field prints no code at all: a wrong code is worse than none
        value = self._resolve_raw(doc, el["field"]) if el.get("field") else el.get("value")
        if value is None or value is False or not str(value).strip():
            return ""
        if isinstance(value, models.BaseModel) and not value:
            return ""
        png = barcode_png(
            self.env, el.get("type"), el.get("symbology") or "code128", value,
            css_num(el.get("w"), 0, 0, 2000), css_num(el.get("h"), 0, 0, 2000),
        )
        if not png:
            return (
                '<div style="width:100%%;height:100%%;border:1px solid #dc3545;color:#dc3545;'
                'font-size:6pt;text-align:center;">%s</div>' % hesc(_("invalid code"))
            )
        uri = "data:image/png;base64,%s" % base64.b64encode(png).decode()
        if el.get("type") == "qrcode":
            return self._fitted_image_html(uri, el)  # always square
        # drawn in the proportions of the element
        return '<img src="%s" style="width:100%%;height:100%%;object-fit:contain;">' % uri

    def _signature_html(self, el, doc):
        image_field = el.get("imageField")
        if image_field:
            uri = self._binary_to_data_uri(binary_field_bytes(self._resolve_raw(doc, image_field)))
            if uri:
                return self._fitted_image_html(uri, el, height_ratio=0.75)
        label = self._tr(el, "content")
        color = css_color(self._style_of(el).get("color"))
        bottom_label = "10pt" if label else "0pt"
        parts = [
            '<div style="position:relative;width:100%;height:100%;">',
            '<div style="position:absolute;bottom:%s;width:100%%;border-bottom:1px solid %s;"></div>'
            % (bottom_label, color),
            '<div style="position:absolute;bottom:0;width:100%%;font-size:7pt;color:%s;text-align:center;">%s</div>'
            % (color, hesc(label)),
            "</div>",
        ]
        return "".join(parts)

    def _table_html(self, el, doc, flow=False):
        source = el.get("source") or ""
        columns = [c for c in (el.get("columns") or []) if isinstance(c, dict)]
        style = self._style_of(el)
        font = css_num(style.get("fontSize"), 10, 1, 300)
        border_color = css_color(style.get("borderColor"))
        border_width = css_num(style.get("tableBorderWidth"), 0.5, 0, 20)
        zebra = style.get("zebra", True) is not False
        zebra_color = css_color(style.get("zebraColor"), "#f2f2f2")
        head = style.get("tableHead", True) is not False
        rows = self._resolve_recordset(doc, source) if source else doc.env[doc._name].browse()
        total = len(rows)
        rows = rows[: MAX_FLOW_TABLE_ROWS if flow else MAX_TABLE_ROWS]
        cell_style = "border:%spt solid %s;padding:1pt 3pt;vertical-align:top;" % (
            self._f(border_width),
            border_color,
        )
        col_css = []
        for col in columns:
            width = css_num(col.get("width"), 0, 0, 100)
            col_css.append(
                (
                    "width:%s%%;" % self._f(width) if width else "",
                    css_enum(col.get("align"), ALIGNS, "left"),
                )
            )
        head_html = ""
        if head:
            cells = []
            for col, (width, align) in zip(columns, col_css):
                cells.append(
                    '<th style="%s%sfont-weight:bold;text-align:%s;">%s</th>'
                    % (cell_style, width, align, hesc(self._tr(col, "label") or col.get("field") or ""))
                )
            head_html = "<tr>%s</tr>" % "".join(cells)
        # flowing tables: repeat the header row on every sheet, never split a row
        head_attr = ' style="display:table-header-group;"' if flow else ""
        row_attr = ' style="page-break-inside:avoid;"' if flow else ""
        body_rows = []
        has_display_type = "display_type" in rows._fields
        i = -1
        for row in rows:
            # section / subsection / note lines of orders and invoices: one
            # full-width cell with the text, like Odoo's own reports
            line_kind = row.display_type if has_display_type else False
            if line_kind in LINE_SECTION_STYLES:
                body_rows.append(
                    '<tr%s><td colspan="%s" style="%s%s">%s</td></tr>'
                    % (
                        row_attr,
                        max(len(columns), 1),
                        cell_style,
                        LINE_SECTION_STYLES[line_kind] % {"bg": zebra_color},
                        nl2br(row.name or ""),
                    )
                )
                continue
            i += 1
            cells = []
            bg = "background-color:%s;" % zebra_color if zebra and i % 2 else ""
            for col, (width, align) in zip(columns, col_css):
                try:
                    value = self.format_value(
                        row, col.get("field", ""), date_only=bool(col.get("dateOnly")), decimals=col.get("decimals")
                    )
                except Exception:  # noqa: BLE001
                    value = ""
                cells.append(
                    '<td style="%s%s%stext-align:%s;">%s</td>' % (cell_style, bg, width, align, nl2br(value))
                )
            body_rows.append("<tr%s>%s</tr>" % (row_attr, "".join(cells)))
        table = (
            '<table style="width:100%%;border-collapse:collapse;font-size:%spt;table-layout:fixed;">'
            "<thead%s>%s</thead><tbody>%s</tbody></table>"
        ) % (self._f(font), head_attr, head_html, "".join(body_rows))
        if flow:
            # grows over the next sheets: nothing is hidden
            if total > len(rows):
                _logger.warning(
                    "Report Designer: table '%s' capped at %s of %s rows on %s,%s",
                    source, len(rows), total, doc._name, doc.id,
                )
            return table
        # The element has a fixed height and clips what does not fit. Rows do not
        # flow onto a next page, so at least flag (estimated) hidden rows instead
        # of silently dropping order lines.
        # one text line + 2 x 1pt padding + one collapsed border; 2% tolerance so
        # rounding never flags a table whose rows do fit.
        line_height = css_num(style.get("lineHeight"), 1.3, 0.5, 5)
        row_h = (font * line_height + 2 + border_width) * PT_TO_MM
        avail = css_num(el.get("h"), 50.0, 0.0) * 1.02 - (row_h if head else 0)
        fits = int(avail // row_h) if row_h else total
        hidden = total - max(fits, 0)
        if hidden > 0:
            _logger.info(
                "Report Designer: table '%s' shows ~%s of %s rows on %s,%s (element too small)",
                source, max(fits, 0), total, doc._name, doc.id,
            )
            table += (
                '<div style="position:absolute;right:0;bottom:0;padding:0 2pt;background:#ffffff;'
                'color:#dc3545;font-size:7pt;border:0.5pt solid #dc3545;">%s</div>'
                % hesc(_("+%s more lines not shown", hidden))
            )
        return table

    def _resolve_parts(self, record, path):
        """Walk a dotted path; returns (container_record, field_obj) or (None, None)."""
        if not path or not record:
            return None, None
        if not isinstance(path, str):
            return None, None
        parts = path.split(".")
        obj = record
        for part in parts[:-1]:
            if part not in obj._fields:
                return None, None
            obj = obj[part]
            # empty or x2many intermediate hop: no single value to show
            if not obj or len(obj) > 1:
                return None, None
        last = parts[-1]
        if not obj or last not in obj._fields:
            return None, None
        return obj, obj._fields[last]

    def _resolve_raw(self, record, path):
        obj, field = self._resolve_parts(record, path)
        if field is None:
            return ""
        try:
            return obj[field.name]
        except Exception:  # noqa: BLE001
            return ""

    def _resolve_recordset(self, record, path):
        """The x2many recordset at ``path``, read with the rights of the user
        printing the report (no sudo: record rules / multi-company apply)."""
        try:
            value = record
            for part in path.split("."):
                value = value[part]
            if isinstance(value, models.BaseModel):
                return value
        except Exception:  # noqa: BLE001
            _logger.debug("Report Designer: table source '%s' failed", path, exc_info=True)
        return record.env[record._name].browse()

    @api.private
    def format_value(self, record, path, date_only=False, decimals=None):
        obj, field = self._resolve_parts(record, path)
        if field is None:
            return ""
        try:
            value = obj[field.name]
        except Exception:  # noqa: BLE001
            return ""
        # the record's env carries the report language (see _doc_lang): selection
        # labels, translatable values and number/date notation follow it
        env = record.env
        lang = env.lang or env.user.lang or "en_US"
        if field.name == "contact_address" and obj._name == "res.partner" and obj:
            # the address block under a name line: without the company name
            # Odoo puts in front of company addresses (it would print twice)
            try:
                address = obj._display_address(without_company=True)
                # no blank lines for empty parts (street2, state, ...)
                return "\n".join(line.strip() for line in address.splitlines() if line.strip())
            except Exception:  # noqa: BLE001
                pass
        # explicit number of decimals (0-6) set on the element / column
        forced_digits = None
        if decimals is not None and decimals is not False and decimals != "":
            try:
                forced_digits = min(max(int(decimals), 0), 6)
            except (TypeError, ValueError):
                forced_digits = None
        try:
            if field.type == "boolean":
                return _("Yes") if value else _("No")
            # NOTE: not `value in (False, None)` - 0 == False would blank every
            # zero amount / quantity
            if value is None or value is False:
                return ""
            if field.type == "many2one":
                return value.display_name or ""
            if field.type in ("one2many", "many2many"):
                return ", ".join(value.mapped("display_name")[:20])
            if field.type == "monetary":
                currency = None
                try:
                    currency_field = field.get_description(env).get("currency_field")
                    if currency_field and currency_field in obj._fields:
                        currency = obj[currency_field]
                except Exception:  # noqa: BLE001
                    currency = None
                currency = currency or env.company.currency_id
                if forced_digits is not None:
                    number = self._format_number(value, forced_digits, lang)
                    symbol = currency.symbol or ""
                    if currency.position == "before":
                        return "%s\N{NO-BREAK SPACE}%s" % (symbol, number)
                    return "%s\N{NO-BREAK SPACE}%s" % (number, symbol)
                try:
                    return currency.with_context(lang=lang).format(value)
                except Exception:  # noqa: BLE001
                    symbol = currency.symbol or ""
                    # decimal_places is 0 for e.g. JPY: do not `or 2` it away
                    return "%s%s" % (symbol, self._format_number(value, currency.decimal_places, lang))
            if field.type == "float":
                # Odoo 19: digits live on field._digits, resolved via get_digits()
                precision = 2
                try:
                    digits = field.get_digits(env)
                    if isinstance(digits, (tuple, list)) and len(digits) == 2:
                        precision = digits[1]
                except Exception:  # noqa: BLE001
                    precision = 2
                if value and precision < 4 and abs(value) < 10 ** (-precision):
                    precision = 4
                return self._format_number(value, precision if forced_digits is None else forced_digits, lang)
            if field.type == "integer":
                return self._format_number(value, 0 if forced_digits is None else forced_digits, lang)
            if field.type == "date":
                return format_date(env, value, lang_code=lang)
            if field.type == "datetime":
                if date_only:  # the date in the user's timezone, without the time
                    return format_date(env, fields.Datetime.context_timestamp(obj, value), lang_code=lang)
                return format_datetime(env, value, lang_code=lang)
            if field.type == "selection":
                labels = dict(field._description_selection(env))
                return labels.get(value, value or "")
            if field.type == "html":
                # rendered as text: every value is HTML-escaped by the caller
                return html2plaintext(str(value))
            if field.type == "binary":
                return _("(binary data)")
            return str(value)
        except Exception:  # noqa: BLE001
            _logger.debug("Report Designer: value formatting failed for %s", path, exc_info=True)
            return ""

    def _format_number(self, value, precision, lang):
        try:
            value = float(value)
            precision = max(int(precision), 0)
        except (TypeError, ValueError):
            return str(value)
        lang_obj = self.env["res.lang"]._lang_get(lang)
        dec = lang_obj.decimal_point if lang_obj else "."
        sep = lang_obj.thousands_sep if lang_obj else ","
        fixed = "%.*f" % (precision, abs(value))
        if "." in fixed:
            int_part, dec_part = fixed.split(".")
        else:
            int_part, dec_part = fixed, ""
        int_part = "{:,}".format(int(int_part or 0))
        if sep != ",":
            int_part = int_part.replace(",", sep or "")
        out = int_part + (dec + dec_part if dec_part else "")
        return ("-" if value < 0 else "") + out

    @api.model
    def _f(self, value):
        try:
            value = float(value)
        except (TypeError, ValueError):
            return "0"
        return ("%.3f" % value).rstrip("0").rstrip(".") or "0"
