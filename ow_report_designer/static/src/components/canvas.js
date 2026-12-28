/**
 * Report Designer — the page canvas: rulers, zoomable page, element boxes,
 * drag-to-move, handle-resize, snapping guides, drop target.
 */
import { Component, useRef, onWillUnmount } from "@odoo/owl";
import { PX_PER_MM, pageMm, snapCandidates, snapValue } from "../core/design";

export class Canvas extends Component {
    static template = "ow_report_designer.Canvas";
    static components = {};
    static props = {
        designer: Object,
        rev: Number,
    };

    setup() {
        this.pageRef = useRef("page");
        this._drag = null;
        onWillUnmount(() => {
            this._stop();
            this._onColUp();
        });
    }

    get designer() {
        return this.props.designer;
    }

    get state() {
        return this.designer.state;
    }

    get paper() {
        return pageMm(this.state.settings);
    }

    get zoom() {
        return this.state.zoom;
    }

    get isEmpty() {
        return !this.state.elements.length;
    }

    clientToMm(ev) {
        const rect = this.pageRef.el.getBoundingClientRect();
        return {
            x: (ev.clientX - rect.left) / this.zoom / PX_PER_MM,
            y: (ev.clientY - rect.top) / this.zoom / PX_PER_MM,
        };
    }

    onDragOver(ev) {
        ev.preventDefault();
        ev.dataTransfer.dropEffect = "copy";
    }

    onDrop(ev) {
        ev.preventDefault();
        let payload = null;
        try {
            payload = JSON.parse(ev.dataTransfer.getData("text/plain") || "null");
        } catch {
            payload = null;
        }
        const pos = this.clientToMm(ev);
        this.designer.handleDropPayload(payload, pos.x, pos.y);
    }

    onPagePointerDown(ev) {
        if (ev.target === this.pageRef.el || ev.target.classList.contains("rp-page-inner")) {
            this.designer.select(null);
        }
    }

    onElementPointerDown(ev, el) {
        if (ev.button !== 0) {
            return;
        }
        ev.stopPropagation();
        this.designer.select(el.id, ev.shiftKey);
        this._drag = {
            mode: "move",
            el,
            startX: ev.clientX,
            startY: ev.clientY,
            origX: el.x,
            origY: el.y,
            moved: false,
        };
        // the undo step is taken on the first real move: a plain click only selects
        window.addEventListener("pointermove", this._onMove);
        window.addEventListener("pointerup", this._onUp);
    }

    onHandlePointerDown(ev, el, dir) {
        ev.stopPropagation();
        ev.preventDefault();
        this._drag = {
            mode: "resize",
            dir,
            el,
            startX: ev.clientX,
            startY: ev.clientY,
            orig: { x: el.x, y: el.y, w: el.w, h: el.h },
        };
        window.addEventListener("pointermove", this._onMove);
        window.addEventListener("pointerup", this._onUp);
    }

    _onMove = (ev) => {
        const d = this._drag;
        if (!d) {
            return;
        }
        const zoom = this.zoom;
        const dx = (ev.clientX - d.startX) / zoom / PX_PER_MM;
        const dy = (ev.clientY - d.startY) / zoom / PX_PER_MM;
        const el = d.el;
        const settings = this.state.settings;
        const paper = this.paper;

        if (d.mode === "move") {
            if (!d.moved && Math.abs(dx) < 0.1 && Math.abs(dy) < 0.1) {
                return;
            }
            d.moved = true;
            this._commitOnce(d);
            let nx = d.origX + dx;
            let ny = d.origY + dy;
            const { xC, yC } = snapCandidates(el, settings, this.state.elements);
            const guides = [];
            const sx = snapValue(nx, xC);
            if (sx) {
                nx = sx.at;
                guides.push({ axis: "x", v: sx.at });
            }
            const sy = snapValue(ny, yC);
            if (sy) {
                ny = sy.at;
                guides.push({ axis: "y", v: sy.at });
            }
            // center / right edge snapping
            if (!sx) {
                const sc = snapValue(nx + el.w / 2, xC);
                if (sc) {
                    nx = sc.at - el.w / 2;
                    guides.push({ axis: "x", v: sc.at });
                } else {
                    const sr = snapValue(nx + el.w, xC);
                    if (sr) {
                        nx = sr.at - el.w;
                        guides.push({ axis: "x", v: sr.at });
                    }
                }
            }
            if (!sy) {
                const sc = snapValue(ny + el.h / 2, yC);
                if (sc) {
                    ny = sc.at - el.h / 2;
                } else {
                    const sr = snapValue(ny + el.h, yC);
                    if (sr) {
                        ny = sr.at - el.h;
                    }
                }
            }
            el.x = Math.round(nx * 10) / 10;
            el.y = Math.round(ny * 10) / 10;
            this.state.guides = guides;
        } else {
            this._commitOnce(d);
            const o = d.orig;
            let { x, y, w, h } = o;
            if (d.dir.includes("e")) {
                w = Math.max(2, o.w + dx);
            }
            if (d.dir.includes("s")) {
                h = Math.max(2, o.h + dy);
            }
            if (d.dir.includes("w")) {
                w = Math.max(2, o.w - dx);
                x = o.x + o.w - w;
            }
            if (d.dir.includes("n")) {
                h = Math.max(2, o.h - dy);
                y = o.y + o.h - h;
            }
            el.x = Math.round(x * 10) / 10;
            el.y = Math.round(y * 10) / 10;
            el.w = Math.round(w * 10) / 10;
            el.h = Math.round(h * 10) / 10;
        }
        this.designer.bump();
    };

    _commitOnce(drag) {
        if (!drag.committed) {
            drag.committed = true;
            this.designer.commit();
        }
    }

    _onUp = () => {
        this._stop();
    };

    _stop() {
        this._drag = null;
        this.state.guides = [];
        this.designer.bump();
        window.removeEventListener("pointermove", this._onMove);
        window.removeEventListener("pointerup", this._onUp);
    }

    get rulerTicksH() {
        const out = [];
        for (let mm = 0; mm <= this.paper.w + 0.01; mm += 5) {
            out.push(Math.round(mm));
        }
        return out;
    }

    get rulerTicksV() {
        const out = [];
        for (let mm = 0; mm <= this.paper.h + 0.01; mm += 5) {
            out.push(Math.round(mm));
        }
        return out;
    }

    get selectedEl() {
        const id = this.state.selection[0];
        return id ? this.state.elements.find((e) => e.id === id) : null;
    }

    get handleDirs() {
        return ["nw", "n", "ne", "e", "se", "s", "sw", "w"];
    }

    handleStyle(el, dir) {
        const z = this.zoom * PX_PER_MM;
        const x = el.x * z;
        const y = el.y * z;
        const w = el.w * z;
        const h = el.h * z;
        const pos = {
            nw: [x, y, "nwse-resize"],
            n: [x + w / 2, y, "ns-resize"],
            ne: [x + w, y, "nesw-resize"],
            e: [x + w, y + h / 2, "ew-resize"],
            se: [x + w, y + h, "nwse-resize"],
            s: [x + w / 2, y + h, "ns-resize"],
            sw: [x, y + h, "nesw-resize"],
            w: [x, y + h / 2, "ew-resize"],
        }[dir];
        return `left:${pos[0]}px;top:${pos[1]}px;cursor:${pos[2]};`;
    }

    rowsOf(el) {
        const n = Math.max(1, Math.min(el.rows || 4, 40));
        return Array.from({ length: n }, (_, i) => i);
    }

    liveValue(el) {
        return (this.state.samples.fields || {})[el.id] || "";
    }

    sampleRows(el) {
        return (this.state.samples.tables || {})[el.id] || [];
    }

    fillerRows(el) {
        const wanted = Math.max(1, Math.min(el.rows || 4, 40));
        const missing = wanted - Math.min(wanted, this.sampleRows(el).length);
        return Array.from({ length: Math.max(0, missing) }, (_, i) => i);
    }

    barcodeText(el) {
        const live = (this.state.samples.barcodes || {})[el.id];
        if (live) {
            return live;
        }
        if (el.value) {
            return el.value;
        }
        return el.field ? String(el.field) : "1234567";
    }

    companyField(key) {
        const company = this.state.company;
        const value = company ? company[key] : "";
        if (Array.isArray(value)) {
            return value[1] || "";
        }
        return value || "";
    }

    addressLine() {
        const parts = [
            this.companyField("street"),
            this.companyField("zip"),
            this.companyField("city"),
            this.companyField("country_id"),
        ];
        return parts.filter(Boolean).join(" ");
    }

    /**
     * Keeps the header content within the page margins, the band itself spans
     * the whole sheet: same rule as _header_band_padding() of the renderer.
     */
    headerBandStyle(el) {
        const s = this.state.settings;
        const clamp = (value) => Math.max(Math.min(value, el.w / 3), 0);
        const left = clamp((s.margin_left ?? 10) - el.x);
        const right = clamp(el.x + el.w - (this.paper.w - (s.margin_right ?? 10)));
        const direction = el.style?.logoLeft ? "row-reverse" : "row";
        return `padding:0 ${right}mm 0 ${left}mm;flex-direction:${direction};`;
    }

    headerLogoStyle(el) {
        return `max-height:${Math.max(el.h - 4, 4)}mm;`;
    }

    logoSrc() {
        const company = this.state.company;
        if (!company || !company.id) {
            return "";
        }
        return `/web/image?model=res.company&id=${company.id}&field=logo`;
    }

    elStyle(el) {
        const s = el.style || {};
        const parts = [
            `left:${el.x}mm`,
            `top:${el.y}mm`,
            `width:${el.w}mm`,
            `height:${el.h}mm`,
            `font-size:${s.fontSize || 11}pt`,
            `color:${s.color || "#000000"}`,
            `text-align:${s.align || "left"}`,
            `line-height:${s.lineHeight || 1.3}`,
        ];
        if (s.bold) {
            parts.push("font-weight:bold");
        }
        if (s.italic) {
            parts.push("font-style:italic");
        }
        if (s.underline) {
            parts.push("text-decoration:underline");
        }
        if (s.uppercase) {
            parts.push("text-transform:uppercase");
        }
        if (s.fill) {
            parts.push(`background-color:${s.fill}`);
        }
        if (el.type === "footer" && s.topLine) {
            const color = s.topLineColor || s.color || "#666666";
            parts.push(`border-top:${s.topLineWidth || 0.35}mm solid ${color}`, "padding-top:1.2mm");
        }
        if (el.type === "rectangle" || el.type === "circle") {
            parts.push(`border:${s.borderWidth || 1}px solid ${s.borderColor || "#000000"}`);
            if (el.type === "circle") {
                parts.push("border-radius:50%");
            }
            if (!s.fill) {
                parts.push("background-color:transparent");
            }
        }
        return parts.join(";");
    }

    /** The record shown on the canvas would not print this element. */
    isHidden(el) {
        return (this.state.samples.hidden || []).includes(el.id);
    }

    hasCondition(el) {
        return Boolean((el.visibleIf && el.visibleIf.field) || (el.type === "field" && el.hideEmpty));
    }

    colStyle(el, col) {
        const width = Number(col.width) || 0;
        return (width ? `width:${width}%;` : "") + `text-align:${col.align || "left"}`;
    }

    totalsRows(el) {
        return (this.state.samples.totals || {})[el.id] || [];
    }

    totalsRowStyle(el, row) {
        const s = el.style || {};
        if (row[0] === "total") {
            return `font-weight:bold;background:${s.totalFill || "transparent"};color:${
                s.totalColor || s.color || "#000"
            };font-size:${(s.fontSize || 10) * 1.2}pt;`;
        }
        if (row[0] === "due") {
            return `font-weight:bold;border-top:0.3mm solid ${s.color || "#000"};`;
        }
        return "";
    }

    paymentQrSrc(el) {
        return (this.state.samples.images || {})[el.id] || "";
    }

    onColumnResizeDown(ev, el, index) {
        ev.stopPropagation();
        ev.preventDefault();
        const cols = el.columns || [];
        if (index >= cols.length - 1) {
            return;
        }
        // normalise to percentages first (columns without a width share the rest)
        const set = cols.filter((c) => Number(c.width) > 0);
        const used = set.reduce((sum, c) => sum + Number(c.width), 0);
        const free = cols.length - set.length;
        const share = free ? Math.max((100 - used) / free, 3) : 0;
        this.designer.commit();
        for (const c of cols) {
            if (!(Number(c.width) > 0)) {
                c.width = Math.round(share * 10) / 10;
            }
        }
        this._colDrag = {
            el,
            index,
            startX: ev.clientX,
            left: Number(cols[index].width),
            right: Number(cols[index + 1].width),
        };
        window.addEventListener("pointermove", this._onColMove);
        window.addEventListener("pointerup", this._onColUp);
    }

    _onColMove = (ev) => {
        const d = this._colDrag;
        if (!d) {
            return;
        }
        const dxMm = (ev.clientX - d.startX) / this.zoom / PX_PER_MM;
        const dPct = (dxMm / Math.max(d.el.w, 1)) * 100;
        const total = d.left + d.right;
        const left = Math.min(Math.max(d.left + dPct, 3), total - 3);
        d.el.columns[d.index].width = Math.round(left * 10) / 10;
        d.el.columns[d.index + 1].width = Math.round((total - left) * 10) / 10;
        this.designer.bump();
    };

    _onColUp = () => {
        this._colDrag = null;
        window.removeEventListener("pointermove", this._onColMove);
        window.removeEventListener("pointerup", this._onColUp);
        this.designer.bump();
    };

    isSelected(el) {
        return this.state.selection.includes(el.id);
    }

    barcodeSrc(el) {
        const data = encodeURIComponent(this.barcodeText(el));
        if (el.type === "qrcode") {
            return `/ow_report_designer/barcode?kind=qrcode&data=${data}`;
        }
        const symbology = encodeURIComponent(el.symbology || "code128");
        return `/ow_report_designer/barcode?kind=barcode&symbology=${symbology}&data=${data}`;
    }

    companyLine(company, key) {
        return (company && company[key]) || "";
    }

    get marginGuides() {
        const s = this.state.settings;
        return {
            left: s.margin_left,
            top: s.margin_top,
            right: this.paper.w - s.margin_right,
            bottom: this.paper.h - s.margin_bottom,
        };
    }
}
