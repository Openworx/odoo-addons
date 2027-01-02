import { Component, onMounted, onWillUnmount, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

const BUSY_STATES = ["queued", "processing"];
const FAST_DELAY = 2000;
const SLOW_DELAY = 10000;
const FAST_CHECKS = 30;

/**
 * Shown in the "being digitized" banner, so it only exists while the document
 * is being processed. Reloads the form as soon as processing is done.
 */
export class OwOcrStatus extends Component {
    static template = "ow_invoice_ocr.OcrStatus";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.state = useState({ result: false });
        this.checks = 0;
        onMounted(() => this.schedule());
        onWillUnmount(() => {
            this.stopped = true;
            browser.clearTimeout(this.timer);
        });
    }

    schedule() {
        if (this.stopped) {
            return;
        }
        const delay = this.checks < FAST_CHECKS ? FAST_DELAY : SLOW_DELAY;
        this.timer = browser.setTimeout(async () => {
            this.checks++;
            try {
                await this.check();
            } catch {
                // Connection lost for a moment: the next check tries again.
            }
            this.schedule();
        }, delay);
    }

    async check() {
        const record = this.props.record;
        if (!record.resId || document.hidden) {
            return;
        }
        const [data] = await this.orm.silent.read(
            record.resModel,
            [record.resId],
            ["ow_ocr_state"]
        );
        const isCurrent = () => !this.stopped && this.props.record === record;
        if (!data || !isCurrent()) {
            return;
        }
        if (BUSY_STATES.includes(data.ow_ocr_state)) {
            return;
        }
        this.state.result = data.ow_ocr_state === "failed" ? "failed" : "done";
        // Reloading drops unsaved input; leave that decision to the user.
        if (!(await record.isDirty()) && isCurrent()) {
            await record.model.load();
        }
    }
}

registry.category("view_widgets").add("ow_ocr_status", { component: OwOcrStatus });
