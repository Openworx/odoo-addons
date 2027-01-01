from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.waf_alert_channel import DeliveryError

STEPS = ["alerts", "address", "blocklists", "logins", "start"]
REMIND_DAYS = 7

# field -> sources; only used as Log only, so nobody is refused by them yet
SPAMHAUS = ("blocklist_spamhaus_drop_v4", "blocklist_spamhaus_drop_v6")
SUGGESTED = {
    "use_firehol": (
        "FireHOL level 1",
        "https://iplists.firehol.org/files/firehol_level1.netset"),
    "use_cins": (
        "CINS Army", "https://cinsscore.com/list/ci-badguys.txt"),
}


class WafSetup(models.TransientModel):
    _name = "waf.setup"
    _description = "OW Shield Setup"

    step = fields.Selection(
        [("alerts", "Alerts"), ("address", "Your Address"),
         ("blocklists", "Blocklists"), ("logins", "Logins"),
         ("start", "Start")], required=True, default="alerts")

    channel_names = fields.Char(readonly=True)
    email = fields.Char(string="Send Alerts To")

    my_ip = fields.Char(string="Your Address", readonly=True)
    my_country = fields.Char(string="Country", readonly=True)
    my_ip_allowed = fields.Boolean(readonly=True)
    my_ip_unsure = fields.Boolean(readonly=True)
    allow_ip = fields.Boolean(string="Never Block This Address")
    allow_days = fields.Selection(
        [("30", "30 days"), ("365", "1 year"), ("0", "No end date")],
        string="For", required=True, default="30")

    use_spamhaus = fields.Boolean(string="Spamhaus DROP")
    use_firehol = fields.Boolean(string="FireHOL Level 1")
    use_cins = fields.Boolean(string="CINS Army")

    watch_logins = fields.Boolean(string="Logins From a New Country")
    check_leaked_passwords = fields.Boolean(
        string="Leaked Administrator Passwords")
    country_source = fields.Selection(
        selection=lambda self: self.env["waf.config"]._fields[
            "country_source"]._description_selection(self.env),
        string="Country Database", required=True)
    maxmind_account = fields.Char(string="MaxMind Account ID")
    maxmind_key = fields.Char(string="MaxMind License Key")
    server_country_db = fields.Boolean(readonly=True)

    mode = fields.Char(readonly=True)
    remind = fields.Boolean(string="Remind Me to Go Live", default=True)

    @api.model
    def _blocklists(self, name):
        """The existing lists behind one checkbox."""
        if name == "use_spamhaus":
            found = self.env["waf.blocklist"]
            for xmlid in SPAMHAUS:
                found |= self.env.ref("ow_shield." + xmlid)
            return found
        return self.env["waf.blocklist"].search(
            [("url", "=", SUGGESTED[name][1])])

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        cfg = self.env["waf.config"].get_singleton()
        first = not cfg.setup_done
        emails = self.env["waf.alert.channel"]._email_channels()
        ip = cfg._client_ip()
        code = cfg._country_of(ip)
        vals.update({
            "channel_names": ", ".join(emails.mapped("email")),
            "email": False if emails else self.env.user.email,
            "my_ip": ip,
            "my_country": self.env["res.country"].search(
                [("code", "=", code)]).name if code else False,
            "my_ip_allowed": self.env["waf.ip.entry"]._is_allowed(ip),
            "my_ip_unsure": cfg._may_be_proxy(ip),
            "allow_ip": not cfg._may_be_proxy(ip),
            "watch_logins": first or cfg.watch_logins,
            "check_leaked_passwords": first or cfg.check_leaked_passwords,
            "country_source": "dbip"
            if first and cfg.country_source == "none" and cfg.geoip_missing
            else cfg.country_source,
            "maxmind_account": cfg.maxmind_account,
            "maxmind_key": cfg.maxmind_key,
            "server_country_db": cfg.country_source == "none"
            and not cfg.geoip_missing,
            "mode": cfg.mode,
        })
        for name in ("use_spamhaus", "use_firehol", "use_cins"):
            lists = self._blocklists(name)
            vals[name] = (first and name == "use_spamhaus") or (
                bool(lists) and all(a != "off" for a in
                                    lists.mapped("action")))
        return vals

    # --------------------------------------------------------- navigation

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "name": _("Set Up OW Shield"),
            "res_model": self._name,
            "res_id": self.id,
            "views": [(False, "form")],
            "target": "new",
        }

    def _check_step(self):
        """Say what is wrong in the step itself, not at the end."""
        if self.step == "alerts" and self.email \
                and not self.env["waf.alert.channel"]._are_emails(self.email):
            raise UserError(_(
                "Enter a valid e-mail address, or several separated by "
                "commas."))
        if self.step == "logins" and self.country_source == "maxmind" \
                and not self.env["waf.config"]._is_maxmind_login(
                    self.maxmind_account, self.maxmind_key):
            raise UserError(_(
                "Enter your MaxMind account ID (a number) and license key, "
                "or choose DB-IP, which needs no account."))

    def action_next(self):
        self.ensure_one()
        self._check_step()
        self.step = STEPS[min(STEPS.index(self.step) + 1, len(STEPS) - 1)]
        return self._reopen()

    def action_back(self):
        self.ensure_one()
        self.step = STEPS[max(STEPS.index(self.step) - 1, 0)]
        return self._reopen()

    def action_test_email(self):
        self.ensure_one()
        if not self.email:
            raise UserError(_("Enter a valid e-mail address."))
        self._check_step()
        channel = self.env["waf.alert.channel"].new(
            {"name": _("E-mail"), "kind": "email", "email": self.email})
        try:
            channel._post("OW Shield: test message",
                          "Alerts of this Odoo server arrive here.\n"
                          + self.env["waf.event"]._instance_line(), "medium")
        except DeliveryError as error:
            kind, message = "danger", str(error)
        else:
            kind, message = "success", _("The test message was sent.")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"title": _("Alerts"), "message": message, "type": kind,
                       "next": self._reopen()},
        }

    # ------------------------------------------------------------- finish

    def action_finish(self):
        """Nothing is changed before this button."""
        self.ensure_one()
        cfg = self.env["waf.config"].get_singleton()
        if self.email:
            self.env["waf.alert.channel"].create(
                {"name": _("E-mail"), "kind": "email", "email": self.email})
        self._allow_address()
        self._use_blocklists()
        vals = {
            "watch_logins": self.watch_logins,
            "check_leaked_passwords": self.check_leaked_passwords,
            "country_source": self.country_source,
            "setup_done": True,
        }
        if self.country_source == "maxmind":
            vals.update(maxmind_account=self.maxmind_account,
                        maxmind_key=self.maxmind_key)
        if cfg.mode == "off":
            vals["mode"] = "learning"
        if cfg.mode != "enforce":
            vals["go_live_reminder"] = self.remind and (
                fields.Date.context_today(self) + timedelta(days=REMIND_DAYS))
        # without a real change nothing is downloaded again
        cfg.write({name: value for name, value in vals.items()
                   if cfg[name] != value})
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("OW Shield is set up"),
                "message": _("The firewall blocks attacks.")
                if cfg.mode == "enforce" else
                _("The firewall is learning: it logs, and blocks nothing "
                  "yet."),
                "type": "success",
                "next": dict(
                    self.env["ir.actions.act_window"]._for_xml_id(
                        "ow_shield.action_waf_config"), target="main"),
            },
        }

    def _allow_address(self):
        Entry = self.env["waf.ip.entry"]
        # asked again: the address the visitor has now, not a stored one
        ip = self.env["waf.config"]._client_ip()
        if not self.allow_ip or not ip or Entry._is_allowed(ip):
            return
        days = int(self.allow_days)
        Entry.create({
            "network": ip,
            "kind": "allow",
            "reason": _("Own address, from the setup: %s", self.env.user.name),
            "expires": days and fields.Datetime.now() + timedelta(days=days),
        })

    def _use_blocklists(self):
        for name in ("use_spamhaus", "use_firehol", "use_cins"):
            if not self[name]:
                continue        # switching one off is done on the list itself
            lists = self._blocklists(name)
            if lists:
                lists.filtered(lambda l: l.action == "off").action = "log"
            else:
                title, url = SUGGESTED[name]
                lists.create({"name": title, "url": url, "action": "log",
                              "refresh_hours": 24})
