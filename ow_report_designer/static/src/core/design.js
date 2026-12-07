/**
 * Report Designer — helpers without OWL: units, element factories,
 * (de)serialization, snapping.
 */

export const PX_PER_MM = 96 / 25.4;

export const PAPER_SIZES = {
    a4: { label: "Dynamic Report A4", w: 210, h: 297 },
    a4_landscape: { label: "Dynamic Report A4 Landscape", w: 297, h: 210 },
    letter: { label: "Dynamic Report US Letter", w: 215.9, h: 279.4 },
    letter_landscape: { label: "Dynamic Report US Letter Landscape", w: 279.4, h: 215.9 },
    a5: { label: "Dynamic Report A5", w: 148, h: 210 },
    a5_landscape: { label: "Dynamic Report A5 Landscape", w: 210, h: 148 },
};

export const DEFAULT_SETTINGS = {
    model: "res.partner",
    report_type: "pdf",
    paper_format: "a4",
    // "auto" = the customer's language, "user" = the printing user's, or a code
    lang: "auto",
    margin_left: 10,
    margin_right: 10,
    margin_top: 15,
    margin_bottom: 12,
};

let _seq = 0;
export function newId(prefix = "el") {
    _seq += 1;
    return `${prefix}_${Date.now().toString(36)}_${_seq}`;
}

export function defaultStyle(overrides = {}) {
    return Object.assign(
        {
            fontSize: 11,
            color: "#000000",
            bold: false,
            italic: false,
            underline: false,
            align: "left",
            lineHeight: 1.3,
        },
        overrides
    );
}

const DEFAULT_SIZE = {
    text: [60, 8],
    field: [60, 8],
    image: [40, 30],
    rectangle: [40, 25],
    circle: [30, 30],
    line: [60, 0.5],
    barcode: [50, 15],
    qrcode: [25, 25],
    signature: [60, 18],
    pagebreak: [190, 4],
    companylogo: [40, 18],
    companyinfo: [70, 30],
    header: [210, 25],
    page_number: [40, 6],
    footer: [190, 12],
    table: [190, 50],
    taxtotals: [80, 26],
    paymentqr: [28, 28],
};

export function createElement(type, x = 20, y = 20, settings = {}) {
    const paper = PAPER_SIZES[settings.paper_format] || PAPER_SIZES.a4;
    const [w, h] = DEFAULT_SIZE[type] || [40, 10];
    const el = {
        id: newId(type),
        type,
        x: Math.round(x * 10) / 10,
        y: Math.round(y * 10) / 10,
        w,
        h,
        style: defaultStyle(),
    };
    switch (type) {
        case "text":
            el.content = "";
            break;
        case "field":
            el.field = "";
            el.style.fontSize = 12;
            break;
        case "companyinfo":
            el.style.fontSize = 9;
            el.style.color = "#4d4d4d";
            break;
        case "companylogo":
            break;
        case "header":
            el.x = 0;
            el.y = 0;
            el.w = paper.w;
            el.style = defaultStyle({ fontSize: 9, color: "#4d4d4d", logo: true, logoLeft: false });
            break;
        case "footer":
            el.x = (paper.w - w) / 2;
            el.y = paper.h - 20;
            el.style = defaultStyle({ fontSize: 8, color: "#666666", align: "center", showPage: true, showCompany: true });
            break;
        case "page_number":
            el.style = defaultStyle({ fontSize: 10, align: "center", format: "page_of" });
            break;
        case "rectangle":
            el.style = defaultStyle({ fill: "#ffffff", borderColor: "#000000", borderWidth: 1 });
            break;
        case "circle":
            el.style = defaultStyle({ fill: "#ffffff", borderColor: "#000000", borderWidth: 1 });
            break;
        case "line":
            el.style = defaultStyle({ color: "#000000", thicknessMm: 0.35 });
            break;
        case "barcode":
            el.symbology = "code128";
            el.value = "1234567";
            el.field = "";
            break;
        case "qrcode":
            el.value = "https://www.odoo.com";
            el.field = "";
            break;
        case "signature":
            el.content = "Signature";
            el.imageField = "";
            break;
        case "table":
            el.source = "";
            el.columns = [];
            el.rows = 4;
            el.style = defaultStyle({
                fontSize: 10,
                borderColor: "#000000",
                tableBorderWidth: 0.5,
                tableHead: true,
                zebra: true,
                zebraColor: "#f2f2f2",
            });
            break;
        case "image":
            el.image = { kind: "static", data: "" };
            break;
        case "taxtotals":
            el.labels = {};
            el.style = defaultStyle({
                fontSize: 10,
                showTotal: true,
                showDue: true,
                totalFill: "#16736b",
                totalColor: "#ffffff",
            });
            break;
        default:
            break;
    }
    return el;
}

export function cloneElement(el) {
    const copy = JSON.parse(JSON.stringify(el));
    copy.id = newId(el.type);
    copy.x += 5;
    copy.y += 5;
    return copy;
}

export function parseDesign(raw) {
    let design = {};
    try {
        design = typeof raw === "string" ? JSON.parse(raw) : raw || {};
    } catch {
        design = {};
    }
    const settings = Object.assign({}, DEFAULT_SETTINGS, design.settings || {});
    const elements = Array.isArray(design.elements) ? design.elements.filter((e) => e && e.type) : [];
    return { version: 1, settings, elements };
}

export function serializeDesign(settings, elements) {
    return JSON.stringify({ version: 1, settings, elements });
}

/** Snap `value` to the closest candidate within tolerance (mm). */
export function snapValue(value, candidates, tolerance = 0.7) {
    let best = null;
    for (const cand of candidates) {
        const d = Math.abs(cand - value);
        if (d <= tolerance && (!best || d < Math.abs(best.at - value))) {
            best = { at: cand };
        }
    }
    return best;
}

export function pageMm(settings) {
    return PAPER_SIZES[settings.paper_format] || PAPER_SIZES.a4;
}

/** Alignment candidates for the moving element edges/center. */
export function snapCandidates(el, settings, others) {
    const paper = pageMm(settings);
    const xC = [0, paper.w / 2, paper.w, settings.margin_left, paper.w - settings.margin_right];
    const yC = [0, settings.margin_top, paper.h - settings.margin_bottom, paper.h];
    for (const o of others) {
        if (o.id === el.id || o.type === "pagebreak") {
            continue;
        }
        xC.push(o.x, o.x + o.w / 2, o.x + o.w);
        yC.push(o.y, o.y + o.h / 2, o.y + o.h);
    }
    return { xC, yC };
}
