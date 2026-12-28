/** @odoo-module **/

/**
 * Handling of untrusted mail HTML in the browser.
 *
 * Mail bodies are shown in two very different places:
 *
 * - The reading view and the print view put them in a sandboxed iframe. There
 *   `messageCsp` makes the *browser* refuse remote content, however it is
 *   spelled. `stripRemote` runs first, and both are needed: Firefox fetches
 *   `srcset` images ahead of parsing, before a `<meta>` policy applies.
 * - The composer inserts the quoted message straight into the Odoo page, where
 *   neither a sandbox nor a CSP applies. `sanitizeComposeHtml` therefore works
 *   with allowlists, and drops everything it does not know.
 */

export const BLANK_PIXEL = "data:image/gif;base64,R0lGODlhAQABAAAAACw=";
const XLINK_NS = "http://www.w3.org/1999/xlink";
const URL_ATTRS = ["src", "srcset", "href", "poster", "background",
                   "data", "action", "formaction", "ping"];
const CSS_URL_REMOTE_RX = /url\s*\(\s*(["']?)\s*(?:https?:)?\/\/[^"')]*\1\s*\)/gi;
const CSS_IMPORT_REMOTE_RX = /@import\s+(?:url\()?\s*["']?(?:https?:)?\/\/[^"');]*["']?\)?\s*;?/gi;

/** Same-origin paths a message may load images from: its own inline parts
 *  and Odoo images. Nothing else, or a mail could call any GET route. */
const LOCAL_PATHS = ["/ow_mail/inline/", "/web/image/"];

/** Parse like the browser does when it loads `value`; null if it cannot. */
function _parseUrl(value) {
    try {
        return new URL(value, window.location.href);
    } catch {
        return null;
    }
}

/**
 * Whether loading `value` would contact another host. Parsed by the browser's
 * own URL parser, so spellings such as `http:\\host` or `/\host` count too.
 */
function _isRemote(value) {
    const url = _parseUrl(value);
    return Boolean(url) && /^(?:https?|ftp|wss?):$/.test(url.protocol) &&
        url.origin !== window.location.origin;
}

/** Whether `value` is an embedded image or one of `LOCAL_PATHS`. */
function _isLocalImage(value) {
    const url = _parseUrl(value);
    if (!url) return false;
    if (url.protocol === "data:") return /^data:image\//i.test(url.href);
    return url.origin === window.location.origin &&
        (url.pathname === "/web/image" ||
         LOCAL_PATHS.some((path) => url.pathname.startsWith(path)));
}

/**
 * Content-Security-Policy for a document that shows mail HTML.
 *
 * Decides in the browser, so it also holds for spellings that no detection
 * recognises. Scripts, frames, plugins and forms are never allowed.
 *
 * @param {boolean} allowRemote - The reader allowed remote content.
 * @returns {string} A `<meta>` tag; put it before anything that can load.
 */
export function messageCsp(allowRemote) {
    const origin = window.location.origin;
    const local = ["/web/image", ...LOCAL_PATHS].map((p) => origin + p).join(" ");
    const media = allowRemote ? "* data:" : `${local} data:`;
    const policy = [
        "default-src 'none'",
        `img-src ${media}`,
        `media-src ${media}`,
        `font-src ${allowRemote ? "* data:" : "data:"}`,
        `style-src 'unsafe-inline'${allowRemote ? " *" : ""}`,
        "form-action 'none'",
        "base-uri 'none'",
    ].join("; ");
    return `<meta http-equiv="Content-Security-Policy" content="${policy}"/>`;
}

/**
 * Whether remote content of this message may load: the sender is trusted, or
 * the reader chose "Show Once" for this very message (`show_remote`, set on
 * the message object, so it is gone when the message is opened again).
 *
 * @param {object} msg
 * @returns {boolean}
 */
export function remoteAllowed(msg) {
    return Boolean(msg && (msg.trusted || msg.show_remote));
}

/**
 * Remove remote `@import` rules and blank remote `url()` values.
 *
 * @param {string} css - Inline style value or `<style>` content.
 * @returns {string}
 */
function _stripRemoteCss(css) {
    return css
        .replace(CSS_IMPORT_REMOTE_RX, "")
        .replace(CSS_URL_REMOTE_RX, `url("${BLANK_PIXEL}")`);
}

/**
 * Replace references to remote content with a blank pixel.
 *
 * First of two layers, see the top of this file: catches what a browser may
 * fetch before the CSP from `messageCsp` applies, and keeps blocked images from
 * showing as broken ones. Parsed with `DOMParser`, not regex, so attribute
 * boundaries are always respected.
 *
 * @param {string} html - Message body.
 * @returns {string}
 */
export function stripRemote(html) {
    const doc = new DOMParser().parseFromString(html, "text/html");
    for (const el of doc.querySelectorAll("*")) {
        const tag = el.tagName.toLowerCase();
        for (const attr of URL_ATTRS) {
            // A hyperlink only fetches when the user clicks it — that is
            // navigation, not remote *content*.
            if (attr === "href" && tag === "a") continue;
            const val = el.getAttribute(attr);
            if (!val) continue;
            if (attr === "srcset") {
                if (val.split(/[\s,]+/).some(_isRemote)) el.removeAttribute(attr);
            } else if (_isRemote(val)) {
                el.setAttribute(attr, BLANK_PIXEL);
            }
        }
        const xlink = el.getAttributeNS(XLINK_NS, "href");
        if (xlink && tag !== "a" && _isRemote(xlink)) {
            el.setAttributeNS(XLINK_NS, "href", BLANK_PIXEL);
        }
        const style = el.getAttribute("style");
        if (style) {
            const scrubbed = _stripRemoteCss(style);
            if (scrubbed !== style) el.setAttribute("style", scrubbed);
        }
        if (tag === "style") {
            el.textContent = _stripRemoteCss(el.textContent || "");
        }
    }
    // The parser moves a leading <style> to the head; it is part of the mail.
    return doc.head.innerHTML + doc.body.innerHTML;
}

// ---------------------------------------------------------------------------
// Composer
// ---------------------------------------------------------------------------

const COMPOSE_TAGS = [
    "a", "abbr", "address", "article", "aside", "b", "bdi", "bdo", "big",
    "blockquote", "br", "caption", "center", "cite", "code", "col", "colgroup",
    "dd", "del", "dfn", "div", "dl", "dt", "em", "figcaption", "figure", "font",
    "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "i", "img",
    "ins", "kbd", "li", "main", "mark", "ol", "p", "pre", "q", "s", "samp",
    "section", "small", "span", "strike", "strong", "sub", "sup", "table",
    "tbody", "td", "tfoot", "th", "thead", "time", "tr", "tt", "u", "ul", "var",
    "wbr",
];

/** No `class` or `id`: Odoo's own CSS and JS would act on them, and a class
 *  such as `position-fixed` does the same harm as the style property. */
const COMPOSE_ATTRS = [
    "align", "alt", "background", "bgcolor", "border", "cellpadding",
    "cellspacing", "color", "colspan", "dir", "face", "height", "href",
    "hspace", "lang", "nowrap", "rel", "rowspan", "size", "src", "start",
    "style", "target", "title", "type", "valign", "vspace", "width",
];

/** Formatting only: nothing that moves an element out of the text flow. */
const COMPOSE_CSS_RX = new RegExp("^(?:" + [
    "color", "direction", "unicode-bidi", "opacity", "display", "float", "clear",
    "vertical-align", "line-height", "letter-spacing", "white-space.*", "word-.*",
    "tab-size", "hyphens", "quotes", "text-.*", "font.*", "background.*",
    "margin.*", "padding.*", "border.*", "outline.*", "box-sizing", "box-shadow",
    "(?:min-|max-)?(?:width|height|inline-size|block-size)", "object-fit",
    "object-position", "overflow.*", "list-style.*", "table-layout",
    "caption-side", "empty-cells", "page-break-.*", "break-.*", "orphans",
    "widows", "flex.*", "order", "align-.*", "justify-.*", "place-.*", "gap",
    "row-gap", "column-gap",
].join("|") + ")$");

const CSS_LOADS_RX = /(?:url|image|image-set|cross-fade|src)\(/i;
const CSS_QUOTED_URL_RX = /url\("([^"\\]*)"\)/gi;

/** Whether a serialised CSS value can only load local images. */
function _isLocalCss(value) {
    // Empty: a shorthand with var(), whose real value is not visible here.
    // var()/env() may carry a fallback, a backslash may hide a function name.
    if (!value || /\\|(?:var|env|attr)\(/i.test(value)) return false;
    return !CSS_LOADS_RX.test(value.replace(CSS_QUOTED_URL_RX,
        (match, url) => (_isLocalImage(url) ? "" : match)));
}

/** Reduce an inline style to formatting, read through the browser's parser. */
function _cleanStyle(el, blockRemote) {
    const style = el.style;
    for (const prop of [...style]) {
        if (!COMPOSE_CSS_RX.test(prop) ||
                (blockRemote && !_isLocalCss(style.getPropertyValue(prop)))) {
            style.removeProperty(prop);
        }
    }
    const css = style.cssText;
    if (css) el.setAttribute("style", css);
    else el.removeAttribute("style");
}

/**
 * Make HTML safe to insert into the compose body.
 *
 * The composer is a `contenteditable` in the Odoo page itself. Mail HTML that
 * lands there runs in the reader's session, its CSS applies to all of Odoo and
 * its images load at once. So: DOMPurify (shipped with Odoo) with a tag and
 * attribute allowlist, no `<style>`, `class` or `id`, and inline styles
 * reduced to formatting — a mail must not be able to draw over the interface.
 *
 * @param {string} html
 * @param {object} [options]
 * @param {boolean} [options.blockRemote=false] - Also blank everything that
 *   would load from elsewhere. Use it when quoting a message whose remote
 *   content the reader did not allow.
 * @returns {string}
 */
export function sanitizeComposeHtml(html, { blockRemote = false } = {}) {
    if (!html) return "";
    if (!window.DOMPurify || !window.DOMPurify.isSupported) {
        // Never fall back to the raw HTML: show it as text instead.
        const pre = document.createElement("pre");
        pre.textContent = String(html);
        return pre.outerHTML;
    }
    const body = window.DOMPurify.sanitize(String(html), {
        ALLOWED_TAGS: COMPOSE_TAGS,
        ALLOWED_ATTR: COMPOSE_ATTRS,
        ALLOW_DATA_ATTR: false,
        ALLOW_ARIA_ATTR: false,
        RETURN_DOM: true,
    });
    for (const el of body.querySelectorAll("*")) {
        if (el.hasAttribute("style")) _cleanStyle(el, blockRemote);
        if (!blockRemote) continue;
        const src = el.getAttribute("src");
        if (src && !_isLocalImage(src)) el.setAttribute("src", BLANK_PIXEL);
        const background = el.getAttribute("background");
        if (background && !_isLocalImage(background)) el.removeAttribute("background");
    }
    return body.innerHTML;
}
