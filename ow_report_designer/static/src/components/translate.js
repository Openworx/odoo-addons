/**
 * Report Designer — per-language texts, modelled on Odoo's own translatable
 * fields: a language-code button in the corner of the input opens a dialog
 * with one value per installed language. Translations live in the design
 * JSON next to the default text: `target.translations = { nl_NL: "...", ... }`.
 */
import { Component } from "@odoo/owl";
import { user } from "@web/core/user";
import { _t } from "@web/core/l10n/translation";
import { TranslateDialog } from "./dialogs";

/** The text of `target[attr]` in `lang`: exact, same language, else default. */
export function translatedText(target, attr, lang) {
    const fallback = (target && target[attr]) || "";
    const translations = target && target.translations;
    if (!lang || !translations || typeof translations !== "object") {
        return fallback;
    }
    if (translations[lang]) {
        return translations[lang];
    }
    const prefix = lang.split("_")[0] + "_";
    const code = Object.keys(translations)
        .sort()
        .find((c) => c.startsWith(prefix) && translations[c]);
    return code ? translations[code] : fallback;
}

export class TranslateButton extends Component {
    static template = "ow_report_designer.TranslateButton";
    static props = {
        designer: Object,
        target: Object,
        attr: String,
        title: { type: String, optional: true },
        multiline: { type: Boolean, optional: true },
    };

    get visible() {
        return this.props.designer.state.languages.length > 1;
    }

    get lang() {
        try {
            return new Intl.Locale(user.lang.replace("_", "-")).language.toUpperCase();
        } catch {
            return "EN";
        }
    }

    get count() {
        const translations = this.props.target.translations || {};
        return Object.values(translations).filter((v) => v).length;
    }

    get tooltip() {
        return this.count
            ? _t("Translations (%s languages)", this.count)
            : _t("Translate this text per language");
    }

    onClick() {
        const { designer, target, attr, multiline } = this.props;
        designer.dialog.add(TranslateDialog, {
            title: this.props.title || _t("Translate"),
            languages: designer.state.languages,
            defaultValue: target[attr] || "",
            translations: { ...(target.translations || {}) },
            multiline: Boolean(multiline),
            onSave: (defaultValue, translations) => {
                designer.commit();
                target[attr] = defaultValue;
                if (Object.keys(translations).length) {
                    target.translations = translations;
                } else {
                    delete target.translations;
                }
                designer.state.dirty = true;
                designer.bump();
            },
        });
    }
}
