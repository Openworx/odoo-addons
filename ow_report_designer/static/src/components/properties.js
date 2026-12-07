/**
 * Report Designer — PROPERTIES panel: edits the selected element live (values
 * bind straight to the design). The first change pushes one Undo snapshot.
 */
import { Component, onWillUpdateProps } from "@odoo/owl";
import {
    CONDITION_OPS,
    PAGE_NUMBER_FORMATS,
    SYMBOLOGIES,
    TOTALS_LABELS,
    TYPE_LABELS,
} from "../core/element_types";
import { TranslateButton } from "./translate";

export class PropertiesPanel extends Component {
    static template = "ow_report_designer.PropertiesPanel";
    static components = { TranslateButton };
    static props = {
        designer: Object,
        elId: [Number, String],
        rev: { type: Number, optional: true },
    };

    setup() {
        this.symbolologies = SYMBOLOGIES;
        this.pageNumberFormats = PAGE_NUMBER_FORMATS;
        this.conditionOps = CONDITION_OPS;
        this.totalsLabels = TOTALS_LABELS;
        this._snapshotted = false;
        onWillUpdateProps((next) => {
            if (next.elId !== this.props.elId) {
                this._snapshotted = false;
            }
        });
    }

    get designer() {
        return this.props.designer;
    }

    get el() {
        return this.designer.state.elements.find((e) => e.id === this.props.elId);
    }

    bringToFront() {
        this.designer.bringToFront();
    }

    sendToBack() {
        this.designer.sendToBack();
    }

    duplicate() {
        this.designer.duplicateSelected();
    }

    /** One Undo step before the first change of the element: the panel's
     * inputs write straight into the design. Called from the capture phase of
     * input/change (before the input's own handler) and by the click setters. */
    snapshotOnce() {
        if (!this._snapshotted) {
            this._snapshotted = true;
            this.designer.commit();
        }
    }

    set(key, value) {
        const el = this.el;
        if (!el) {
            return;
        }
        el[key] = value;
    }

    /** set() + refresh the canvas and its live values (conditions, formatting) */
    setLive(key, value) {
        this.designer.commit();
        this.set(key, value);
        this.designer.bump();
        this.designer.refreshSamples();
    }

    setStyleLive(key, value) {
        this.setStyle(key, value);
        this.designer.bump();
        this.designer.refreshSamples();
    }

    setCondition(key, value) {
        const el = this.el;
        if (!el) {
            return;
        }
        const cond = { op: "set", ...(el.visibleIf || {}) };
        cond[key] = value;
        this.setLive("visibleIf", cond.field ? cond : null);
    }

    setLabel(key, value) {
        const el = this.el;
        if (!el) {
            return;
        }
        el.labels = el.labels || {};
        el.labels[key] = { ...(el.labels[key] || {}), content: value };
        this.designer.bump();
        this.designer.refreshSamples();
    }

    get hasVisibility() {
        const el = this.el;
        return el && !["header", "footer", "page_number", "pagebreak"].includes(el.type);
    }

    setNum(key, ev) {
        const num = parseFloat(ev.target.value);
        this.set(key, Number.isNaN(num) ? 0 : Math.round(num * 100) / 100);
    }

    setStyle(key, value) {
        const el = this.el;
        if (el) {
            el.style[key] = value;
        }
    }

    setStyleNum(key, ev) {
        const num = parseFloat(ev.target.value);
        this.setStyle(key, Number.isNaN(num) ? 0 : num);
    }

    toggleStyle(key) {
        const el = this.el;
        if (el) {
            this.snapshotOnce();
            el.style[key] = !el.style[key];
        }
    }

    apply() {
        // properties are bound live; Apply just acknowledges & re-snapshots
        this._snapshotted = false;
        this.designer.notification.add("Element updated.", { type: "success" });
    }

    remove() {
        const id = this.props.elId;
        this.designer.select(id);
        this.designer.deleteSelected();
    }

    onFileChanged(ev) {
        const file = ev.target.files && ev.target.files[0];
        const el = this.el;
        if (!file || !el) {
            return;
        }
        if (file.size > 3 * 1024 * 1024) {
            this.designer.notification.add(
                "Images should stay below 3 MB: they are embedded in the report design.",
                { type: "warning" }
            );
            return;
        }
        const reader = new FileReader();
        reader.onload = () => {
            this.designer.commit();
            el.image = { kind: "static", data: reader.result };
            this.render();
        };
        reader.readAsDataURL(file);
    }

    addColumn() {
        const el = this.el;
        if (!el) {
            return;
        }
        this.designer.commit();
        if (!Array.isArray(el.columns)) {
            el.columns = [];
        }
        el.columns.push({ field: "", label: "", width: 0, align: "left" });
    }

    removeColumn(index) {
        const el = this.el;
        if (!el) {
            return;
        }
        this.designer.commit();
        el.columns.splice(index, 1);
    }

    get fieldOptions() {
        return this.designer.state.fieldOptions;
    }

    get sourceOptions() {
        return this.designer.state.fieldOptions.filter(
            (f) => f.type === "one2many" || f.type === "many2many"
        );
    }

    get typeLabel() {
        return TYPE_LABELS[this.el ? this.el.type : ""] || "";
    }
}
