/**
 * Report Designer — MODEL FIELDS panel: searchable, expandable field tree.
 * Fields are draggable onto the canvas (single fields → field element,
 * x-many relations → table element).
 */
import { Component, useState, onMounted, onWillDestroy, onWillUpdateProps } from "@odoo/owl";
import { FIELD_TYPE_ICONS } from "../core/element_types";

export class FieldTree extends Component {
    static template = "ow_report_designer.FieldTree";
    static props = { designer: Object, modelRev: { type: Number, optional: true } };

    setup() {
        this._debounce = null;
        this.state = useState({
            sections: [],
            search: "",
            expanded: {},
            children: {},
            loading: false,
        });
        this.icons = FIELD_TYPE_ICONS;
        // the designer loads the report after mounting: until then the model is
        // the default one, and load() bumps modelRev once the real one is known
        onMounted(() => {
            if (!this.designer.state.loading) {
                this.fetch();
            }
        });
        onWillUpdateProps((nextProps) => {
            if (nextProps.modelRev !== this.props.modelRev) {
                this.state.expanded = {};
                this.state.children = {};
                this.fetch();
            }
        });
        onWillDestroy(() => clearTimeout(this._debounce));
    }

    get designer() {
        return this.props.designer;
    }

    async fetch() {
        const request = (this._request = (this._request || 0) + 1);
        this.state.loading = true;
        try {
            const tree = await this.designer.orm.call("report.designer.report", "get_model_field_tree", [
                [this.designer.reportId],
                null,
                this.state.search || "",
                this.designer.state.settings.model,
            ]);
            // an answer for an older model or search must not overwrite a newer one
            if (request === this._request) {
                this.state.sections = tree.sections;
            }
        } finally {
            if (request === this._request) {
                this.state.loading = false;
            }
        }
    }

    onSearchInput(ev) {
        clearTimeout(this._debounce);
        const value = ev.target.value;
        this._debounce = setTimeout(() => {
            this.state.search = value.trim();
            this.fetch();
        }, 250);
    }

    async toggle(field) {
        const path = field.path;
        if (this.state.expanded[path]) {
            delete this.state.expanded[path];
            return;
        }
        this.state.expanded[path] = true;
        if (!this.state.children[path]) {
            const tree = await this.designer.orm.call("report.designer.report", "get_model_field_tree", [
                [this.designer.reportId],
                path,
                "",
                this.designer.state.settings.model,
            ]);
            this.state.children[path] = tree.sections;
        }
    }

    childrenOf(path) {
        return this.state.children[path] || [];
    }

    onDragStart(ev, field) {
        const payload = {
            kind: "field",
            path: field.path,
            ftype: field.type,
            string: field.string,
        };
        ev.dataTransfer.setData("text/plain", JSON.stringify(payload));
        ev.dataTransfer.effectAllowed = "copy";
    }

    onDblClick(field) {
        const paper = this.designer.paper;
        this.designer.handleDropPayload(
            { kind: "field", path: field.path, ftype: field.type, string: field.string },
            paper.w / 2,
            paper.h / 2
        );
    }
}
