"""Security events: critical changes made INSIDE Odoo, by whoever is already in.

How a change is detected: the hooks at the bottom only remember the state from
before the change. Just before the transaction commits, _record_changes()
compares that with the database and writes the events. So one import gives one
event instead of a thousand, and what was rolled back (the "Test" button of an
import, a failed save) gives none: core clears the pre-commit data together
with the savepoint.

Changes made while modules load are skipped: their data files create users'
rights, scheduled actions and server actions by the dozen.
"""
import html
import logging
import re
from datetime import timedelta
from urllib.parse import urlsplit

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

PENDING = "ow_shield.changes"
SEVERITY_RANK = {"medium": 1, "high": 2, "critical": 3}

RETENTION_DAYS = 365     # at least; an audit trail outlives the traffic log
MAX_LINES = 20           # detail lines per event
FLOOD_WINDOW = 15        # minutes
FLOOD_MAX = 10           # alerts per kind inside the window

BANK_FIELDS = ("acc_number", "partner_id", "allow_out_payment")
ACTION_FIELDS = ("state", "code", "webhook_url")

SUSPICIOUS_CODE = [
    ("connects to another server",
     re.compile(r"\brequests\b|\burllib|\bhttp\.client|\bsocket\b|https?://")),
    ("runs raw SQL", re.compile(r"\bcr\.execute\b")),
    ("touches users or access rights",
     re.compile(r"res\.users|res\.groups|\bgroups?_ids?\b|group_system"
                r"|group_erp_manager")),
    ("touches credentials or system parameters",
     re.compile(r"passw|api_?key|totp|ir\.config_parameter", re.IGNORECASE)),
    ("hides or builds code",
     re.compile(r"base64|b64decode|\bexec\b|\beval\b|\bcompile\b"
                r"|__\w+__|\\x[0-9a-fA-F]{2}|\bchr\(")),
]


def _clean(value, limit=120):
    """One bounded line of text from a user-controlled value."""
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def _mask_account(number):
    """Enough to recognise an account by, not enough to copy it."""
    number = re.sub(r"\W", "", number or "")
    if len(number) <= 8:
        return "…" + number[-2:]
    return "%s…%s" % (number[:2], number[-4:])


class WafEvent(models.Model):
    _name = "waf.event"
    _description = "OW Shield Security Event"
    _order = "id desc"

    kind = fields.Selection(
        [("admin", "Administrator rights"),
         ("api_key", "API key"),
         ("bank", "Bank account"),
         ("automation", "Automation"),
         ("export", "Data export"),
         ("login", "Login"),
         ("password", "Leaked password"),
         ("shield", "OW Shield settings")],
        required=True, readonly=True, index=True)
    severity = fields.Selection(
        [("medium", "Medium"), ("high", "High"), ("critical", "Critical")],
        required=True, readonly=True)
    name = fields.Char(string="Event", required=True, readonly=True)
    detail = fields.Text(readonly=True)
    user_id = fields.Many2one("res.users", string="By", readonly=True,
                              ondelete="set null")
    login = fields.Char(readonly=True, help="Login at the time of the event.")
    ip = fields.Char(string="IP", readonly=True)
    notified = fields.Boolean(string="Alert Sent", readonly=True)

    # --------------------------------------------------------- collecting

    @api.model
    def _pending(self):
        """This transaction's collected changes, or None while loading."""
        if not self.env.registry.ready:
            return None
        precommit = self.env.cr.precommit
        if PENDING not in precommit.data:
            precommit.data[PENDING] = {
                "admins": None, "api_key": [], "bank": {}, "automation": {},
                "export": {}}
            # an empty context: a caller's default_* keys must not end up in
            # the event or in the mail
            recorder = self.sudo().with_context({})
            precommit.add(recorder._record_changes)
        return precommit.data[PENDING]

    @api.model
    def _admin_ids(self):
        group = self.env.ref("base.group_erp_manager")
        return set(self.env["res.users"].sudo().with_context({}).search(
            [("all_group_ids", "in", group.ids), ("active", "=", True)]).ids)

    @api.model
    def _before_rights_change(self):
        pending = self._pending()
        if pending is not None and pending["admins"] is None:
            pending["admins"] = self._admin_ids()

    @api.model
    def _before_write(self, kind, records, names):
        pending = self._pending()
        if pending is not None:
            for record in records.sudo():
                if record.id not in pending[kind]:
                    pending[kind][record.id] = tuple(
                        record[name] for name in names)

    @api.model
    def _after_create(self, kind, records):
        pending = self._pending()
        if pending is not None:
            for record in records:
                pending[kind].setdefault(record.id, None)

    # ---------------------------------------------------------- recording

    def _record_changes(self):
        pending = self.env.cr.precommit.data.pop(PENDING, None)
        if not pending:
            return
        # outside the try: entering the savepoint flushes, and an error of the
        # user's own transaction must reach the user unchanged
        savepoint = self.env.cr.savepoint()
        try:
            with savepoint:
                cfg = self.env["waf.config"].get_singleton()
                for enabled, build in (
                        (cfg.watch_admins, self._admin_event),
                        (cfg.watch_api_keys, self._api_key_event),
                        (cfg.watch_banks, self._bank_event),
                        (cfg.watch_automations, self._automation_event),
                        (cfg.watch_exports, self._export_event)):
                    event = enabled and build(pending, cfg)
                    if event:
                        self._log(*event)
        except Exception:
            # watching must never break the work that is being watched
            _logger.exception("OW Shield: could not record security events")

    def _admin_event(self, pending, cfg):
        if pending["admins"] is None:
            return None
        users = self.env["res.users"].browse(
            sorted(self._admin_ids() - pending["admins"]))
        if not users:
            return None
        return ("admin", "critical",
                "New administrator" if len(users) == 1
                else "%d new administrators" % len(users),
                ["%s (%s)" % (_clean(u.name), _clean(u.login))
                 for u in users])

    def _api_key_event(self, pending, cfg):
        keys = self.env["res.users.apikeys"].browse(
            pending["api_key"]).exists()
        if not keys:
            return None
        admins = self._admin_ids()
        return ("api_key",
                "critical" if admins & set(keys.user_id.ids) else "high",
                "New API key" if len(keys) == 1
                else "%d new API keys" % len(keys),
                ["%s, for %s%s, %s" % (
                    _clean(key.name), _clean(key.user_id.login),
                    " (administrator)" if key.user_id.id in admins else "",
                    "valid until %s" % key.expiration_date.date()
                    if key.expiration_date else "never expires")
                 for key in keys])

    def _bank_event(self, pending, cfg):
        lines, severity = [], "medium"
        banks = self.env["res.partner.bank"].browse(pending["bank"]).exists()
        for bank in banks:
            old = pending["bank"][bank.id]
            who = _clean(bank.partner_id.display_name)
            number = _mask_account(bank.acc_number)
            if old is None:
                # an untrusted new account is everyday work (bank statements
                # create them): logged, but by default no alert
                lines.append("%s: %s added%s" % (
                    who, number,
                    ", trusted for payments" if bank.allow_out_payment
                    else ""))
                if bank.allow_out_payment:
                    severity = "high"
                continue
            old_number, old_partner, old_trust = old
            changes = []
            if (old_number or "") != (bank.acc_number or ""):
                changes.append("%s changed to %s" % (
                    _mask_account(old_number), number))
            if old_partner != bank.partner_id:
                changes.append("%s moved from %s" % (
                    number, _clean(old_partner.exists().display_name)))
            if bank.allow_out_payment and not old_trust:
                changes.append("%s now trusted for payments" % number)
            if changes:
                severity = "high"
            elif old_trust and not bank.allow_out_payment:
                changes.append("%s no longer trusted for payments" % number)
            if changes:
                lines.append("%s: %s" % (who, ", ".join(changes)))
        if not lines:
            return None
        return ("bank", severity,
                "Bank account changed" if len(lines) == 1
                else "%d bank accounts changed" % len(lines), lines)

    def _automation_event(self, pending, cfg):
        lines, severity = [], "medium"
        actions = self.env["ir.actions.server"].browse(
            pending["automation"]).exists()
        for action in actions:
            old = pending["automation"][action.id]
            if old == tuple(action[name] for name in ACTION_FIELDS):
                continue
            verb = "added" if old is None else "changed"
            if action.state == "code" and (action.code or "").strip():
                reasons = [label for label, pattern in SUSPICIOUS_CODE
                           if pattern.search(action.code)]
                if reasons:
                    severity = "high"
                lines.append("%s: Python code %s%s" % (
                    _clean(action.name), verb,
                    " (%s)" % ", ".join(reasons) if reasons else ""))
            elif action.state == "webhook":
                severity = "high"
                # the host only: the address itself may hold a secret
                try:
                    host = urlsplit(action.webhook_url or "").hostname
                except ValueError:
                    host = None
                lines.append("%s: webhook %s, sends data to %s" % (
                    _clean(action.name), verb, _clean(host or "?")))
        if not lines:
            return None
        return ("automation", severity,
                "Suspicious automation" if severity == "high"
                else "Automation with code changed", lines)

    def _export_event(self, pending, cfg):
        if not pending["export"]:
            return None
        total = sum(count for count, _names in pending["export"].values())
        limit = cfg.export_alert_rows
        return ("export", "high" if 0 < limit <= total else "medium",
                "Data export of %d records" % total,
                ["%s: %d records (%s)" % (
                    model, count, _clean(", ".join(sorted(names)), 300))
                 for model, (count, names) in pending["export"].items()])

    # --------------------------------------------------- storing, alerting

    @api.model
    def _instance_line(self):
        base = self.env["ir.config_parameter"].sudo().get_param(
            "web.base.url", "")
        return "Server: %s" % (urlsplit(base).hostname or self.env.cr.dbname)

    @api.model
    def _log(self, kind, severity, name, lines):
        """Store one event and alert when it is severe enough."""
        cfg = self.env["waf.config"].sudo().get_singleton()
        if len(lines) > MAX_LINES:
            lines = lines[:MAX_LINES] + [
                "… and %d more" % (len(lines) - MAX_LINES)]
        user = self.env.user.sudo()
        ip = self.env["res.users"]._waf_login_ip() or ""
        notify = (SEVERITY_RANK[severity]
                  >= SEVERITY_RANK[cfg.change_alert_level])
        recent = 0
        if notify:
            recent = self.sudo().search_count([
                ("kind", "=", kind), ("notified", "=", True),
                ("create_date", ">=", fields.Datetime.now()
                 - timedelta(minutes=FLOOD_WINDOW))])
            notify = recent < FLOOD_MAX
        event = self.sudo().create({
            "kind": kind,
            "severity": severity,
            "name": name,
            "detail": "\n".join(lines),
            "user_id": user.id,
            "login": user.login,
            "ip": ip,
            "notified": notify,
        })
        if notify:
            facts = lines + [
                "By: %s (%s)%s" % (_clean(user.name), _clean(user.login),
                                   ", from %s" % ip if ip else ""),
                self._instance_line()]
            if recent == FLOOD_MAX - 1:
                facts.append(
                    "Many alerts of this kind: the next ones are only "
                    "recorded, for up to %d minutes. See OW Shield > Logs > "
                    "Security Events." % FLOOD_WINDOW)
            cfg._notify_admins(
                subject="OW Shield: %s" % name,
                body="<p>%s</p>" % "<br/>".join(
                    html.escape(fact) for fact in facts),
                chat="\n".join(facts), severity=severity)
        return event

    @api.model
    def _log_settings_change(self, lines):
        """Weakened protection. Call this BEFORE the change is written, so the
        alert still goes to the old address and the old channels."""
        if self.env.registry.ready:
            self.sudo().with_context({})._log(
                "shield", "high", "Protection settings changed", lines)

    @api.model
    def _prune(self, traffic_days):
        cutoff = fields.Datetime.now() - timedelta(
            days=max(RETENTION_DAYS, traffic_days))
        return self.sudo().search([("create_date", "<", cutoff)]).unlink()


# ------------------------------------------------------------------- hooks

class ResGroups(models.Model):
    _inherit = "res.groups"

    _WAF_MEMBER_FIELDS = {"user_ids", "all_user_ids", "implied_ids",
                          "implied_by_ids"}

    @api.model_create_multi
    def create(self, vals_list):
        self.env["waf.event"]._before_rights_change()
        return super().create(vals_list)

    def write(self, vals):
        if self._WAF_MEMBER_FIELDS & vals.keys():
            self.env["waf.event"]._before_rights_change()
        return super().write(vals)


class ResUsersApikeys(models.Model):
    _inherit = "res.users.apikeys"

    def _generate(self, scope, name, expiration_date):
        key = super()._generate(scope, name, expiration_date)
        # auth_totp's trusted devices inherit this model and this method
        if self._name == "res.users.apikeys":
            pending = self.env["waf.event"]._pending()
            if pending is not None:
                # raw SQL in core, which does not return the id
                self.env.cr.execute(
                    "SELECT max(id) FROM res_users_apikeys "
                    "WHERE user_id = %s", (self.env.uid,))
                pending["api_key"].append(self.env.cr.fetchone()[0])
        return key


class ResPartnerBank(models.Model):
    _inherit = "res.partner.bank"

    @api.model_create_multi
    def create(self, vals_list):
        banks = super().create(vals_list)
        self.env["waf.event"]._after_create("bank", banks)
        return banks

    def write(self, vals):
        if vals.keys() & {*BANK_FIELDS, "sanitized_acc_number"}:
            self.env["waf.event"]._before_write("bank", self, BANK_FIELDS)
        return super().write(vals)


class IrActionsServer(models.Model):
    # scheduled actions and automation rules keep their code here as well
    _inherit = "ir.actions.server"

    @api.model_create_multi
    def create(self, vals_list):
        actions = super().create(vals_list)
        self.env["waf.event"]._after_create("automation", actions)
        return actions

    def write(self, vals):
        if vals.keys() & set(ACTION_FIELDS):
            self.env["waf.event"]._before_write(
                "automation", self, ACTION_FIELDS)
        return super().write(vals)


class Base(models.AbstractModel):
    _inherit = "base"

    def export_data(self, fields_to_export):
        result = super().export_data(fields_to_export)
        pending = self.env["waf.event"]._pending() if self else None
        if pending is not None:
            count, names = pending["export"].get(self._name, (0, set()))
            pending["export"][self._name] = (
                count + len(self), names | set(fields_to_export))
        return result
