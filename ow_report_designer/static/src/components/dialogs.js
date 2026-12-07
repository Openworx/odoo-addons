/**
 * Report Designer — dialogs: save as template, translations, version history.
 */
import { Component, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";

export class SaveAsTemplateDialog extends Component {
    static template = "ow_report_designer.SaveAsTemplateDialog";
    static components = { Dialog };
    static props = {
        close: Function,
        initialName: { type: String, optional: true },
        onConfirm: Function,
    };

    setup() {
        this.state = useState({
            name: this.props.initialName || "Report Template",
            description: "",
            busy: false,
        });
    }

    async confirm() {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            await this.props.onConfirm(this.state.name.trim() || "Report Template", this.state.description.trim());
            this.props.close();
        } catch (e) {
            this.state.busy = false;
            throw e;
        }
    }
}

/**
 * Per-language values of one design text (see translate.js). The first row is
 * the default text, printed for every language without its own translation.
 */
export class TranslateDialog extends Component {
    static template = "ow_report_designer.TranslateDialog";
    static components = { Dialog };
    static props = {
        close: Function,
        title: String,
        languages: Array,
        defaultValue: String,
        translations: Object,
        multiline: { type: Boolean, optional: true },
        onSave: Function,
    };

    setup() {
        this.state = useState({
            defaultValue: this.props.defaultValue,
            values: Object.fromEntries(
                this.props.languages.map(([code]) => [code, this.props.translations[code] || ""])
            ),
        });
    }

    setValue(code, value) {
        this.state.values[code] = value;
    }

    save() {
        const translations = {};
        for (const [code, value] of Object.entries(this.state.values)) {
            if (value && value.trim()) {
                translations[code] = value;
            }
        }
        this.props.onSave(this.state.defaultValue, translations);
        this.props.close();
    }
}

/** Saved versions of the report (one per Save), newest first. */
export class HistoryDialog extends Component {
    static template = "ow_report_designer.HistoryDialog";
    static components = { Dialog };
    static props = {
        close: Function,
        load: Function,
        restore: Function,
    };

    setup() {
        this.state = useState({ versions: null });
        this.props.load().then((versions) => {
            this.state.versions = versions || [];
        });
    }

    formatDate(value) {
        // server UTC "YYYY-MM-DD HH:MM:SS" -> local time
        const date = new Date(value.replace(" ", "T") + "Z");
        return isNaN(date) ? value : date.toLocaleString();
    }

    async restore(version) {
        await this.props.restore({ ...version, date: this.formatDate(version.date) });
        this.props.close();
    }
}
