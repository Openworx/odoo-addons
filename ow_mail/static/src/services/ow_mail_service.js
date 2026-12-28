/** @odoo-module **/

import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";
import { _t } from "@web/core/l10n/translation";
import { remoteAllowed, sanitizeComposeHtml } from "../utils/mail_html";
import { cookie } from "@web/core/browser/cookie";
import { reactive } from "@odoo/owl";

/**
 * Compose the stable `folder_id:uid` identity key for a message envelope.
 *
 * Message identity in ow_mail is a composite of the IMAP folder DB id and the
 * IMAP UID (an unsigned 32-bit integer assigned by the server). There is no
 * numeric ORM record id — never reintroduce one without adding a persistent
 * model first.
 *
 * @param {{folder_id: number, uid: number}} m - Envelope object with at minimum folder_id and uid.
 * @returns {string} Key in the form `"<folder_id>:<uid>"`.
 */
function msgKey(m) {
    return `${m.folder_id}:${m.uid}`;
}

function _stripRePrefix(subject) {
    return (subject || "").replace(/^(re|fwd|fw)\s*:\s*/i, "").trim();
}

function _threadRoot(m) {
    // First Message-ID in References is the conversation root
    if (m.references) {
        const first = m.references.trim().split(/\s+/)[0];
        if (first) return first;
    }
    if (m.in_reply_to) return m.in_reply_to;
    return m.message_id || msgKey(m);
}

/**
 * Group a flat array of message envelopes into conversation threads.
 *
 * Threading uses RFC 2822 `References` / `In-Reply-To` headers to identify the
 * conversation root: the first Message-ID in `References` wins, falling back to
 * `In-Reply-To`, then the message's own `Message-ID`, and finally the
 * `folder_id:uid` key as last resort (makes every orphan its own thread).
 *
 * Each returned thread object carries:
 * - `threadId` — the root Message-ID used as the grouping key
 * - `messages` — chronologically sorted member envelopes
 * - `latestDate`, `from_name`, `from_email` — taken from the newest message
 * - `has_unread`, `has_flagged`, `has_attachments` — OR across all members
 * - `subject` — Re:/Fwd: prefix stripped for display
 *
 * The threads array itself is sorted descending by `latestDate`, mirroring the
 * default sort order of the flat list.
 *
 * @param {Array<object>} messages - Flat array of envelope objects (one IMAP page).
 * @returns {Array<object>} Threads sorted newest-first.
 */
function buildThreads(messages) {
    const groups = {};
    for (const m of messages) {
        const root = _threadRoot(m);
        if (!groups[root]) {
            groups[root] = { threadId: root, messages: [], subject: _stripRePrefix(m.subject) };
        }
        groups[root].messages.push(m);
    }
    const threads = Object.values(groups);
    // Sort messages within each thread chronologically
    for (const t of threads) {
        t.messages.sort((a, b) => (a.date || "").localeCompare(b.date || ""));
        const latest = t.messages[t.messages.length - 1];
        t.latestDate = latest.date;
        t.from_name = latest.from_name;
        t.from_email = latest.from_email;
        t.has_unread = t.messages.some((m) => !m.flags_seen);
        t.has_flagged = t.messages.some((m) => m.flags_flagged);
        t.has_attachments = t.messages.some((m) => m.has_attachments);
    }
    // Sort threads by latest date (desc by default)
    threads.sort((a, b) => (b.latestDate || "").localeCompare(a.latestDate || ""));
    return threads;
}

/**
 * Central OWL service for the ow_mail client.
 *
 * Registered as `"ow_mail"` and consumed via `useService("ow_mail")`.
 * Owns the single reactive `state` object that drives the entire three-pane UI.
 * All server communication is live IMAP proxied via JSON-RPC to
 * `ow_mail/controllers/main.py` — no message bodies are persisted in the DB.
 *
 * ## Reactive state
 * Components read `useState(this.mail.state)`. Every field listed below
 * triggers OWL re-renders when mutated:
 *
 * - `accounts` — array of account objects returned by `/ow_mail/bootstrap`,
 *   each containing `id`, `name`, `email`, `special` (special-folder id map),
 *   `folders` (flat list), `unread_count`, `signature_*`.
 * - `tags` — array of `{id, name, color, imap_keyword}` tag objects.
 * - `selection` — `{accountId, folderId, tagId, filter, search}` — current
 *   view context. `folderId === null` means "All Mailboxes" cross-account view.
 * - `messages` — current page of envelope objects from `/ow_mail/messages`.
 * - `totalMessages` — total matching count (for pagination).
 * - `page`, `pageSize` — current page index (1-based) and fixed page size.
 * - `selectedKey` — `"folder_id:uid"` of the open message; `null` = none open.
 * - `selectedMessage` — full parsed message object from `/ow_mail/message`,
 *   including `html`, `text`, `attachments`, flags, headers.
 * - `composeWindows` — array of active `{id, accountId, to, cc, bcc, subject,
 *   body, ...}` draft objects. Multiple windows can coexist (floating stack).
 * - `sortBy` — envelope sort field, persisted to localStorage.
 * - `sortOrder` — `"asc"` | `"desc"`, persisted to localStorage.
 * - `threadView` — when `true`, `messages` is also grouped into `threads`;
 *   persisted to localStorage.
 * - `threads` — result of `buildThreads(messages)` when threadView is on.
 * - `threadMessages` — messages belonging to the open message's conversation.
 * - `loading` — `true` while the message list RPC is in-flight.
 * - `contacts`, `contactsLoading`, `contactsSearch`, `selectedContactId`,
 *   `contactsDetailOpen` — contacts pane state.
 * - `view` — active pane: `'mail'` | `'contacts'`.
 * - `viewport` — `'desktop'` | `'tablet'` | `'mobile'`; set by matchMedia.
 * - `sidebarOverlayOpen` — whether the mobile sidebar overlay is visible.
 *
 * ## Sequence guard
 * `_msgSeq` is incremented before every `openMessage` call. Both `openMessage`
 * and `loadThread` capture `_msgSeq` at call time and compare it after each
 * `await`; if the value changed (user clicked another mail) the response is
 * silently discarded, preventing a stale body from clobbering the current view.
 *
 * ## Bus subscriptions
 * - `ow_mail/new_mail` — shows a notification + browser Notification API popup.
 * - `ow_mail/refresh` — re-runs `bootstrap()` to pick up server-pushed changes
 *   (e.g. new mail detected by the IMAP cron).
 */
export const owMailService = {
    dependencies: ["notification", "bus_service", "orm", "title", "action"],
    async start(env, { notification, bus_service, orm, title, action }) {
        const PAGE_SIZE = 50;
        const LS_SORT_BY = "ow_mail.sortBy";
        const LS_SORT_ORDER = "ow_mail.sortOrder";
        const LS_THREAD_VIEW = "ow_mail.threadView";

        /**
         * Read a value from localStorage, returning `fallback` on SecurityError
         * (private-browsing mode or cross-origin iframe) or when the key is absent.
         *
         * @param {string} key
         * @param {string} fallback
         * @returns {string}
         */
        function _lsGet(key, fallback) {
            try { return localStorage.getItem(key) || fallback; } catch { return fallback; }
        }
        /**
         * Write a value to localStorage, silently swallowing SecurityError so that
         * sort/thread preferences degrade gracefully in restricted contexts.
         *
         * @param {string} key
         * @param {string} val
         */
        function _lsSet(key, val) {
            try { localStorage.setItem(key, val); } catch {}
        }

        const state = reactive({
            accounts: [],
            tags: [],
            bootstrapped: false,
            prefs: { mark_read_delay: 0, thread_view_default: false,
                     stacked_threads: true, theme: "system",
                     infinite_scroll: false },
            // Effective theme flag driving the `.o-ow-dark` root class.
            // Seeded from localStorage so a dark user gets no light flash
            // before bootstrap resolves the server preference.
            darkMode: _lsGet("ow_mail.darkMode", "0") === "1",
            // Curated "Create record" dropdown entries; filled by bootstrap
            // (server filters on installed models + create access).
            createMenu: [],
            // selection.smart: "starred" | "unread" | null — virtual
            // cross-account smart folders (implemented as the existing
            // all-mailboxes view + FLAGGED/UNSEEN filter).
            selection: { accountId: null, folderId: null, tagId: null, filter: "all", search: "", smart: null },
            messages: [],
            totalMessages: 0,
            page: 1,
            pageSize: PAGE_SIZE,
            // Infinite-scroll bookkeeping: separate spinner for appends and
            // a soft end-of-list flag (server totals can drift).
            loadingMore: false,
            listEnd: false,
            selectedKey: null,
            selectedMessage: null,
            composeWindows: [],
            loading: false,
            sortBy: _lsGet(LS_SORT_BY, "date"),
            sortOrder: _lsGet(LS_SORT_ORDER, "desc"),
            threadView: _lsGet(LS_THREAD_VIEW, "0") === "1",
            threads: [],
            threadMessages: [],
            view: "mail", // "mail" | "contacts"
            contacts: [],
            contactsLoading: false,
            contactsSearch: "",
            selectedContactId: null,
            contactsDetailOpen: false,
            viewport: "desktop", // "desktop" | "tablet" | "mobile"
            sidebarOverlayOpen: false,
        });

        // Viewport tracking via matchMedia — runs in browsers only.
        if (typeof window !== "undefined" && window.matchMedia) {
            const mqMobile = window.matchMedia("(max-width: 767.98px)");
            const mqTablet = window.matchMedia("(max-width: 991.98px)");
            const applyViewport = () => {
                state.viewport = mqMobile.matches
                    ? "mobile"
                    : mqTablet.matches
                    ? "tablet"
                    : "desktop";
                if (state.viewport !== "mobile") state.sidebarOverlayOpen = false;
            };
            applyViewport();
            mqMobile.addEventListener("change", applyViewport);
            mqTablet.addEventListener("change", applyViewport);
        }

        // Theme resolution. "system" follows the Odoo backend theme via
        // the standard `color_scheme` cookie (written by Enterprise and by
        // the common community theme modules, which reload the page on
        // toggle), falling back to the OS preference; the matchMedia
        // listener only matters for that OS fallback.
        const mqDark = (typeof window !== "undefined" && window.matchMedia)
            ? window.matchMedia("(prefers-color-scheme: dark)")
            : null;

        function applyTheme() {
            const theme = state.prefs.theme || "system";
            state.darkMode = theme === "dark" ||
                (theme === "system" &&
                    (cookie.get("color_scheme") === "dark" ||
                     !!(mqDark && mqDark.matches)));
            _lsSet("ow_mail.darkMode", state.darkMode ? "1" : "0");
        }
        applyTheme();
        if (mqDark) {
            mqDark.addEventListener("change", applyTheme);
        }

        /**
         * Perform the initial data load: fetch accounts, folder tree, and tags from
         * `/ow_mail/bootstrap`, then select the Inbox of the first account and load
         * the first page of messages.
         *
         * On re-bootstrap (bus refresh or `sync()` call), the existing folder
         * selection is preserved — only the first bootstrap call sets the Inbox
         * as the default view.
         *
         * Also called on `ow_mail/refresh` bus events to pick up server-side changes
         * (new accounts, folder renames, unread count corrections).
         *
         * @async
         */
        async function bootstrap() {
            const data = await rpc("/ow_mail/bootstrap");
            state.accounts = data.accounts;
            state.tags = data.tags;
            state.createMenu = data.create_menu || [];
            if (data.prefs) {
                Object.assign(state.prefs, data.prefs);
                applyTheme();
                // The server-side default only applies while the user has no
                // device-level override in localStorage.
                if (_lsGet(LS_THREAD_VIEW, null) === null) {
                    state.threadView = !!data.prefs.thread_view_default;
                }
            }
            if (!state.selection.folderId && !state.selection.smart && data.accounts.length) {
                const first = data.accounts[0];
                state.selection.accountId = first.id;
                state.selection.folderId =
                    first.special.inbox || (first.folders[0] && first.folders[0].id);
            }
            state.bootstrapped = true;
            updateTitleBadge();
            await refreshList();
        }

        /**
         * Reflect the total unread count (all accounts, Trash/Spam excluded
         * server-side) in the browser tab title via Odoo's title service.
         * Kept current by `bootstrap()` (bus refresh cron) and the local
         * mark-seen bookkeeping.
         */
        function updateTitleBadge() {
            const total = state.accounts.reduce(
                (sum, a) => sum + (a.unread_count || 0), 0);
            try {
                title.setParts({ ow_unread: total ? `(${total})` : null });
            } catch {}
        }

        /**
         * Re-fetch the message page that matches the current `state.selection`.
         *
         * Sets `state.loading` for the duration of the RPC, then writes
         * `state.messages` and `state.totalMessages`. When `threadView` is on it
         * also rebuilds `state.threads` via `buildThreads`.
         *
         * Bails out early (before the network call) only when no accounts have
         * been loaded yet — i.e. before the first `bootstrap()`. An all-mailboxes
         * view (`folderId === null`) is explicitly supported.
         *
         * @async
         */
        async function refreshList({ append = false } = {}) {
            // Only bail when no accounts loaded yet (pre-bootstrap)
            if (!state.selection.folderId && !state.selection.tagId && !state.accounts.length) {
                state.messages = [];
                state.totalMessages = 0;
                return;
            }
            const infinite = !!state.prefs.infinite_scroll;
            const appending = append && infinite;
            // Infinite mode reloads the size it had built up (server caps
            // the limit at 200; beyond that we reload the first 200 and let
            // the sentinel pick up the rest again) so archive/delete/bus
            // refreshes don't collapse a grown list back to one page.
            let offset, limit;
            if (appending) {
                // Offset from what is actually loaded — more drift-robust
                // than page arithmetic when new mail arrived in between.
                offset = state.messages.length;
                limit = PAGE_SIZE;
                state.loadingMore = true;
            } else if (infinite) {
                offset = 0;
                limit = Math.min(
                    Math.max(state.messages.length, PAGE_SIZE), 200);
                state.page = 1;
                state.loading = true;
            } else {
                offset = (state.page - 1) * PAGE_SIZE;
                limit = PAGE_SIZE;
                state.loading = true;
            }
            try {
                const res = await rpc("/ow_mail/messages", {
                    folder_id: state.selection.folderId || null,
                    filter: state.selection.filter,
                    search: state.selection.search || null,
                    tag_id: state.selection.tagId || null,
                    offset,
                    limit,
                    sort_by: state.sortBy,
                    sort_order: state.sortOrder,
                });
                if (res.error) {
                    notification.add("Mailbox error: " + res.error, { type: "warning" });
                    if (!appending) {
                        state.messages = [];
                        state.totalMessages = 0;
                    }
                } else if (appending) {
                    // Offset paging is a slice of a freshly computed list, so
                    // mail arriving in between can shift rows into this page
                    // again — dedupe on the row key (a duplicate t-key would
                    // crash the list rendering).
                    const seen = new Set(state.messages.map(msgKey));
                    const fresh = res.messages.filter((m) => !seen.has(msgKey(m)));
                    state.messages.push(...fresh);
                    state.totalMessages = res.total;
                    state.threads = state.threadView
                        ? buildThreads(state.messages) : [];
                    state.listEnd = res.messages.length < PAGE_SIZE;
                } else {
                    state.messages = res.messages;
                    state.totalMessages = res.total;
                    state.threads = state.threadView ? buildThreads(res.messages) : [];
                    state.listEnd = infinite
                        ? res.messages.length >= res.total : false;
                }
            } finally {
                if (appending) {
                    state.loadingMore = false;
                } else {
                    state.loading = false;
                }
            }
        }

        /**
         * Load the next batch in infinite-scroll mode (sentinel callback).
         * No-ops outside infinite mode, while a load is running, or once
         * the end of the list was reached.
         */
        async function loadMore() {
            if (!state.prefs.infinite_scroll || state.loading ||
                state.loadingMore || state.listEnd ||
                state.messages.length >= state.totalMessages) {
                return;
            }
            await refreshList({ append: true });
        }

        /**
         * Switch the active view to a specific folder, clearing the tag filter,
         * resetting to page 1, and deselecting any open message.
         *
         * Passing `accountId = null, folderId = null` activates the cross-account
         * "All Mailboxes" view.
         *
         * @async
         * @param {number|null} accountId
         * @param {number|null} folderId
         */
        async function selectFolder(accountId, folderId) {
            _cancelMarkReadTimer();
            state.selection.accountId = accountId;
            state.selection.folderId = folderId;
            state.selection.tagId = null;
            state.selection.smart = null;
            state.selection.filter = "all";
            // Switching mailbox starts a fresh view: an active search would
            // otherwise silently keep filtering the new folder while the
            // search box still shows the old query.
            state.selection.search = "";
            state.page = 1;
            state.selectedKey = null;
            state.selectedMessage = null;
            await refreshList();
        }

        /**
         * Activate one of the virtual cross-account smart folders.
         *
         * `"starred"` and `"unread"` reuse the All Mailboxes machinery
         * (`folderId = null`) with the corresponding FLAGGED/UNSEEN filter,
         * so no dedicated backend route is needed. Scope matches All
         * Mailboxes: Inbox + Sent of every confirmed account.
         *
         * @async
         * @param {"starred"|"unread"} kind
         */
        async function selectSmart(kind) {
            _cancelMarkReadTimer();
            state.view = "mail";
            state.selection.smart = kind;
            state.selection.accountId = null;
            state.selection.folderId = null;
            state.selection.tagId = null;
            state.selection.search = "";
            state.selection.filter = kind === "starred" ? "starred" : "unread";
            state.page = 1;
            state.selectedKey = null;
            state.selectedMessage = null;
            await refreshList();
        }

        /**
         * Switch the active view to a virtual tag-filtered mailbox (cross-folder
         * IMAP KEYWORD search). Clears the folder selection, resets to page 1,
         * and deselects any open message.
         *
         * @async
         * @param {number} tagId - DB id of the `ow.mail.tag` record.
         */
        async function selectTag(tagId) {
            _cancelMarkReadTimer();
            state.selection.tagId = tagId;
            state.selection.smart = null;
            state.selection.search = "";
            state.page = 1;
            state.selectedKey = null;
            state.selectedMessage = null;
            await refreshList();
        }

        /**
         * Re-fetch the tag list from the server into `state.tags`, using the
         * same `{id, name, color, keyword}` shape as `/ow_mail/bootstrap`.
         * Called after tag create/delete so every component sees the change.
         *
         * @async
         */
        async function reloadTags() {
            const rows = await orm.searchRead(
                "ow.mail.tag", [], ["name", "color", "imap_keyword"]);
            state.tags = rows.map((r) => ({
                id: r.id, name: r.name, color: r.color, keyword: r.imap_keyword,
            }));
        }

        /**
         * Create a new tag owned by the current user. The IMAP keyword is
         * derived server-side (`OwTag_<slug>`); the palette color cycles by
         * tag count so consecutive tags get distinct colors.
         *
         * @async
         * @param {string} name - Display label; blank input is ignored.
         */
        async function createTag(name) {
            const label = (name || "").trim();
            if (!label) return;
            const color = (state.tags.length % 11) + 1;
            try {
                await orm.create("ow.mail.tag", [{ name: label, color }]);
            } catch (e) {
                notification.add(_t("Could not create tag: %s", e.message || e),
                    { type: "danger" });
                return;
            }
            await reloadTags();
        }

        /**
         * Delete a tag definition. Messages keep their IMAP keyword on the
         * server, but without a matching `ow.mail.tag` it no longer resolves
         * to a chip. Clears the active tag filter when it pointed at the
         * deleted tag.
         *
         * @async
         * @param {number} tagId
         */
        async function deleteTag(tagId) {
            try {
                await orm.unlink("ow.mail.tag", [tagId]);
            } catch (e) {
                notification.add(_t("Could not delete tag: %s", e.message || e),
                    { type: "danger" });
                return;
            }
            await reloadTags();
            if (state.selection.tagId === tagId) {
                state.selection.tagId = null;
                await refreshList();
            }
        }

        /**
         * Change a tag's palette color. Chips, dots and toggle pills pick
         * the new color up automatically because they all resolve colors
         * through `state.tags`.
         *
         * @async
         * @param {number} tagId
         * @param {number} color - Palette index (0 = none/gray).
         */
        async function setTagColor(tagId, color) {
            try {
                await orm.write("ow.mail.tag", [tagId], { color });
            } catch (e) {
                notification.add(_t("Could not update tag: %s", e.message || e),
                    { type: "danger" });
                return;
            }
            await reloadTags();
        }

        /**
         * Replace the tag set of a single message (viewer toggle strip).
         * Issues the `set_tags` IMAP keyword diff via `runAction` and updates
         * the open message optimistically so the strip responds instantly.
         *
         * @async
         * @param {{folder_id: number, uid: number}} message
         * @param {number[]} tagIds - Complete new tag id set for the message.
         */
        async function setMessageTags(message, tagIds) {
            if (state.selectedMessage &&
                    state.selectedMessage.folder_id === message.folder_id &&
                    state.selectedMessage.uid === message.uid) {
                state.selectedMessage.tag_ids = tagIds;
            }
            await runAction(message.folder_id, [message.uid], "set_tags",
                { tag_ids: tagIds });
        }

        /**
         * Apply an envelope filter to the current folder/tag view.
         *
         * Valid values map to IMAP search criteria in the controller:
         * `"all"` (no filter), `"unread"` (`UNSEEN`), `"flagged"` (`FLAGGED`).
         * Always resets to page 1 to avoid stale offsets.
         *
         * @async
         * @param {string} filter - Filter identifier.
         */
        async function setFilter(filter) {
            state.selection.filter = filter;
            state.selection.smart = null;
            state.page = 1;
            await refreshList();
        }

        /**
         * Update the free-text search query for the current folder/tag view.
         *
         * The controller translates `q` into an IMAP `OR SUBJECT … FROM … BODY …`
         * criterion. Always resets to page 1.
         *
         * @async
         * @param {string} q - Search string; falsy clears the search.
         */
        async function setSearch(q) {
            state.selection.search = q || "";
            state.page = 1;
            await refreshList();
        }

        /**
         * Perform a cross-account full-text search by switching to the All Mailboxes
         * view (`folderId = null`) and setting the search query.
         *
         * Clears all active filters, folder, and tag selections so the controller
         * issues the search across every configured IMAP account.
         *
         * @async
         * @param {string} query - Search string; falsy clears the search.
         */
        async function searchAll(query) {
            state.view = "mail";
            state.selection.accountId = null;
            state.selection.folderId = null;
            state.selection.tagId = null;
            state.selection.smart = null;
            state.selection.filter = "all";
            state.selection.search = query || "";
            state.page = 1;
            state.selectedKey = null;
            state.selectedMessage = null;
            await refreshList();
        }

        /**
         * Resolve the parent account for a folder id.
         *
         * Falls back to `state.accounts[0]` when the folder is not found — useful
         * for compose windows opened from the Sent or Drafts folder of an account
         * that hasn't loaded yet, or for edge cases during bootstrap.
         *
         * @param {number} folderId
         * @returns {object|undefined} Account object; falls back to the first account,
         *   or `undefined` when no accounts are loaded yet.
         */
        function _accountForFolder(folderId) {
            return state.accounts.find((a) =>
                a.folders.some((f) => f.id === folderId)
            ) || state.accounts[0];
        }

        /**
         * Move keyboard focus to the next (`delta = 1`) or previous (`delta = -1`)
         * message in `state.messages` and open it.
         *
         * When no message is currently selected, `delta > 0` opens the first message
         * and `delta < 0` opens the last. Does nothing when the resulting index would
         * be out of bounds, preventing wrap-around.
         *
         * @async
         * @param {number} delta - Direction: `1` for next, `-1` for previous.
         */
        async function moveSelection(delta) {
            const msgs = state.messages;
            if (!msgs.length) return;
            const key = state.selectedKey;
            let idx = key ? msgs.findIndex((m) => msgKey(m) === key) : -1;
            idx = idx < 0 ? (delta > 0 ? 0 : msgs.length - 1) : idx + delta;
            if (idx < 0 || idx >= msgs.length) return;
            const m = msgs[idx];
            await openMessage(m.folder_id, m.uid);
        }

        /**
         * HTML-escape untrusted envelope strings before splicing them into the
         * compose body's `innerHTML`.
         *
         * Covers `from_name`, `subject`, `to`, and `date` fields from the envelope.
         * The message body (`m.html`) goes through `_quotedHtml` instead.
         *
         * @param {string} s - Raw string, potentially containing HTML metacharacters.
         * @returns {string} HTML-safe string.
         */
        function _escHtml(s) {
            return String(s || "").replace(/[&<>"']/g, (c) => ({
                "&": "&amp;", "<": "&lt;", ">": "&gt;",
                '"': "&quot;", "'": "&#39;",
            })[c]);
        }

        /**
         * Body of a message, ready to be quoted in the composer.
         *
         * The composer is not sandboxed, so the server-side sanitizing that is
         * enough for the reading iframe is not enough here. Remote content only
         * comes along when the reader allowed it for this message; otherwise
         * replying would load the very trackers that Safe Mode blocked.
         *
         * @param {object} m - Full message object.
         * @returns {string}
         */
        function _quotedHtml(m) {
            return sanitizeComposeHtml(m.html, { blockRemote: !remoteAllowed(m) });
        }

        /**
         * Return the account's signature HTML for insertion into a compose body.
         *
         * Returns an empty string when the signature feature is disabled
         * (`signature_enabled === false`) or when no account is provided, so callers
         * can always concatenate the result unconditionally.
         *
         * @param {object|null|undefined} acc - Account object from `state.accounts`.
         * @returns {string} Signature HTML or `""`.
         */
        function _sig(acc) {
            return (acc && acc.signature_enabled && acc.signature_html) || "";
        }

        /**
         * Assemble the initial compose body for a reply or forward.
         *
         * Respects the account's `signature_placement` setting:
         * - `"above"` — signature appears between the composer cursor and the quote.
         * - anything else (default `"below"`) — signature appears after the quote.
         *
         * Always starts with an empty `<p>` so the cursor lands above the quote
         * regardless of placement.
         *
         * @param {object|null|undefined} acc - Account object (for signature settings).
         * @param {string} quoteHtml - Pre-built blockquote HTML for the original message.
         * @returns {string} Full compose body HTML.
         */
        function _bodyWithQuote(acc, quoteHtml) {
            const sig = _sig(acc);
            if (acc && acc.signature_placement === "above") {
                return `<p><br/></p>${sig ? sig + "<br/>" : ""}${quoteHtml}`;
            }
            return `<p><br/></p>${quoteHtml}${sig ? "<br/>" + sig : ""}`;
        }

        /**
         * Open a compose window pre-populated for a reply or reply-all.
         *
         * Sets `To` to the original sender's address. When `all = true` (reply-all),
         * also populates `CC` with the original message's CC list. Prepends `"Re: "`
         * to the subject if not already present. Threads the new message by setting
         * `In-Reply-To` and `References` headers so IMAP clients can group it.
         *
         * @param {object} m - Full message object (`state.selectedMessage`).
         * @param {object} [opts]
         * @param {boolean} [opts.all=false] - When `true`, populate CC for reply-all.
         */
        function openReply(m, { all = false } = {}) {
            if (!m) return;
            const acc = _accountForFolder(m.folder_id);
            const who = _escHtml(m.from_name || m.from_email);
            const when = _escHtml(m.date || "");
            const quote = `<p>On ${when}, <em>${who}</em> wrote:</p>` +
                `<blockquote style="border-left:2px solid #ccc;padding-left:10px;">${_quotedHtml(m)}</blockquote>`;
            openCompose({
                accountId: acc ? acc.id : null,
                to: m.from_email,
                cc: all ? m.cc : "",
                subject: /^re:/i.test(m.subject || "") ? m.subject : `Re: ${m.subject || ""}`,
                body: _bodyWithQuote(acc, quote),
                in_reply_to: m.message_id,
                references: [m.references, m.message_id].filter(Boolean).join(" "),
            });
        }

        /**
         * Open a compose window pre-populated for a forward.
         *
         * Prepends `"Fwd: "` to the subject if not already present. Wraps the
         * original message in a standardized forwarded-message header block and
         * inlines the sanitized HTML body. Does not pre-fill `To` — the user must
         * supply the recipient.
         *
         * @async
         * @param {object} m - Full message object (`state.selectedMessage`).
         */
        async function openForward(m) {
            if (!m) return;
            const acc = _accountForFolder(m.folder_id);
            const from = _escHtml(m.from_name || "");
            const fromEmail = _escHtml(m.from_email || "");
            const date = _escHtml(m.date || "");
            const subj = _escHtml(m.subject || "");
            const to = _escHtml(m.to || "");
            const fwdBlock = `<p>---------- Forwarded message ----------</p>` +
                `<p>From: ${from} &lt;${fromEmail}&gt;<br/>` +
                `Date: ${date}<br/>Subject: ${subj}<br/>To: ${to}</p>` +
                `<blockquote>${_quotedHtml(m)}</blockquote>`;

            let attachments = [];
            if (m.attachments && m.attachments.length) {
                const res = await rpc("/ow_mail/attachment/prepare", {
                    folder_id: m.folder_id,
                    uid: m.uid,
                });
                if (res && !res.error) {
                    attachments = res;
                }
            }

            openCompose({
                accountId: acc ? acc.id : null,
                subject: /^fwd:/i.test(m.subject || "") ? m.subject : `Fwd: ${m.subject || ""}`,
                body: _bodyWithQuote(acc, fwdBlock),
                attachments,
            });
        }

        /**
         * Move the currently open message to the account's Archive folder.
         *
         * Shows a warning if no archive folder is configured (the account's
         * `special.archive` id is absent) or if the message is already in the
         * archive. Clears `selectedMessage` and `selectedKey` on success so
         * the message viewer closes.
         *
         * @async
         */
        async function archiveSelected() {
            const m = state.selectedMessage;
            if (!m) return;
            await archiveMessages(m.folder_id, [m.uid]);
            state.selectedMessage = null;
            state.selectedKey = null;
        }

        /**
         * Move one or more messages to their respective account's Archive folder.
         *
         * @async
         * @param {number} folderId - Source folder ID.
         * @param {number[]} uids - Array of message UIDs.
         */
        async function archiveMessages(folderId, uids) {
            const acc = _accountForFolder(folderId);
            const archiveId = acc && acc.special && acc.special.archive;
            if (!archiveId) {
                notification.add(_t("No archive folder configured"), { type: "warning" });
                return;
            }
            if (archiveId === folderId) {
                return;
            }
            await runAction(folderId, uids, "move", { folder_id: archiveId });
        }

        /**
         * Delete the currently open message via the generic action dispatcher.
         *
         * The server-side handler moves the message to Trash if a Trash folder is
         * configured, or performs a permanent IMAP `EXPUNGE` otherwise. Clears
         * `selectedMessage` and `selectedKey` on success.
         *
         * @async
         */
        async function deleteSelected() {
            const m = state.selectedMessage;
            if (!m) return;
            await runAction(m.folder_id, [m.uid], "delete");
            state.selectedMessage = null;
            state.selectedKey = null;
        }

        /**
         * Toggle the IMAP `\Flagged` flag on the currently open message.
         *
         * Optimistically updates `selectedMessage.flags.flagged` in local state
         * after the server call so the star icon reflects the change immediately.
         *
         * @async
         */
        async function toggleStarSelected() {
            const m = state.selectedMessage;
            if (!m) return;
            await runAction(m.folder_id, [m.uid], "toggle_flag",
                { state: !m.flags.flagged });
            m.flags.flagged = !m.flags.flagged;
        }

        /**
         * Toggle the IMAP `\Seen` flag on the currently open message.
         *
         * Issues either `mark_read` or `mark_unread` depending on current state.
         * Optimistically flips `selectedMessage.flags.seen` in local state.
         *
         * @async
         */
        async function toggleReadSelected() {
            const m = state.selectedMessage;
            if (!m) return;
            const action = m.flags.seen ? "mark_unread" : "mark_read";
            await runAction(m.folder_id, [m.uid], action, {});
            m.flags.seen = !m.flags.seen;
        }

        /**
         * Imperatively focus the search input and select its existing text.
         *
         * Used by keyboard shortcut handlers (e.g. pressing `/`) to jump focus
         * to the search box without the component needing to expose a ref.
         */
        function focusSearch() {
            const el = document.querySelector(".o-ow-search-input");
            if (el) {
                el.focus();
                el.select && el.select();
            }
        }

        /** Navigate to the All Mailboxes unified view (no folder selected). @async */
        async function goAllMailboxes() {
            await selectFolder(null, null);
        }

        /**
         * Navigate to the Inbox of the currently selected account.
         *
         * Falls back to the first account when no account is selected yet.
         * No-op if the current account has no mapped Inbox special folder.
         *
         * @async
         */
        async function goInbox() {
            const acc = state.accounts.find((a) => a.id === state.selection.accountId)
                || state.accounts[0];
            if (!acc) return;
            const inboxId = acc.special && acc.special.inbox;
            if (inboxId) await selectFolder(acc.id, inboxId);
        }

        /**
         * Create an Odoo calendar event from an ICS invite attachment in this message.
         *
         * The controller parses the ICS payload, creates (or updates) an
         * `calendar.event` record, and returns its id and name. Returns `null` on
         * error after showing a danger notification.
         *
         * @async
         * @param {number} folderId
         * @param {number} uid - IMAP UID of the message carrying the ICS attachment.
         * @returns {object|null} `{event_id, event_name}` on success, `null` on error.
         */
        async function addInviteToCalendar(folderId, uid) {
            const res = await rpc("/ow_mail/calendar/from_invite",
                { folder_id: folderId, uid });
            if (res && res.error) {
                notification.add("Could not open invite: " + res.error,
                    { type: "danger" });
                return null;
            }
            return res;
        }

        /**
         * Server-computed `default_*` context for the create-record dialog.
         *
         * @async
         * @param {number} folderId
         * @param {number} uid
         * @param {object} args - `{key}` for a curated dropdown entry, or
         *   `{model}` for a pick from the "Other…" dialog.
         * @returns {object|null} `{model, context, title}` or `null` on error.
         */
        async function recordPrefill(folderId, uid, args) {
            const res = await rpc("/ow_mail/record/prefill",
                { folder_id: folderId, uid, ...args });
            if (res && res.error) {
                notification.add(_t("Could not prepare record: %s", res.error),
                    { type: "danger" });
                return null;
            }
            return res;
        }

        /**
         * Attach the email to an existing record (post into its chatter).
         *
         * On success: updates the linked-records bar of the still-open
         * message and shows a success toast with an "Open" button.
         *
         * @async
         * @returns {object|null} attach result or `null` on error.
         */
        async function recordAttach(folderId, uid, model, resId) {
            const res = await rpc("/ow_mail/record/attach",
                { folder_id: folderId, uid, model, res_id: resId });
            if (res && res.error) {
                notification.add(_t("Could not link email: %s", res.error),
                    { type: "danger" });
                return null;
            }
            const entry = { model: res.model, res_id: res.res_id,
                            display_name: res.display_name };
            const addTo = (m) => {
                if (!m || m.folder_id !== folderId || m.uid !== uid) return;
                const linked = m.linked_records || [];
                if (!linked.some((r) => r.model === entry.model && r.res_id === entry.res_id)) {
                    m.linked_records = [...linked, entry];
                }
            };
            addTo(state.selectedMessage);
            (state.threadMessages || []).forEach(addTo);
            notification.add(_t("Email linked to %s", res.display_name), {
                type: "success",
                buttons: [{
                    name: _t("Open"),
                    onClick: () => action.doAction({
                        type: "ir.actions.act_window",
                        res_model: res.model,
                        res_id: res.res_id,
                        views: [[false, "form"]],
                        target: "current",
                    }),
                }],
            });
            return res;
        }

        // "Other…" picker list — cached per session: the creatable-model
        // set only changes with module installs or ACL edits.
        let _recordModelsCache = null;
        async function recordModels() {
            if (!_recordModelsCache) {
                const res = await rpc("/ow_mail/record/models", {});
                _recordModelsCache = (res && res.models) || [];
            }
            return _recordModelsCache;
        }

        /**
         * Update the envelope sort parameters and re-fetch the current page.
         *
         * The new values are persisted to localStorage so the preference survives
         * page reloads. Always resets to page 1 to avoid stale offsets.
         *
         * @async
         * @param {string} field - Sort field name (e.g. `"date"`, `"from"`, `"subject"`).
         * @param {string} order - `"asc"` or `"desc"`.
         */
        async function setSort(field, order) {
            state.sortBy = field;
            state.sortOrder = order;
            _lsSet(LS_SORT_BY, field);
            _lsSet(LS_SORT_ORDER, order);
            state.page = 1;
            await refreshList();
        }

        /**
         * Toggle conversation-grouping mode on or off.
         *
         * When enabled, `state.threads` is rebuilt from the current `state.messages`
         * via `buildThreads`. The setting is persisted to localStorage (`"1"` / `"0"`)
         * so it survives page reloads.
         */
        function toggleThreadView() {
            state.threadView = !state.threadView;
            _lsSet(LS_THREAD_VIEW, state.threadView ? "1" : "0");
            state.threads = state.threadView ? buildThreads(state.messages) : [];
        }

        // Sequence counter for the message-open race guard. Bumped on every
        // openMessage call. Both openMessage and loadThread capture the value at
        // call time and compare after each await — a mismatch means the user has
        // already opened a different message, so the stale response is discarded.
        let _msgSeq = 0;

        // Pending "mark read after N seconds" timer — at most one, for the
        // currently open message. Cancelled on every navigation.
        let _markReadTimer = null;

        function _cancelMarkReadTimer() {
            if (_markReadTimer) {
                clearTimeout(_markReadTimer);
                _markReadTimer = null;
            }
        }

        /**
         * Local bookkeeping after a message became read: flip the envelope's
         * `flags_seen`, decrement the folder + account unread counters, and
         * refresh the tab-title badge. No server round-trip.
         *
         * @param {number} folderId
         * @param {number} uid
         */
        function _markSeenLocally(folderId, uid) {
            const m = state.messages.find(
                (x) => x.folder_id === folderId && x.uid === uid);
            if (m && !m.flags_seen) {
                m.flags_seen = true;
                for (const acc of state.accounts) {
                    const folder = acc.folders.find((f) => f.id === folderId);
                    if (folder) {
                        if (folder.unread_count > 0) folder.unread_count--;
                        if (acc.unread_count > 0) acc.unread_count--;
                        break;
                    }
                }
            }
            updateTitleBadge();
        }

        /**
         * Fetch related messages for the open message's conversation and store them
         * in `state.threadMessages`.
         *
         * Collects all Message-IDs referenced by the open message (`message_id`,
         * `in_reply_to`, and each id in `references`), then calls `/ow_mail/thread`
         * to search those ids across the account's folders.
         *
         * If only one unique id exists the fetch is skipped and `threadMessages`
         * is set to just the open message. Silently falls back to `[msg]` on error.
         *
         * Uses the sequence guard (`reqSeq` vs `_msgSeq`): if the user has clicked
         * a different message by the time any `await` resolves, the write to state
         * is skipped. `openMessage` always passes its `mySeq` as `reqSeq`.
         *
         * @async
         * @param {number} folderId - Folder id of the currently open message.
         * @param {number} uid - IMAP UID of the currently open message.
         * @param {number|null} [reqSeq=null] - Sequence number captured by the caller;
         *   defaults to the current `_msgSeq` if omitted.
         */
        async function loadThread(folderId, uid, reqSeq = null) {
            const mySeq = reqSeq !== null ? reqSeq : _msgSeq;
            const msg = state.selectedMessage;
            if (!msg) return;
            const allIds = new Set();
            if (msg.message_id) allIds.add(msg.message_id);
            if (msg.in_reply_to) allIds.add(msg.in_reply_to);
            if (msg.references) {
                msg.references.split(/\s+/).forEach((id) => { if (id) allIds.add(id); });
            }
            // A bare Message-ID is enough: the server also matches replies
            // whose References carry this id. Only bail when the message
            // has no id at all (nothing to search on).
            if (!allIds.size) {
                if (mySeq !== _msgSeq) return;
                state.threadMessages = [msg];
                return;
            }
            const acc = state.accounts.find((a) =>
                a.folders.some((f) => f.id === folderId)
            );
            if (!acc) {
                if (mySeq !== _msgSeq) return;
                state.threadMessages = [msg];
                return;
            }
            try {
                const res = await rpc("/ow_mail/thread", {
                    account_id: acc.id,
                    message_ids: [...allIds],
                });
                if (mySeq !== _msgSeq) return;
                if (res.error) {
                    state.threadMessages = [msg];
                } else {
                    state.threadMessages = res.messages || [msg];
                }
            } catch {
                if (mySeq !== _msgSeq) return;
                state.threadMessages = [msg];
            }
        }

        /**
         * Navigate to a specific page of the current message list.
         *
         * Clamps the target to the valid range `[1, totalPages]` and is a no-op when
         * the requested page equals the current one.
         *
         * @async
         * @param {number} p - Target 1-based page number.
         */
        async function goToPage(p) {
            const totalPages = Math.max(1, Math.ceil(state.totalMessages / PAGE_SIZE));
            const target = Math.max(1, Math.min(p, totalPages));
            if (target === state.page) return;
            state.page = target;
            await refreshList();
        }

        /**
         * Fetch and display a message's full body.
         *
         * Increments `_msgSeq` immediately (sequence guard) and sets `selectedKey`
         * so the list row highlights before the RPC returns. After the fetch:
         * - If the sequence no longer matches, the result is discarded (stale click).
         * - On success, writes `selectedMessage` and optimistically marks the
         *   envelope `flags_seen = true`, decrementing `unread_count` on the parent
         *   folder and account for instant sidebar feedback.
         * - Auto-triggers `loadThread` when the message has `References` or
         *   `In-Reply-To` headers; otherwise sets `threadMessages = [data]`.
         *
         * @async
         * @param {number} folderId
         * @param {number} uid - IMAP UID.
         */
        async function openMessage(folderId, uid) {
            const mySeq = ++_msgSeq;
            _cancelMarkReadTimer();
            state.selectedKey = `${folderId}:${uid}`;
            state.selectedMessage = null;
            state.threadMessages = [];
            // mark_read_delay: 0 = mark read on open (server side-effect),
            // N>0 = peek now and mark read after N seconds of reading,
            // -1 = peek and never auto-mark (manual only).
            const delay = state.prefs.mark_read_delay || 0;
            const peek = delay !== 0;
            const data = await rpc("/ow_mail/message",
                { folder_id: folderId, uid, peek });
            if (mySeq !== _msgSeq) return;          // user clicked another mail
            if (data.error) {
                notification.add("Could not load message: " + data.error, { type: "danger" });
                state.selectedKey = null;
                return;
            }
            state.selectedMessage = data;
            if (!peek) {
                _markSeenLocally(folderId, uid);
            } else if (!data.flags.seen && delay > 0) {
                _markReadTimer = setTimeout(async () => {
                    _markReadTimer = null;
                    try {
                        const res = await rpc("/ow_mail/message/action", {
                            folder_id: folderId, uids: [uid],
                            action: "mark_read", payload: {},
                        });
                        if (res && !res.error) {
                            const sel = state.selectedMessage;
                            if (sel && sel.folder_id === folderId && sel.uid === uid) {
                                sel.flags.seen = true;
                            }
                            _markSeenLocally(folderId, uid);
                        }
                    } catch {}
                }, delay * 1000);
            }
            // Stacked conversation (Gmail-style) is a per-user preference.
            // When on, look the conversation up on every open — the server
            // also finds *descendants* (replies whose References carry this
            // message's id), so the stack works from the thread root and
            // middle messages, not only from the newest reply.
            if (state.prefs.stacked_threads) {
                await loadThread(folderId, uid, mySeq);
            } else {
                state.threadMessages = [data];
            }
        }

        /**
         * Open an existing draft message in a compose window for editing.
         *
         * Fetches the full message body from IMAP (same as `openMessage`) and
         * populates a new compose window with its headers and body. Each save
         * appends a new draft to the Drafts folder; the old draft is not
         * automatically deleted — the caller is responsible for removing it
         * after the user sends or explicitly discards the draft.
         *
         * @async
         * @param {number} folderId
         * @param {number} uid - IMAP UID of the draft message.
         */
        async function editDraft(folderId, uid) {
            const data = await rpc("/ow_mail/message", { folder_id: folderId, uid });
            if (data.error) {
                notification.add("Could not load draft: " + data.error, { type: "danger" });
                return;
            }
            const acc = state.accounts.find((a) =>
                a.folders.some((f) => f.id === folderId)
            ) || state.accounts[0];

            let attachments = [];
            if (data.attachments && data.attachments.length) {
                const res = await rpc("/ow_mail/attachment/prepare", {
                    folder_id: folderId,
                    uid: uid,
                });
                if (res && !res.error) {
                    attachments = res;
                }
            }

            openCompose({
                accountId: acc ? acc.id : null,
                to: data.to || "",
                cc: data.cc || "",
                subject: data.subject || "",
                body: data.html || data.text || "",
                in_reply_to: data.in_reply_to || null,
                references: data.references || null,
                attachments,
                draftFolderId: folderId,
                draftUid: uid,
            });
        }

        /**
         * Trigger a full IMAP `LIST` + `STATUS` refresh for one account (or all
         * accounts when `accountId` is omitted), then re-run `bootstrap` to apply
         * the updated folder tree and unread counts.
         *
         * Shows an info notification before the call to give immediate feedback
         * since the round-trip can take a few seconds on large mailboxes.
         *
         * @async
         * @param {number|null} [accountId=null] - Omit to refresh all accounts.
         */
        async function sync(accountId = null) {
            notification.add("Refreshing…", { type: "info" });
            await rpc("/ow_mail/sync", { account_id: accountId });
            await bootstrap();
        }

        /**
         * Dispatch a generic IMAP action for one or more messages.
         *
         * Maps to `POST /ow_mail/message/action`. Supported actions:
         * `mark_read`, `mark_unread`, `toggle_flag`, `move`, `delete`,
         * `trust_sender`, `set_tags`. Shows a danger notification on error and
         * always refreshes the message list on success.
         *
         * @async
         * @param {number} folderId - Source folder id.
         * @param {number[]} uids - IMAP UIDs to act on.
         * @param {string} action - Action identifier.
         * @param {object} [payload={}] - Action-specific parameters (e.g. `{folder_id}` for move).
         */
        async function runAction(folderId, uids, action, payload = {}) {
            const res = await rpc("/ow_mail/message/action", {
                folder_id: folderId, uids, action, payload,
            });
            if (res.error) {
                notification.add("Action failed: " + res.error, { type: "danger" });
                return;
            }
            await refreshList();
        }

        /**
         * Create a new floating compose window and push it onto `state.composeWindows`.
         *
         * Generates a unique id via `Date.now() + Math.random()`. Falls back to the
         * first account when `init.accountId` is not supplied. If no `body` is given,
         * `defaultBody` is called to insert the account's signature placeholder.
         *
         * Multiple compose windows can coexist; each is independently minimizable
         * and expandable.
         *
         * @param {object} [init={}] - Initial values for the compose window.
         * @param {number} [init.accountId]
         * @param {string} [init.to]
         * @param {string} [init.cc]
         * @param {string} [init.bcc]
         * @param {string} [init.subject]
         * @param {string} [init.body] - HTML body; defaults to signature placeholder.
         * @param {string} [init.in_reply_to] - Message-ID for threading.
         * @param {string} [init.references] - Space-separated Reference ids.
         * @param {number} [init.draftFolderId] - Folder id of the draft being edited.
         * @param {number} [init.draftUid] - UID of the draft being edited.
         * @param {object[]} [init.attachments] - Array of {id, name, size, mimetype} objects.
         */
        function openCompose(init = {}) {
            const id = Date.now() + Math.random();
            const accountId = init.accountId || (state.accounts[0] && state.accounts[0].id);
            state.composeWindows.push({
                id,
                accountId,
                to: init.to || "",
                cc: init.cc || "",
                bcc: init.bcc || "",
                subject: init.subject || "",
                body: init.body || defaultBody(accountId),
                in_reply_to: init.in_reply_to || null,
                references: init.references || null,
                attachments: init.attachments || [],
                minimized: false,
                expanded: false,
                draftFolderId: init.draftFolderId || null,
                draftUid: init.draftUid || null,
                // Autosave bookkeeping — editing an existing draft seeds the
                // replace target so the first autosave supersedes it.
                autosavedUid: init.draftUid || null,
                dirty: false,
                saving: false,
                lastSavedAt: null,
            });
        }

        /**
         * True when a compose window has no meaningful content — used to skip
         * pointless autosaves of untouched windows.
         *
         * @param {object} win
         * @returns {boolean}
         */
        function _composeIsEmpty(win) {
            const text = (win.body || "").replace(/<[^>]*>/g, "")
                .replace(/&nbsp;/g, " ").trim();
            return !win.to && !win.cc && !win.bcc && !(win.subject || "").trim()
                && !text && !(win.attachments || []).length;
        }

        /**
         * Silent periodic draft save for an open compose window.
         *
         * Unlike `saveDraft`, this neither closes the window nor shows a
         * notification. Each save passes the previous autosave's UID as
         * `replace_uid` so the Drafts folder holds exactly one copy per
         * window. The `saving` mutex prevents overlapping saves (which could
         * orphan a copy); a tick that finds a save in flight simply skips —
         * the window stays dirty and the next tick retries.
         *
         * @async
         * @param {object} win - Compose window from `state.composeWindows`.
         */
        async function autosaveDraft(win) {
            if (!win.dirty || win.saving || !win.accountId || _composeIsEmpty(win)) {
                return;
            }
            win.saving = true;
            try {
                const res = await rpc("/ow_mail/draft", {
                    account_id: win.accountId,
                    to: win.to, cc: win.cc, bcc: win.bcc,
                    subject: win.subject,
                    body_html: win.body,
                    attachment_ids: win.attachments.map((a) => a.id),
                    in_reply_to: win.in_reply_to,
                    references: win.references,
                    replace_uid: win.autosavedUid,
                });
                if (res && !res.error) {
                    win.autosavedUid = res.uid || null;
                    win.dirty = false;
                    win.lastSavedAt = Date.now();
                    if (res.folder_id && state.selection.folderId === res.folder_id) {
                        await refreshList();
                    }
                }
            } finally {
                win.saving = false;
            }
        }

        /**
         * Best-effort removal of a window's autosaved draft copy (after send).
         *
         * @async
         * @param {object} win
         */
        async function discardAutosavedDraft(win) {
            if (!win.autosavedUid || !win.accountId) return;
            try {
                await rpc("/ow_mail/draft/discard", {
                    account_id: win.accountId, uid: win.autosavedUid });
            } catch {}
            win.autosavedUid = null;
        }

        /**
         * Return the default HTML body for a new blank compose window.
         *
         * Consists of an empty paragraph (cursor position) followed by the
         * account's signature HTML (or nothing when the signature is disabled).
         *
         * @param {number} accountId
         * @returns {string} HTML string.
         */
        function defaultBody(accountId) {
            const acc = state.accounts.find((a) => a.id === accountId);
            return "<p><br/></p>" + _sig(acc);
        }

        /**
         * Remove a compose window from `state.composeWindows` by its id.
         *
         * @param {number} id - The unique id assigned in `openCompose`.
         */
        function closeCompose(id) {
            state.composeWindows = state.composeWindows.filter((w) => w.id !== id);
        }

        /**
         * Send a message via SMTP and IMAP-APPEND it to the Sent folder.
         *
         * On success, calls `touchRecipients` to update last_used on the contacted
         * addresses (for recency-ranked autocomplete), closes the compose window,
         * and refreshes the message list. Shows a warning notification if the server
         * reports a partial failure (e.g. SMTP delivery succeeded but the Sent-folder
         * IMAP APPEND failed).
         *
         * @async
         * @param {object} win - The compose window object from `state.composeWindows`.
         */
        async function sendCompose(win) {
            const res = await rpc("/ow_mail/send", {
                account_id: win.accountId,
                to: win.to,
                cc: win.cc,
                bcc: win.bcc,
                subject: win.subject,
                body_html: win.body,
                attachment_ids: win.attachments.map((a) => a.id),
                in_reply_to: win.in_reply_to,
                references: win.references,
            });
            if (res.error) {
                notification.add("Send failed: " + res.error, { type: "danger" });
                return;
            }
            if (res.warning) {
                notification.add(res.warning, { type: "warning" });
            } else {
                notification.add("Message sent", { type: "success" });
            }
            touchRecipients([win.to, win.cc, win.bcc]);
            win.dirty = false;
            await discardAutosavedDraft(win);
            closeCompose(win.id);
            await refreshList();
        }

        /**
         * Save the current compose window contents as a draft via IMAP APPEND.
         *
         * The controller appends the message to the account's Drafts folder with
         * the `\Draft` flag. Closes the compose window and refreshes the list on
         * success so the new draft appears immediately if the Drafts folder is active.
         *
         * @async
         * @param {object} win - The compose window object from `state.composeWindows`.
         */
        async function saveDraft(win) {
            const res = await rpc("/ow_mail/draft", {
                account_id: win.accountId,
                to: win.to,
                cc: win.cc,
                bcc: win.bcc,
                subject: win.subject,
                body_html: win.body,
                attachment_ids: win.attachments.map((a) => a.id),
                in_reply_to: win.in_reply_to,
                references: win.references,
                // A manual save supersedes any autosaved copy of this window.
                replace_uid: win.autosavedUid,
            });
            if (res.error) {
                notification.add("Draft save failed: " + res.error, { type: "danger" });
                return false;
            }
            win.autosavedUid = res.uid || null;
            win.dirty = false;
            notification.add("Draft saved", { type: "success" });
            closeCompose(win.id);
            await refreshList();
            return true;
        }

        /**
         * Execute a folder-management RPC and re-run `bootstrap` on success.
         *
         * Centralizes error handling for all folder operations: shows a danger
         * notification on error and returns `false`; on success re-bootstraps to
         * refresh the folder tree and returns `true`.
         *
         * @async
         * @param {string} path - RPC endpoint path.
         * @param {object} body - Request body.
         * @returns {boolean} `true` on success, `false` on error.
         */
        async function folderRpc(path, body) {
            const res = await rpc(path, body);
            if (res && res.error) {
                notification.add("Folder error: " + res.error, { type: "danger" });
                return false;
            }
            await bootstrap();
            return true;
        }
        /**
         * Create a new IMAP folder under an optional parent.
         *
         * @param {number} accountId
         * @param {string} name - Leaf name for the new folder.
         * @param {number|null} [parentId=null] - Parent folder id; `null` creates at root.
         * @returns {Promise<boolean>}
         */
        const createFolder = (accountId, name, parentId = null) =>
            folderRpc("/ow_mail/folder/create",
                { account_id: accountId, name, parent_id: parentId });
        /**
         * Rename the leaf segment of an IMAP folder path.
         *
         * The controller issues `RENAME` only on the final path component, preserving
         * the folder's position in the hierarchy.
         *
         * @param {number} folderId
         * @param {string} newName - New leaf name.
         * @returns {Promise<boolean>}
         */
        const renameFolder = (folderId, newName) =>
            folderRpc("/ow_mail/folder/rename",
                { folder_id: folderId, new_name: newName });
        /**
         * Move a folder to a new parent by issuing an IMAP `RENAME` on the full path.
         *
         * @param {number} folderId
         * @param {number|null} newParentId - Target parent folder id; `null` moves to root.
         * @returns {Promise<boolean>}
         */
        const moveFolder = (folderId, newParentId) =>
            folderRpc("/ow_mail/folder/move",
                { folder_id: folderId, new_parent_id: newParentId });
        /**
         * Permanently delete an IMAP folder and all its contents.
         *
         * @param {number} folderId
         * @returns {Promise<boolean>}
         */
        const deleteFolder = (folderId) =>
            folderRpc("/ow_mail/folder/delete", { folder_id: folderId });
        /**
         * Mark all messages in a folder as `\Deleted` and issue `EXPUNGE`.
         *
         * @param {number} folderId
         * @returns {Promise<boolean>}
         */
        const emptyFolder = (folderId) =>
            folderRpc("/ow_mail/folder/empty", { folder_id: folderId });
        /**
         * Subscribe or unsubscribe from an IMAP folder.
         *
         * Subscribed folders appear in the sidebar; unsubscribing hides them without
         * deleting them.
         *
         * @param {number} folderId
         * @param {boolean} subscribed - `true` to subscribe, `false` to unsubscribe.
         * @returns {Promise<boolean>}
         */
        const subscribeFolder = (folderId, subscribed) =>
            folderRpc("/ow_mail/folder/subscribe",
                { folder_id: folderId, subscribed });
        /**
         * Fetch IMAP quota information for an account via `GETQUOTA`.
         *
         * Returns a normalised object even when the server does not support
         * `QUOTA` (RFC 2087): `{supported: false, percent: 0, used: 0, total: 0}`.
         *
         * @async
         * @param {number} accountId
         * @returns {Promise<{supported: boolean, percent: number, used: number, total: number}>}
         */
        async function fetchQuota(accountId) {
            const res = await rpc("/ow_mail/account/quota", { account_id: accountId });
            if (res && res.error) return { supported: false, percent: 0, used: 0, total: 0 };
            return res;
        }

        // --- Contacts --------------------------------------------------------
        /**
         * Switch the active top-level pane between `'mail'` and `'contacts'`.
         *
         * When switching to `'contacts'` for the first time (empty contacts list),
         * triggers an initial `loadContacts()` fetch automatically.
         *
         * @param {'mail'|'contacts'} view
         */
        function setView(view) {
            state.view = view;
            if (view === "contacts" && state.contacts.length === 0) {
                loadContacts();
            }
        }

        /**
         * Fetch the contact list from the server, optionally filtered by a search string.
         *
         * Sets `state.contactsLoading` for the duration of the request. The result
         * replaces `state.contacts` entirely (no pagination — contacts list is
         * expected to be small relative to mailbox size).
         *
         * @async
         * @param {string} [search=""] - Filter string; empty string returns all contacts.
         */
        async function loadContacts(search = "") {
            state.contactsLoading = true;
            state.contactsSearch = search;
            try {
                const res = await rpc("/ow_mail/contacts/list", { search: search || null });
                state.contacts = res.contacts || [];
            } finally {
                state.contactsLoading = false;
            }
        }

        /**
         * Create a new `ow.mail.contact` record.
         *
         * Shows an info notification when the email address is already in the
         * contact list (`res.already`). Reloads the contact list preserving the
         * current search string if the contacts pane is active or the list is
         * already populated.
         *
         * @async
         * @param {object} vals - Field values for the new contact (name, email, …).
         * @returns {Promise<object|null>} Created contact object, or `null` on error.
         */
        async function createContact(vals) {
            const res = await rpc("/ow_mail/contacts/create", vals);
            if (res.error) {
                notification.add("Save failed: " + res.error, { type: "danger" });
                return null;
            }
            if (res.already) {
                notification.add("Already in contacts", { type: "info" });
            } else {
                notification.add("Contact saved", { type: "success" });
            }
            if (state.contacts.length || state.view === "contacts") {
                await loadContacts(state.contactsSearch);
            }
            return res.contact;
        }

        /**
         * Update fields on an existing `ow.mail.contact` record.
         *
         * @async
         * @param {number} id - Contact record id.
         * @param {object} vals - Fields to update.
         * @returns {Promise<object|null>} Updated contact object, or `null` on error.
         */
        async function updateContact(id, vals) {
            const res = await rpc("/ow_mail/contacts/update", { id, vals });
            if (res.error) {
                notification.add("Update failed: " + res.error, { type: "danger" });
                return null;
            }
            await loadContacts(state.contactsSearch);
            return res.contact;
        }

        /**
         * Delete one or more contact records.
         *
         * Clears `state.selectedContactId` if the selected contact is among those
         * deleted. Reloads the contact list after a successful delete.
         *
         * @async
         * @param {number[]} ids - Contact record ids to delete.
         */
        async function deleteContact(ids) {
            const res = await rpc("/ow_mail/contacts/delete", { ids });
            if (res.error) {
                notification.add("Delete failed: " + res.error, { type: "danger" });
                return;
            }
            if (state.selectedContactId && ids.includes(state.selectedContactId)) {
                state.selectedContactId = null;
            }
            await loadContacts(state.contactsSearch);
        }

        /**
         * Query the contacts + sent-history index for recipient autocomplete.
         *
         * Returns up to N `{name, email, last_used}` suggestions ranked by recency.
         * Returns an empty array immediately for blank/whitespace queries to avoid
         * unnecessary RPCs.
         *
         * @async
         * @param {string} query - Partial name or email typed by the user.
         * @returns {Promise<Array<{name: string, email: string}>>} Matching suggestions.
         */
        async function suggestRecipients(query) {
            if (!query || !query.trim()) return [];
            const res = await rpc("/ow_mail/contacts/suggest", { query });
            return res.suggestions || [];
        }

        /**
         * Extract bare email addresses from a raw RFC 2822 address string.
         *
         * Handles both `"Name" <addr>` and bare `addr` forms separated by
         * commas. Semicolon-separated lists are NOT supported — use a
         * pre-split if the input may contain semicolons. Returns lowercase
         * addresses only.
         *
         * @param {string|null|undefined} raw - Raw address string from a header field.
         * @returns {string[]} Array of lowercase email addresses.
         */
        function _parseEmails(raw) {
            if (!raw) return [];
            const out = [];
            const re = /([^<,]+)?<([^>]+)>|([^,\s]+@[^,\s]+)/g;
            let m;
            while ((m = re.exec(raw)) !== null) {
                const addr = (m[2] || m[3] || "").trim().toLowerCase();
                if (addr) out.push(addr);
            }
            return out;
        }

        /**
         * Update `last_used` timestamps on contacts matching the given addresses.
         *
         * Called automatically after a successful `sendCompose` with the `to`, `cc`,
         * and `bcc` fields so that frequently mailed contacts rank higher in
         * `suggestRecipients`. The RPC failure is silently ignored — this is a
         * best-effort recency update, not critical path.
         *
         * @async
         * @param {string[]} parts - Array of raw address strings (may contain name+angle-bracket form).
         */
        async function touchRecipients(parts) {
            const emails = [];
            for (const p of parts) emails.push(..._parseEmails(p));
            if (!emails.length) return;
            try { await rpc("/ow_mail/contacts/touch", { emails }); } catch {}
        }

        /**
         * Open the detail panel for a contact and set it as the selected contact.
         *
         * Passing `null` or a falsy value effectively deselects the current contact
         * and collapses the detail panel.
         *
         * @param {number|null} id - Contact record id.
         */
        function selectContact(id) {
            state.selectedContactId = id;
            state.contactsDetailOpen = !!id;
        }

        /**
         * Clear the currently open message, closing the message viewer pane.
         *
         * Resets `selectedKey`, `selectedMessage`, and `threadMessages` to their
         * empty defaults. Used when the user navigates away from a message without
         * opening a new one (e.g. folder switch while a message is open).
         */
        function clearSelection() {
            _cancelMarkReadTimer();
            state.selectedKey = null;
            state.selectedMessage = null;
            state.threadMessages = [];
        }

        /**
         * Persist client preferences and update local state.
         *
         * @async
         * @param {{mark_read_delay?: number, thread_view_default?: boolean}} vals
         */
        async function savePrefs(vals) {
            const res = await rpc("/ow_mail/prefs/save", { vals });
            if (res && res.error) {
                notification.add(_t("Could not save settings: %s", res.error),
                    { type: "danger" });
                return false;
            }
            if (res && res.prefs) {
                const modeSwitched =
                    state.prefs.infinite_scroll !== res.prefs.infinite_scroll;
                Object.assign(state.prefs, res.prefs);
                applyTheme();
                if (modeSwitched) {
                    state.page = 1;
                    state.listEnd = false;
                    state.messages = [];
                    await refreshList();
                }
            }
            return true;
        }

        /**
         * Rename a tag. The model's `write` regenerates the IMAP keyword and
         * migrates the flag on the server, so `reloadTags` picks up both the
         * new name and the new keyword.
         *
         * @async
         * @param {number} tagId
         * @param {string} newName
         */
        async function renameTag(tagId, newName) {
            const label = (newName || "").trim();
            if (!label) return;
            try {
                await orm.write("ow.mail.tag", [tagId], { name: label });
            } catch (e) {
                notification.add(_t("Could not rename tag: %s", e.message || e),
                    { type: "danger" });
                return;
            }
            await reloadTags();
        }

        // --- New-mail bus notifications ---
        bus_service.subscribe("ow_mail/new_mail", (payload) => {
            notification.add(payload.message, {
                title: payload.account_name || "New Mail",
                type: "info",
                sticky: false,
            });
            // Browser notification (requires permission)
            if (typeof Notification !== "undefined" && Notification.permission === "granted") {
                try {
                    new Notification(payload.account_name || "New Mail", {
                        body: payload.message,
                        icon: "/ow_mail/static/description/icon.png",
                    });
                } catch {}
            }
            // State refresh is driven by the paired ow_mail/refresh event
        });
        // --- Silent mailbox refresh driven by the server cron ---
        // Coalesce refreshes: the bus replays every missed `ow_mail/refresh`
        // in one burst when a tab reconnects after sleeping. Running one
        // bootstrap() per event floods the server (hundreds of RPC in seconds).
        // Debounce to a single refresh, with at most one in flight and one
        // pending queued behind it.
        let _refreshTimer = null;
        let _refreshing = false;
        let _refreshAgain = false;
        const REFRESH_DEBOUNCE_MS = 2000;
        function scheduleRefresh() {
            clearTimeout(_refreshTimer);
            _refreshTimer = setTimeout(async () => {
                _refreshTimer = null;
                if (_refreshing) {
                    _refreshAgain = true;
                    return;
                }
                _refreshing = true;
                try {
                    await bootstrap();
                } catch {
                    // Transient failure: the next cron refresh will retry.
                } finally {
                    _refreshing = false;
                }
                if (_refreshAgain) {
                    _refreshAgain = false;
                    scheduleRefresh();
                }
            }, REFRESH_DEBOUNCE_MS);
        }
        bus_service.subscribe("ow_mail/refresh", () => {
            scheduleRefresh();
        });
        // Request browser notification permission on first load
        if (typeof Notification !== "undefined" && Notification.permission === "default") {
            Notification.requestPermission();
        }
        // Warn before the page unloads while a compose window has unsaved
        // changes — the floating composer has no other recovery path.
        if (typeof window !== "undefined") {
            window.addEventListener("beforeunload", (ev) => {
                if (state.composeWindows.some((w) => w.dirty)) {
                    ev.preventDefault();
                    ev.returnValue = "";
                }
            });
        }

        return {
            state, bootstrap, refreshList, selectFolder, selectTag, selectSmart,
            setFilter, setSearch, searchAll, setSort,
            createTag, deleteTag, renameTag, setTagColor, setMessageTags,
            toggleThreadView, loadThread, goToPage, loadMore,
            openMessage, editDraft, sync, runAction, archiveMessages, openCompose, closeCompose, sendCompose, saveDraft,
            autosaveDraft, discardAutosavedDraft, savePrefs,
            moveSelection, openReply, openForward,
            archiveSelected, deleteSelected, toggleStarSelected, toggleReadSelected,
            focusSearch, goAllMailboxes, goInbox, addInviteToCalendar,
            recordPrefill, recordAttach, recordModels,
            createFolder, renameFolder, moveFolder, deleteFolder, emptyFolder,
            subscribeFolder, fetchQuota,
            setView, loadContacts, createContact, updateContact, deleteContact,
            suggestRecipients, touchRecipients, selectContact, clearSelection,
            msgKey,
        };
    },
};

registry.category("services").add("ow_mail", owMailService);
