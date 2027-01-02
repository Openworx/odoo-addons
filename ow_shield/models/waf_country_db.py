"""Where the country of a visitor comes from, and keeping that up to date."""
import logging
from datetime import datetime, timedelta, timezone

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from ..core import countrydb

_logger = logging.getLogger(__name__)

MAXMIND_EVERY = timedelta(days=7)
MIN_INTERVAL = timedelta(hours=1)
PUBLISH_DAYS = 7        # DB-IP's file of this month may be that late
ALERT_AFTER = timedelta(days=7)


class WafConfig(models.Model):
    _inherit = "waf.config"

    country_source = fields.Selection(
        [("none", "Only the file set in odoo.conf"),
         ("dbip", "DB-IP (free, no account)"),
         ("maxmind", "MaxMind GeoLite2 (free account)")],
        string="Country Database", required=True, default="none",
        help="DB-IP and MaxMind: downloaded as a file to the data directory "
             "of this server and kept up to date. Nothing about your visitors "
             "is sent. Until the first download, and for any other use of "
             "GeoIP in Odoo, the server option geoip_country_db counts.")
    maxmind_account = fields.Char(string="MaxMind Account ID", copy=False)
    maxmind_key = fields.Char(string="MaxMind License Key", copy=False)
    country_db_info = fields.Char(string="Version in Use", readonly=True)
    country_db_path = fields.Char(
        string="File", compute="_compute_country_db_path")
    country_db_update = fields.Datetime(readonly=True)
    # DB-IP: the month of the file, which can be the one before the month in
    # which it was downloaded
    country_db_month = fields.Char(readonly=True)
    country_db_failing_since = fields.Datetime(readonly=True)
    country_db_alerted = fields.Boolean(readonly=True)
    country_db_error = fields.Char(string="Last Download Error", readonly=True)
    own_country_warning = fields.Char(compute="_compute_own_country_warning")

    @api.constrains("country_source", "maxmind_account", "maxmind_key")
    def _check_maxmind(self):
        for rec in self:
            if rec.country_source == "maxmind" and not rec._is_maxmind_login(
                    rec.maxmind_account, rec.maxmind_key):
                raise ValidationError(_(
                    "MaxMind needs your account ID (a number) and a license "
                    "key. Both are free at maxmind.com."))

    @api.model
    def _is_maxmind_login(self, account, key):
        """ASCII only: the web library cannot send anything else."""
        account, key = (account or "").strip(), (key or "").strip()
        return account.isascii() and account.isdigit() \
            and key.isascii() and bool(key)

    @api.depends("country_source", "country_db_update")
    def _compute_country_db_path(self):
        dbname = self.env.cr.dbname
        for rec in self:
            rec.country_db_path = rec.country_source != "none" \
                and countrydb.exists(dbname) and countrydb.path(dbname)

    @api.depends("country_mode", "country_ids", "trusted_proxies")
    def _compute_own_country_warning(self):
        for rec in self:
            rec.own_country_warning = rec._own_country_problem()

    def _own_country_problem(self):
        """Why the country list would refuse whoever is looking at it."""
        self.ensure_one()
        if self.country_mode not in ("allow", "deny"):
            return False
        if self.country_mode == "allow" and not self.country_ids:
            return _("No country is listed, so every visitor whose country is "
                     "known would be blocked, you included.")
        ip = self._client_ip()
        code = self._country_of(ip)
        listed = code in self.country_ids.mapped("code")
        if not code or listed == (self.country_mode == "allow") \
                or self.env["waf.ip.entry"]._is_allowed(ip):
            return False
        country = self.env["res.country"].search([("code", "=", code)])
        return _("You would block yourself: your address %(ip)s is in "
                 "%(country)s.", ip=ip, country=country.name or code)

    @api.model
    def _country_of(self, ip):
        from ..core import middleware  # deferred: models <-> core cycle
        return middleware._geo_country(ip, self.env.cr.dbname)

    def write(self, vals):
        moved = self.filtered(
            lambda rec: vals.get("country_source", rec.country_source)
            != rec.country_source)
        login = {"maxmind_account", "maxmind_key"} & vals.keys()
        result = super().write(vals)
        if moved:
            super(WafConfig, moved).write(dict.fromkeys((
                "country_db_info", "country_db_update", "country_db_month",
                "country_db_failing_since", "country_db_alerted",
                "country_db_error"), False))
            if "none" in moved.mapped("country_source"):
                dbname = self.env.cr.dbname
                self.env.cr.postcommit.add(lambda: countrydb.remove(dbname))
        if moved or login:
            self._trigger_country_db()
        return result

    @api.model
    def _trigger_country_db(self):
        # sudo: firewall managers may not touch scheduled actions; this only
        # asks our own one to run now instead of within a day
        cron = self.env.ref("ow_shield.ir_cron_waf_country_db",
                            raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()

    # ---------------------------------------------------------- refreshing

    @api.model
    def _cron_country_db(self):
        cfg = self.get_singleton()
        if cfg._country_db_due():
            cfg._refresh_country_db()

    def _country_db_due(self):
        self.ensure_one()
        if self.country_source == "none":
            return False
        now, updated = fields.Datetime.now(), self.country_db_update
        if not updated or self.country_db_error \
                or not countrydb.exists(self.env.cr.dbname):
            return True
        if self.country_source == "dbip":       # a new file every month
            return self.country_db_month != now.strftime("%Y-%m")
        return updated <= now - MAXMIND_EVERY

    def action_country_db_fetch(self):
        self.ensure_one()
        self.check_access("write")
        since = self.country_db_update \
            and fields.Datetime.now() - self.country_db_update
        if since and since < MIN_INTERVAL and not self.country_db_error \
                and countrydb.exists(self.env.cr.dbname):
            kind = "info"
            message = _("The country database was just downloaded.")
        else:
            self._refresh_country_db()
            if self.country_db_error:
                kind, message = "danger", self.country_db_error
            else:
                kind = "success"
                message = _("In use: %s", self.country_db_info)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"title": _("Country database"), "message": message,
                       "type": kind,
                       "next": {"type": "ir.actions.client",
                                "tag": "soft_reload"}},
        }

    def _refresh_country_db(self):
        self.ensure_one()
        now = fields.Datetime.now()
        # download first, write after: the row stays unlocked meanwhile
        try:
            content, month = self._download_country_db(now)
            if content is None:
                return
            name, built = countrydb.save(self.env.cr.dbname, content)
        except countrydb.CountryDbError as error:
            self._country_db_failed(str(error), now)
            return
        self.write({
            "country_db_info": "%s, %s" % (
                name, datetime.fromtimestamp(built, timezone.utc).date()),
            "country_db_update": now,
            "country_db_month": month,
            "country_db_failing_since": False,
            "country_db_alerted": False,
            "country_db_error": False,
        })

    def _download_country_db(self, now):
        """The new file and its month (DB-IP); no file when it is fine not to
        have one yet."""
        if self.country_source == "maxmind":
            return countrydb.download_maxmind(
                (self.maxmind_account or "").strip(),
                (self.maxmind_key or "").strip()), False
        try:
            return (countrydb.download_dbip(now.year, now.month),
                    now.strftime("%Y-%m"))
        except countrydb.NotPublished:
            if self.country_db_update \
                    and countrydb.exists(self.env.cr.dbname):
                if now.day > PUBLISH_DAYS:
                    raise
                return None, False
            last_month = now.replace(day=1) - timedelta(days=1)
            return (countrydb.download_dbip(last_month.year, last_month.month),
                    last_month.strftime("%Y-%m"))

    def _country_db_failed(self, message, now):
        since = self.country_db_failing_since
        self.write({"country_db_failing_since": since or now,
                    "country_db_error": message})
        _logger.warning("OW Shield: country database not refreshed: %s",
                        message)
        # once per outage, however often it is tried
        if since and since + ALERT_AFTER <= now \
                and not self.country_db_alerted:
            self.country_db_alerted = True
            text = ("The country database has not been refreshed for %d days. "
                    "Reason: %s" % ((now - since).days, message))
            self._notify_admins(
                subject="OW Shield: country database not refreshed",
                body=Markup("<p>%s</p>") % text, chat=text, severity="medium")
