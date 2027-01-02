import { expect, test } from "@odoo/hoot";
import { advanceTime, animationFrame } from "@odoo/hoot-mock";
import { defineMailModels } from "@mail/../tests/mail_test_helpers";
import {
    MockServer,
    contains,
    defineModels,
    fields,
    models,
    mountView,
    onRpc,
} from "@web/../tests/web_test_helpers";

class Bill extends models.Model {
    name = fields.Char();
    ow_ocr_state = fields.Char();
    _records = [{ id: 1, name: "empty", ow_ocr_state: "queued" }];
}
defineMailModels();
defineModels([Bill]);

const mountBill = () =>
    mountView({
        type: "form",
        resModel: "bill",
        resId: 1,
        arch: `<form>
            <field name="ow_ocr_state" invisible="1"/>
            <div class="busy" invisible="ow_ocr_state not in ('queued', 'processing')">
                <widget name="ow_ocr_status"/>
            </div>
            <div class="failed" invisible="ow_ocr_state != 'failed'">failed</div>
            <field name="name"/>
        </form>`,
    });

const finish = (state = "done") => {
    MockServer.env["bill"].write([1], { name: "filled", ow_ocr_state: state });
};

const tick = async (ms = 2000) => {
    await advanceTime(ms);
    await animationFrame();
    await animationFrame();
};

test("form reloads once the document is done and then stops polling", async () => {
    onRpc("bill", "read", () => {
        expect.step("check");
    });
    await mountBill();
    await tick();
    expect.verifySteps(["check"]);
    expect(".o_field_widget[name=name] input").toHaveValue("empty");
    finish();
    await tick();
    expect.verifySteps(["check"]);
    expect(".o_field_widget[name=name] input").toHaveValue("filled");
    expect(".busy").toHaveCount(0);
    await tick(20000);
    expect.verifySteps([]);
});

test("unsaved input is kept", async () => {
    await mountBill();
    await contains(".o_field_widget[name=name] input").edit("own input");
    finish();
    await tick();
    expect(".o_field_widget[name=name] input").toHaveValue("own input");
    expect(".busy").toHaveText(/has been digitized. Click Refresh/);
});

test("a failure shows up by itself", async () => {
    await mountBill();
    finish("failed");
    await tick();
    expect(".busy").toHaveCount(0);
    expect(".failed").toHaveCount(1);
});

test("a failure is not reported as success when there is unsaved input", async () => {
    await mountBill();
    await contains(".o_field_widget[name=name] input").edit("own input");
    finish("failed");
    await tick();
    expect(".o_field_widget[name=name] input").toHaveValue("own input");
    expect(".busy").toHaveText(/Digitization failed/);
});

test("a failed check is retried", async () => {
    let offline = true;
    onRpc("bill", "read", () => {
        if (offline) {
            throw new Error("offline");
        }
    });
    await mountBill();
    finish();
    await tick();
    expect(".busy").toHaveCount(1);
    offline = false;
    await tick();
    expect(".busy").toHaveCount(0);
});
