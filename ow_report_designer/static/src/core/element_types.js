/**
 * Catalogue of draggable components (right panel "COMPONENTS") and per-type
 * presentation metadata used by the palette, the canvas and the properties panel.
 */

export const COMPONENTS = [
    { type: "text", label: "Text", icon: "fa fa-font" },
    { type: "rectangle", label: "Rectangle", icon: "fa fa-square-o" },
    { type: "circle", label: "Circle", icon: "fa fa-circle-o" },
    { type: "line", label: "Line", icon: "fa fa-minus" },
    { type: "barcode", label: "Barcode", icon: "fa fa-barcode" },
    { type: "qrcode", label: "QR Code", icon: "fa fa-qrcode" },
    { type: "signature", label: "Signature", icon: "fa fa-pencil-square-o" },
    { type: "pagebreak", label: "Page Break", icon: "fa fa-level-down" },
    { type: "companylogo", label: "Company Logo", icon: "fa fa-picture-o" },
    { type: "companyinfo", label: "Company Info", icon: "fa fa-building-o" },
    { type: "header", label: "Header", icon: "fa fa-header" },
    { type: "page_number", label: "Page Number", icon: "fa fa-file-o" },
    { type: "footer", label: "Footer", icon: "fa fa-bars" },
    { type: "table", label: "Table", icon: "fa fa-table" },
    { type: "image", label: "Image", icon: "fa fa-file-image-o" },
    { type: "field", label: "Field", icon: "fa fa-database" },
    { type: "taxtotals", label: "Totals & Taxes", icon: "fa fa-calculator" },
    { type: "paymentqr", label: "Payment QR", icon: "fa fa-qrcode" },
];

// "Show only if" operators (element.visibleIf.op)
export const CONDITION_OPS = [
    ["set", "is set"],
    ["notset", "is empty"],
    ["eq", "="],
    ["ne", "≠"],
    ["gt", ">"],
    ["lt", "<"],
];

// labels of the Totals & Taxes element (element.labels[key].content)
export const TOTALS_LABELS = [
    ["total", "Total"],
    ["due", "Amount Due"],
    ["on", "on"],
    ["rounding", "Rounding"],
];

export const TYPE_LABELS = Object.fromEntries(COMPONENTS.map((c) => [c.type, c.label]));

export const SYMBOLOGIES = [
    ["code128", "Code 128"],
    ["code39", "Code 39"],
    ["ean13", "EAN 13"],
    ["ean8", "EAN 8"],
    ["upca", "UPC-A"],
    ["itf", "ITF"],
    ["pzn", "PZN"],
    ["usps", "USPS"],
];

export const PAGE_NUMBER_FORMATS = [
    ["page_of", "Page X / Y"],
    ["of", "X / Y"],
    ["page", "X"],
];

export const FIELD_TYPE_ICONS = {
    char: "fa fa-text-width",
    text: "fa fa-align-left",
    html: "fa fa-html5",
    selection: "fa fa-list",
    boolean: "fa fa-check-square-o",
    integer: "fa fa-hashtag",
    float: "fa fa-hashtag",
    monetary: "fa fa-money",
    date: "fa fa-calendar",
    datetime: "fa fa-calendar",
    many2one: "fa fa-arrow-right",
    one2many: "fa fa-arrow-right",
    many2many: "fa fa-arrow-right",
    binary: "fa fa-file-o",
};
