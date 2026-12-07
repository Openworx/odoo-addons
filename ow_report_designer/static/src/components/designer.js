/**
 * Report Designer — main client action (full-screen designer).
 */
import { useRef, useState, onMounted, onWillUnmount, useChildSubEnv, Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { useService } from "@web/core/utils/hooks";
import { useExternalListener } from "@odoo/owl";
import { rpc } from "@web/core/network/rpc";
import { browser } from "@web/core/browser/browser";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { user } from "@web/core/user";

import {
    DEFAULT_SETTINGS,
    PAPER_SIZES,
    createElement,
    cloneElement,
    pageMm,
    parseDesign,
    serializeDesign,
} from "../core/design";
import { COMPONENTS } from "../core/element_types";
import { Canvas } from "./canvas";
import { FieldTree } from "./field_tree";
import { PropertiesPanel } from "./properties";
import { HistoryDialog, SaveAsTemplateDialog } from "./dialogs";
import { translatedText } from "./translate";

export class DesignerRoot extends Component {
    static template = "ow_report_designer.Designer";
    static components = { Canvas, FieldTree, PropertiesPanel };
    static props = {
        ...standardActionServiceProps,
        reportId: { type: Number, optional: true },
    };
    static extractProps(action) {
        return { reportId: (action.params && action.params.report_id) || undefined };
    }

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.ui = useService("ui");

        this.COMPONENTS = COMPONENTS;
        this.componentGroups = [
            { label: _t("Text & Shapes"), types: ["text", "rectangle", "circle", "line"] },
            { label: _t("Data & Codes"), types: ["field", "table", "taxtotals", "image", "barcode", "qrcode", "paymentqr"] },
            { label: _t("Document Parts"), types: ["header", "footer", "page_number", "pagebreak"] },
            { label: _t("Corporate"), types: ["companylogo", "companyinfo", "signature"] },
        ]
            .map((g) => ({ ...g, items: g.types.map((t) => COMPONENTS.find((c) => c.type === t)).filter(Boolean) }))
            .filter((g) => g.items.length);
        this.paperOptions = Object.entries(PAPER_SIZES).map(([key, v]) => ({ key, label: v.label }));

        this.rootRef = useRef("root");
        this.state = useState({
            loading: true,
            name: "",
            description: "",
            isTemplate: false,
            settings: { ...DEFAULT_SETTINGS },
            elements: [],
            selection: [],
            zoom: 1,
            guides: [],
            dirty: false,
            company: null,
            models: [],
            fieldOptions: [],
            templates: [],
            builtin: [],
            rev: 0,
            modelRev: 0,
            samples: {},
            languages: [], // installed [code, name] pairs
            canvasLang: "", // language the canvas (and Preview) show; "" = default texts
            // standard report this design is printed instead of (manager only)
            replacesReportId: false,
            canReplace: false,
            replaceable: [], // [{id, name}] standard reports of the model
            previewOptions: [], // [[id, name]] records to preview
            moreOpen: false,
        });
        this.undoStack = [];
        this.redoStack = [];
        this.reportId = this.props.reportId;

        onMounted(() => this.load());
        onWillUnmount(() => clearTimeout(this._sampleTimer));
        useExternalListener(document, "keydown", (ev) => this.onKeydown(ev));
        useExternalListener(window, "beforeunload", (ev) => {
            if (this.state.dirty) {
                ev.preventDefault();
                ev.returnValue = "";
            }
        });
        useChildSubEnv({ designer: this });
    }

    async load() {
        try {
            const data = await this.orm.call("report.designer.report", "get_designer_data", [[this.reportId]]);
            const design = parseDesign(data.design);
            design.settings.model = data.model_model;
            design.settings.report_type = data.report_type;
            design.settings.paper_format = data.paper_format;
            this.state.name = data.name;
            this.state.description = data.description;
            this.state.isTemplate = data.is_template;
            this.state.settings = design.settings;
            this.state.elements = design.elements;
            this.state.replacesReportId = data.replaces_report_id || false;
            this.state.canReplace = Boolean(data.can_replace);
            this.undoStack = [];
            this.redoStack = [];
            this.state.loading = false;
            this.state.modelRev = (this.state.modelRev || 0) + 1;
            this.bump();
            this.refreshFieldOptions();
            this.refreshSamples(true);
            this.loadSidebar();
            this.loadReplaceable();
            this.searchPreviewRecords("");
        } catch (e) {
            this.notification.add(_t("Could not load the report: %s", e.message || e), { type: "danger" });
            this.state.loading = false;
        }
    }

    async loadSidebar() {
        try {
            const company = await this.orm.searchRead(
                "res.company",
                [["id", "=", user.activeCompany.id]],
                ["name", "phone", "email", "street", "zip", "city", "country_id", "vat"],
                { limit: 1 }
            );
            this.state.company = company[0] || null;
            // the PDF header prints the field's own label ("Tax ID", "VAT", ...)
            this.orm
                .call("res.company", "fields_get", [["vat"]], { attributes: ["string"] })
                .then((fields) => {
                    this.state.vatLabel = fields.vat?.string || "";
                    this.bump(); // the canvas re-renders through its `rev` prop
                })
                .catch(() => {});
            const [models, templates, builtin, languages] = await Promise.all([
                this.orm.searchRead(
                    "ir.model",
                    [
                        ["transient", "=", false],
                        ["abstract", "=", false],
                        ["model", "not =like", "ir.%"],
                        ["model", "not =like", ".%"],
                        ["model", "not =like", "test.%"],
                    ],
                    ["model", "name"],
                    { limit: 600, order: "name asc" }
                ),
                this.orm.searchRead(
                    "report.designer.report",
                    this.reportId
                        ? [["is_template", "=", true], ["id", "!=", this.reportId]]
                        : [["is_template", "=", true]],
                    ["name", "model_id", "description"],
                    { limit: 50, order: "name asc" }
                ),
                rpc("/ow_report_designer/builtin_templates").catch(() => []),
                this.orm.call("res.lang", "get_installed", []).catch(() => []),
            ]);
            this.state.languages = languages || [];
            this.state.models = models;
            this.state.templates = templates;
            this.state.builtin = builtin || [];
            this.bump();
        } catch (e) {
            console.warn("Report Designer: sidebar could not load", e);
        }
    }

    async refreshFieldOptions() {
        try {
            const tree = await this.orm.call("report.designer.report", "get_model_field_tree", [
                [this.reportId],
                null,
                "",
                this.state.settings.model,
            ]);
            const options = [];
            for (const section of tree.sections) {
                for (const f of section.fields) {
                    options.push({ path: f.path, string: f.string, type: f.type });
                }
            }
            this.state.fieldOptions = options;
        } catch {
            this.state.fieldOptions = [];
        }
    }

    async save() {
        try {
            await this.orm.call("report.designer.report", "save_design", [
                [this.reportId],
                this.state.name,
                this.design,
                { ...this.state.settings, replaces_report_id: this.state.replacesReportId || false },
            ]);
        } catch (e) {
            this.notification.add(e.data?.message || e.message || String(e), {
                type: "danger",
                title: _t("Save failed"),
            });
            return false;
        }
        this.state.dirty = false;
        this.notification.add(_t("Report saved."), { type: "success" });
        return true;
    }

    get design() {
        return serializeDesign(this.state.settings, this.state.elements);
    }

    openSaveAsTemplate() {
        this.dialog.add(SaveAsTemplateDialog, {
            initialName: this.state.name || _t("Report Template"),
            onConfirm: async (name, description) => {
                const res = await this.orm.call("report.designer.report", "save_as_template", [
                    [this.reportId],
                    this.design,
                    name,
                    description || "",
                ]);
                this.notification.add(_t('Template "%s" saved. It is now in your Print menu too.', name), {
                    type: "success",
                });
                this.loadSidebar();
                return res;
            },
        });
    }

    async preview() {
        // Open the target tab synchronously while the user gesture is still
        // valid: after the async render RPC, window.open() is popup-blocked.
        const win = window.open("about:blank", "_blank");
        this.ui.block();
        try {
            const b64 = await this.orm.call("report.designer.report", "action_preview", [
                [this.reportId],
                this.design,
                this.state.canvasLang || null,
            ]);
            const blob = new Blob([this.b64ToBytes(b64)], { type: "application/pdf" });
            const url = URL.createObjectURL(blob);
            if (win) {
                win.location.href = url;
            } else {
                browser.open(url);
            }
            setTimeout(() => URL.revokeObjectURL(url), 120_000);
        } catch (e) {
            if (win) {
                win.close();
            }
            this.notification.add(e.data?.message || e.message || String(e), {
                type: "danger",
                title: _t("Preview failed"),
            });
        } finally {
            this.ui.unblock();
        }
    }

    b64ToBytes(b64) {
        const bin = atob(b64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) {
            bytes[i] = bin.charCodeAt(i);
        }
        return bytes;
    }

    openBlob(bytes, mime) {
        const blob = new Blob([bytes], { type: mime });
        const url = URL.createObjectURL(blob);
        browser.open(url);
        setTimeout(() => URL.revokeObjectURL(url), 60_000);
    }

    async close() {
        const go = () =>
            this.actionService.doAction("ow_report_designer.action_report_designer_report");
        if (this.state.dirty) {
            this.dialog.add(ConfirmationDialog, {
                title: _t("Unsaved changes"),
                body: _t("You have unsaved changes in this report. Discard them?"),
                confirmLabel: _t("Discard"),
                confirm: go,
                cancel: () => {},
            });
        } else {
            go();
        }
    }

    snapshot() {
        return JSON.stringify(this.state.elements);
    }

    bump() {
        // Shared useState proxies only notify their owner component in OWL 3;
        // children (Canvas/PropertiesPanel) re-render through the `rev` prop.
        this.state.rev++;
    }

    // Live sample values: the canvas shows the same record data the
    // Preview renders, refreshed a beat after the last binding change.
    dataKey() {
        const bits = [this.state.settings.model, this.state.settings.preview_res_id || ""];
        for (const el of this.state.elements) {
            if (el.visibleIf && el.visibleIf.field) {
                bits.push("c:" + el.id + JSON.stringify(el.visibleIf));
            }
            if (el.type === "field") {
                bits.push(
                    "f:" +
                        [el.field, el.dateOnly, el.decimals, el.prefix, el.suffix, el.hideEmpty]
                            .map((v) => (v === undefined || v === null ? "" : String(v)))
                            .join("|")
                );
            } else if (el.type === "taxtotals" || el.type === "paymentqr") {
                bits.push(el.type + ":" + el.id + JSON.stringify(el.labels || {}) + JSON.stringify(el.style || {}));
            } else if (el.type === "table") {
                bits.push(
                    "t:" +
                        (el.source || "") +
                        "|" +
                        (el.columns || []).map((c) => [c.field, c.dateOnly, c.decimals].join("~")).join(",")
                );
            } else if (el.type === "barcode" || el.type === "qrcode") {
                bits.push("b:" + (el.field || "") + "|" + (el.value || ""));
            }
        }
        return bits.join(";");
    }

    refreshSamples(force = false) {
        if (!this.reportId || !this.state.elements.length) {
            return;
        }
        const key = this.dataKey();
        if (!force && key === this._sampleKey) {
            return;
        }
        this._sampleKey = key;
        clearTimeout(this._sampleTimer);
        this._sampleTimer = setTimeout(async () => {
            try {
                const res = await this.orm.call("report.designer.report", "get_sample_data", [
                    [this.reportId],
                    this.design,
                ]);
                if (this.dataKey() === key) {
                    this.state.samples = res || {};
                    this.bump();
                }
            } catch {
                // offline/RPC hiccup: the canvas keeps showing field paths
            }
        }, 600);
    }

    commit() {
        this.bump();
        this.refreshSamples();
        const snap = this.snapshot();
        const last = this.undoStack[this.undoStack.length - 1];
        if (last === snap) {
            return;
        }
        this.undoStack.push(snap);
        if (this.undoStack.length > 60) {
            this.undoStack.shift();
        }
        this.redoStack = [];
        this.state.dirty = true;
    }

    undo() {
        if (!this.undoStack.length) {
            return;
        }
        this.redoStack.push(this.snapshot());
        const snap = this.undoStack.pop();
        this.applySnapshot(snap);
    }

    redo() {
        if (!this.redoStack.length) {
            return;
        }
        this.undoStack.push(this.snapshot());
        const snap = this.redoStack.pop();
        this.applySnapshot(snap);
    }

    applySnapshot(snap) {
        try {
            this.state.elements = JSON.parse(snap);
        } catch {
            /* noop */
        }
        this.state.selection = [];
        this.state.guides = [];
        this.state.dirty = true;
        // Canvas / PropertiesPanel only re-render through the `rev` prop
        this.bump();
        this.refreshSamples();
    }

    get canUndo() {
        return this.undoStack.length > 0;
    }

    get canRedo() {
        return this.redoStack.length > 0;
    }

    get selected() {
        const id = this.state.selection[0];
        return id ? this.state.elements.find((e) => e.id === id) : null;
    }

    select(id, additive = false) {
        if (!id) {
            this.state.selection = [];
        } else if (additive && !this.state.selection.includes(id)) {
            this.state.selection.push(id);
        } else {
            this.state.selection = [id];
        }
    }

    addElement(type, x, y, extra = {}) {
        const el = createElement(type, x, y, this.state.settings);
        Object.assign(el, extra);
        this.commit();
        this.state.elements.push(el);
        this.state.selection = [el.id];
        return el;
    }

    handleDropPayload(payload, x, y) {
        if (!payload || typeof payload !== "object") {
            return;
        }
        if (payload.kind === "component") {
            this.addElement(payload.type, x - 10, y - 4);
        } else if (payload.kind === "field") {
            if (payload.ftype === "one2many" || payload.ftype === "many2many") {
                const el = this.addElement("table", x - 20, y - 6, { source: payload.path });
                el.columns = [{ field: "display_name", label: payload.string, width: 100, align: "left" }];
            } else {
                this.addElement("field", x - 10, y - 4, { field: payload.path });
            }
        }
    }

    deleteSelected() {
        if (!this.state.selection.length) {
            return;
        }
        this.commit();
        this.state.elements = this.state.elements.filter((e) => !this.state.selection.includes(e.id));
        this.state.selection = [];
        this.bump();
    }

    duplicateSelected() {
        const el = this.selected;
        if (!el) {
            return;
        }
        this.commit();
        const copy = cloneElement(el);
        this.state.elements.push(copy);
        this.state.selection = [copy.id];
    }

    nudgeSelected(dx, dy) {
        const el = this.selected;
        if (!el) {
            return;
        }
        this.commit();
        el.x = Math.round((el.x + dx) * 10) / 10;
        el.y = Math.round((el.y + dy) * 10) / 10;
    }

    applyElement(newEl) {
        const idx = this.state.elements.findIndex((e) => e.id === newEl.id);
        if (idx === -1) {
            return;
        }
        this.commit();
        this.state.elements[idx] = newEl;
    }

    bringToFront() {
        const el = this.selected;
        if (!el) {
            return;
        }
        this.commit();
        const rest = this.state.elements.filter((e) => e.id !== el.id);
        this.state.elements = [...rest, el];
    }

    sendToBack() {
        const el = this.selected;
        if (!el) {
            return;
        }
        this.commit();
        const rest = this.state.elements.filter((e) => e.id !== el.id);
        this.state.elements = [el, ...rest];
    }

    setSetting(key, value) {
        if (key === "model") {
            this.setModel(value);
        } else if (key === "paper_format") {
            const paper = PAPER_SIZES[value];
            this.state.settings.paper_format = value;
            if (paper) {
                const header = this.state.elements.find((e) => e.type === "header");
                if (header) {
                    header.w = paper.w;
                }
            }
        } else {
            this.state.settings[key] = value;
        }
        this.state.dirty = true;
        this.bump();
    }

    /**
     * Switch the model the design is bound to. Like every other design change
     * it is only persisted on Save: the field tree and the live samples follow
     * ``settings.model`` meanwhile.
     */
    setModel(model) {
        if (!model) {
            return;
        }
        const changed = model !== this.state.settings.model;
        this.state.settings.model = model;
        this.state.dirty = true;
        if (changed) {
            this.onModelChanged();
        }
    }

    onModelChanged() {
        this.state.modelRev = (this.state.modelRev || 0) + 1;
        this.state.samples = {};
        // both belong to the previous model
        this.state.replacesReportId = false;
        this.state.settings.preview_res_id = false;
        this.loadReplaceable();
        this.searchPreviewRecords("");
        this.refreshFieldOptions();
        this.refreshSamples(true);
    }

    resetZoom() {
        this.setZoom(1);
    }

    setZoom(zoom) {
        this.state.zoom = Math.min(2, Math.max(0.4, Math.round(zoom * 20) / 20));
        this.bump();
    }

    blankDesign() {
        this._applyDesign(_t("Blank report"), () => {
            this.state.elements = [];
            this.state.selection = [];
            this.bump();
        });
    }

    async loadUserTemplate(tpl) {
        try {
            const data = await this.orm.call("report.designer.report", "get_designer_data", [[tpl.id]]);
            this.loadTemplate({
                name: tpl.name,
                design: data.design,
                model: data.model_model,
                paper_format: data.paper_format,
            });
        } catch (e) {
            this.notification.add(_t("Could not load template: %s", e.message || e), { type: "danger" });
        }
    }

    /** Built-in templates, those for the report's current model first. */
    get builtinTemplates() {
        const model = this.state.settings.model;
        return [...this.state.builtin].sort(
            (a, b) => Number(b.model === model) - Number(a.model === model)
        );
    }

    loadTemplate(tpl) {
        const design = parseDesign(tpl.design);
        this._applyDesign(tpl.name, () => {
            const previousModel = this.state.settings.model;
            if (tpl.model) {
                design.settings.model = tpl.model;
            }
            // keep the record previewed when the model stays the same
            design.settings.preview_res_id =
                design.settings.model === previousModel ? this.state.settings.preview_res_id || false : false;
            if (tpl.paper_format) {
                design.settings.paper_format = tpl.paper_format;
            }
            this.state.elements = design.elements;
            this.state.settings = design.settings;
            this.state.selection = [];
            this.bump();
            if (design.settings.model !== previousModel) {
                this.onModelChanged();
            } else {
                this.refreshFieldOptions();
                this.refreshSamples(true);
            }
        });
    }

    _applyDesign(name, apply) {
        const run = () => {
            this.commit();
            apply();
            this.state.dirty = true;
            this.notification.add(_t('Loaded "%s" into the designer.', name), { type: "info" });
        };
        if (this.state.dirty && this.state.elements.length) {
            this.dialog.add(ConfirmationDialog, {
                title: _t("Replace current design?"),
                body: _t('Loading "%s" will replace the design currently open in the designer.', name),
                confirmLabel: _t("Load"),
                confirm: run,
                cancel: () => {},
            });
        } else {
            run();
        }
    }

    async loadReplaceable() {
        try {
            this.state.replaceable = await this.orm.call("report.designer.report", "get_replaceable_reports", [
                [this.reportId],
                this.state.settings.model,
            ]);
        } catch {
            this.state.replaceable = [];
        }
        this.bump();
    }

    setReplaces(value) {
        this.state.replacesReportId = value ? parseInt(value) : false;
        this.state.dirty = true;
        this.bump();
    }

    async searchPreviewRecords(term) {
        const model = this.state.settings.model;
        try {
            const found = await this.orm.call(model, "name_search", [], { name: term || "", limit: 30 });
            if (model === this.state.settings.model) {
                this.state.previewOptions = found || [];
            }
        } catch {
            this.state.previewOptions = [];
        }
        this.bump();
    }

    setPreviewRecord(value) {
        this.state.settings.preview_res_id = value ? parseInt(value) : false;
        this.state.dirty = true;
        this.bump();
        this.refreshSamples(true);
    }

    get previewRecordOptions() {
        // the record the canvas shows stays selectable even when not in the search result
        const options = [...this.state.previewOptions];
        const current = this.state.samples.doc_id;
        if (current && !options.some(([id]) => id === current)) {
            options.unshift([current, this.state.samples.doc]);
        }
        return options;
    }

    exportDesign() {
        const settings = { ...this.state.settings };
        delete settings.preview_res_id;
        const payload = {
            format: "odoo-report-designer",
            version: 1,
            name: this.state.name,
            model: settings.model,
            paper_format: settings.paper_format,
            design: { version: 1, settings, elements: this.state.elements },
        };
        const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = `${(this.state.name || "report").replace(/[\\/:*?"<>|]+/g, "_")}.json`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 30_000);
    }

    pickImportFile() {
        const input = document.createElement("input");
        input.type = "file";
        input.accept = ".json,application/json";
        input.onchange = () => input.files[0] && this.importDesign(input.files[0]);
        input.click();
    }

    async importDesign(file) {
        let payload;
        try {
            payload = JSON.parse(await file.text());
        } catch {
            payload = null;
        }
        const design = payload && (payload.design || (payload.elements ? payload : null));
        if (!design || !Array.isArray(design.elements)) {
            this.notification.add(_t("This file is not a Report Designer export."), { type: "danger" });
            return;
        }
        const model = payload.model || (design.settings && design.settings.model);
        if (model && !this.state.models.some((m) => m.model === model)) {
            this.notification.add(_t("Model %s is not installed in this database.", model), { type: "danger" });
            return;
        }
        this.loadTemplate({
            name: payload.name || file.name,
            design: JSON.stringify(design),
            model,
            paper_format: payload.paper_format,
        });
    }

    openHistory() {
        this.dialog.add(HistoryDialog, {
            load: () => this.orm.call("report.designer.report", "get_versions", [[this.reportId]]),
            restore: async (version) => {
                const data = await this.orm.call("report.designer.report", "get_version", [
                    [this.reportId],
                    version.id,
                ]);
                this.loadTemplate({
                    name: _t("version of %s", version.date),
                    design: data.design,
                    model: data.model,
                    paper_format: data.paper_format,
                });
            },
        });
    }

    onKeydown(ev) {
        const t = ev.target;
        if (
            t &&
            (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)
        ) {
            return;
        }
        const mod = ev.ctrlKey || ev.metaKey;
        if (mod && ev.key.toLowerCase() === "z" && !ev.shiftKey) {
            ev.preventDefault();
            this.undo();
        } else if ((mod && ev.key.toLowerCase() === "z" && ev.shiftKey) || (mod && ev.key.toLowerCase() === "y")) {
            ev.preventDefault();
            this.redo();
        } else if (mod && ev.key.toLowerCase() === "s") {
            ev.preventDefault();
            this.save();
        } else if (mod && ev.key.toLowerCase() === "d") {
            ev.preventDefault();
            this.duplicateSelected();
        } else if (ev.key === "Delete" || ev.key === "Backspace") {
            if (this.state.selection.length) {
                ev.preventDefault();
                this.deleteSelected();
            }
        } else if (ev.key === "Escape") {
            this.state.selection = [];
        } else if (ev.key === "ArrowLeft") {
            ev.preventDefault();
            this.nudgeSelected(ev.shiftKey ? -10 : -1, 0);
        } else if (ev.key === "ArrowRight") {
            ev.preventDefault();
            this.nudgeSelected(ev.shiftKey ? 10 : 1, 0);
        } else if (ev.key === "ArrowUp") {
            ev.preventDefault();
            this.nudgeSelected(0, ev.shiftKey ? -10 : -1);
        } else if (ev.key === "ArrowDown") {
            ev.preventDefault();
            this.nudgeSelected(0, ev.shiftKey ? 10 : 1);
        }
    }

    /** `target[attr]` as the canvas shows it (state.canvasLang). */
    textFor(target, attr = "content") {
        return translatedText(target, attr, this.state.canvasLang);
    }

    setCanvasLang(lang) {
        this.state.canvasLang = lang || "";
        this.bump();
    }

    get paper() {
        return pageMm(this.state.settings);
    }
}

registry.category("actions").add("ow_report_designer.designer_action", DesignerRoot);
