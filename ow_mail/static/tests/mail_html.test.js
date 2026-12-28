import { describe, expect, test } from "@odoo/hoot";
import {
    BLANK_PIXEL,
    messageCsp,
    remoteAllowed,
    sanitizeComposeHtml,
    stripRemote,
} from "@ow_mail/utils/mail_html";

describe.current.tags("headless");

const parse = (html) => new DOMParser().parseFromString(html, "text/html").body;
const HOST = "t.example";

/** Spellings of a remote load that have to be gone from a blocked quote. */
const REMOTE = [
    `<img src="https://${HOST}/p">`,
    `<img src="//${HOST}/p">`,
    `<img src="http:\\\\${HOST}/p">`,
    `<img src="/\\${HOST}/p">`,
    `<img src="ht\ntps://${HOST}/p">`,
    `<img srcset="https://${HOST}/p 1x">`,
    `<picture><source srcset="https://${HOST}/p"><img></picture>`,
    `<table background="https://${HOST}/p"><tr><td>x</td></tr></table>`,
    `<svg><image xlink:href="https://${HOST}/p"/></svg>`,
    `<video poster="https://${HOST}/p" src="https://${HOST}/v"></video>`,
    `<p style="background:url(https://${HOST}/p)">x</p>`,
    `<p style="background:u\\72l(https://${HOST}/p)">x</p>`,
    `<p style="background-image:image-set('https://${HOST}/p' 1x)">x</p>`,
    `<p style="background:var(--x, url(https://${HOST}/p))">x</p>`,
    `<p style="--x:url(https://${HOST}/p);background:var(--x)">x</p>`,
    `<p style="background:url(cid:a),url(https://${HOST}/p)">x</p>`,
    `<ul style="list-style-image:url('//${HOST}/p')"><li>x</li></ul>`,
    `<style>@import "https://${HOST}/p";</style><p>x</p>`,
    `<link rel="stylesheet" href="https://${HOST}/p">`,
];

test("a blocked quote cannot load anything remote", () => {
    for (const html of REMOTE) {
        const out = sanitizeComposeHtml(html, { blockRemote: true });
        expect(out.includes(HOST)).toBe(false, { message: html });
    }
});

test("a blocked quote cannot call other Odoo routes", () => {
    for (const path of ["/web/session/logout", "/web/image/../session/logout",
                        "/web/image/%2e%2e/session/logout", "/ow_mail/inline/../x"]) {
        const out = sanitizeComposeHtml(`<img src="${path}">`, { blockRemote: true });
        expect(parse(out).querySelector("img").getAttribute("src")).toBe(BLANK_PIXEL);
    }
});

test("a blocked quote keeps local images and links", () => {
    for (const src of ["/ow_mail/inline/1/2/logo@x", "/web/image/5", BLANK_PIXEL]) {
        const out = sanitizeComposeHtml(
            `<img src="${src}" style="width: 50%;"><p style="background-image:url('${src}')">x</p>`,
            { blockRemote: true });
        const body = parse(out);
        expect(body.querySelector("img").getAttribute("src")).toBe(src);
        expect(body.querySelector("img").style.width).toBe("50%");
        expect(body.querySelector("p").style.backgroundImage).toInclude(src);
    }
    const link = '<a href="https://example.com/a">x</a>';
    expect(sanitizeComposeHtml(link, { blockRemote: true })).toBe(link);
});

test("remote images stay when they are allowed", () => {
    const out = sanitizeComposeHtml(`<img src="https://${HOST}/p">`);
    expect(out).toBe(`<img src="https://${HOST}/p">`);
});

test("a quote cannot draw over or restyle Odoo", () => {
    const body = parse(sanitizeComposeHtml(`
        <style>body { display: none }</style>
        <div id="wrap" class="position-fixed top-0" role="dialog" data-bs-toggle="modal"
             style="position:fixed;inset:0;z-index:9999;transform:scale(9);color:red;
                    --p:fixed;p\\osition:absolute;animation:x 1s">
            <form action="/x"><input type="password"><textarea>t</textarea><button>Log in</button></form>
        </div>`));
    expect(body.querySelectorAll(
        "style, form, input, textarea, button, [class], [id], [role], [data-bs-toggle]"
    ).length).toBe(0);
    expect(body.querySelector("div").getAttribute("style")).toBe("color: red;");
});

test("a quote cannot run script", () => {
    for (const html of [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        '<a href="javascript:alert(1)">x</a>',
        '<a href="java&#9;script:alert(1)">x</a>',
        '<svg></p><style><a id="</style><img src=1 onerror=alert(1)>">',
        '<math><mtext><table><mglyph><style><!--</style><img title="--&gt;&lt;img src=1 onerror=alert(1)&gt;">',
        '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
    ]) {
        const body = parse(sanitizeComposeHtml(html));
        const bad = [...body.querySelectorAll("*")].filter((el) =>
            ["SCRIPT", "IFRAME", "STYLE", "SVG", "MATH"].includes(el.tagName.toUpperCase()) ||
            [...el.attributes].some((a) => a.name.startsWith("on") || /script:/i.test(a.value)));
        expect(bad.length).toBe(0, { message: html });
    }
});

test("ordinary formatting survives", () => {
    const html = '<table style="border-collapse: collapse; width: 100%;" cellpadding="4">' +
        '<tbody><tr><td style="padding: 4px; border: 1px solid red; text-align: center;">' +
        '<font color="#ff0000" size="4">a</font><b>b</b></td></tr></tbody></table>' +
        '<blockquote style="border-left: 2px solid rgb(204, 204, 204); padding-left: 10px;">q</blockquote>';
    // Compared as nodes: DOMPurify versions differ in attribute order.
    expect(parse(sanitizeComposeHtml(html)).isEqualNode(parse(html))).toBe(true);
});

test("without DOMPurify the mail is shown as text", () => {
    const original = window.DOMPurify;
    window.DOMPurify = undefined;
    try {
        expect(parse(sanitizeComposeHtml("<img src=x onerror=alert(1)>"))
            .querySelector("img")).toBe(null);
    } finally {
        window.DOMPurify = original;
    }
});

test("content security policy of the reading view", () => {
    const blocked = messageCsp(false);
    expect(blocked).toInclude("default-src 'none'");
    expect(blocked).toInclude("/ow_mail/inline/");
    expect(blocked).not.toInclude("*");
    expect(messageCsp(true)).toInclude("img-src * data:");
    expect(messageCsp(true)).not.toInclude("script-src");
});

test("remote content is allowed per message", () => {
    expect(remoteAllowed({})).toBe(false);
    expect(remoteAllowed(null)).toBe(false);
    expect(remoteAllowed({ trusted: true })).toBe(true);
    expect(remoteAllowed({ show_remote: true })).toBe(true);
});

test("blocked images become blank, links stay", () => {
    const body = parse(stripRemote(
        `<a href="https://${HOST}/l">x</a><img src="http:\\\\${HOST}/p" srcset="//${HOST}/p 2x">`));
    expect(body.querySelector("a").getAttribute("href")).toBe(`https://${HOST}/l`);
    expect(body.querySelector("img").getAttribute("src")).toBe(BLANK_PIXEL);
    expect(body.querySelector("img").hasAttribute("srcset")).toBe(false);
});

test("styles at the start of a mail are kept", () => {
    const html = "<style>p { color: red }</style><p>x</p>";
    expect(stripRemote(html)).toBe(html);
});
