"""What a successful login tells: from which country, with which password."""
import logging
from datetime import timedelta

from odoo import api, fields, models

from ..core import leaked

_logger = logging.getLogger(__name__)

TRAVEL_WINDOW = timedelta(hours=2)
TOUCH_EVERY = timedelta(minutes=10)     # not a write for every RPC login
KEEP = timedelta(days=365)
REMIND_AFTER = timedelta(days=7)


def _country_of(ip):
    from ..core import middleware  # deferred: models <-> core cycle
    return middleware._geo_country(ip)


class WafLoginCountry(models.Model):
    _name = "waf.login.country"
    _description = "Country a User Logged In From"
    _order = "last_seen desc, id desc"
    _rec_name = "code"

    _user_code_uniq = models.Constraint(
        "unique(user_id, code)", "One row per user and country.")

    user_id = fields.Many2one("res.users", required=True, readonly=True,
                              ondelete="cascade")
    code = fields.Char(required=True, readonly=True)
    last_seen = fields.Datetime(required=True, readonly=True)

    @api.model
    def _seed(self, user):
        """Start from the addresses Odoo already recorded for this user, so
        that the first login after installing is not a blind spot."""
        last_seen = {}
        for ip, seen in self.env["res.device.log"]._read_group(
                [("user_id", "=", user.id), ("ip_address", "!=", False)],
                ["ip_address"], ["last_activity:max"],
                order="last_activity:max desc", limit=500):
            code = _country_of(ip)
            if code and seen:
                last_seen.setdefault(code, seen)
        return self.create([
            {"user_id": user.id, "code": code, "last_seen": seen}
            for code, seen in last_seen.items()])

    @api.model
    def _names(self, codes):
        names = dict(self.env["res.country"].search(
            [("code", "in", codes)]).mapped(lambda c: (c.code, c.name)))
        return ", ".join(names.get(code, code) for code in codes)

    @api.model
    def _note_login(self, user, code):
        """Remember the country; report one that is new for this user, and two
        countries too shortly after each other to travel between."""
        now = fields.Datetime.now()
        known = self.search([("user_id", "=", user.id)]) or self._seed(user)
        known = known.sorted("last_seen", reverse=True)
        current = known.filtered(lambda row: row.code == code)
        last = known[:1]
        if current and current == last \
                and now - current.last_seen < TOUCH_EVERY:
            return
        if last and last != current and (
                not current or now - last.last_seen < TRAVEL_WINDOW):
            minutes = max(0, int((now - last.last_seen).total_seconds() // 60))
            lines = ["Country: %s" % self._names([code]),
                     "Previous login: %s, %s" % (
                         self._names([last.code]),
                         "%d minutes earlier" % minutes if minutes < 120
                         else "%d hours earlier" % (minutes // 60)
                         if minutes < 2880
                         else "%d days earlier" % (minutes // 1440))]
            if current:
                severity, title = "medium", "Login from two countries at once"
            else:
                severity = ("critical" if user.has_group(
                    "base.group_erp_manager") else "high")
                title = "Login from a new country"
                lines.append("Used before: %s" % self._names(
                    known[:10].mapped("code")))
            self.env["waf.event"].with_user(user)._log(
                "login", severity, title, lines)
        if current:
            current.last_seen = now
        else:
            self.create({"user_id": user.id, "code": code, "last_seen": now})

    @api.model
    def _prune(self):
        self.search([("last_seen", "<", fields.Datetime.now() - KEEP)]
                    ).unlink()


class ResUsers(models.Model):
    _inherit = "res.users"

    def authenticate(self, credential, user_agent_env):
        auth_info = super().authenticate(credential, user_agent_env)
        # outside the try: entering the savepoint flushes, and an error of
        # the login's own transaction must not be hidden
        savepoint = self.env.cr.savepoint()
        try:
            with savepoint:
                self._waf_watch_login(credential, auth_info)
        except Exception:
            # watching must never break a login
            _logger.exception("OW Shield: could not check a login")
        return auth_info

    def _waf_watch_login(self, credential, auth_info):
        # sudo: logins run as the public user, without any right to the
        # settings, the user or the countries read here
        cfg = self.env["waf.config"].sudo().get_singleton()
        if not (cfg.watch_logins or cfg.check_leaked_passwords):
            return
        user = self.env["res.users"].sudo().browse(auth_info["uid"])
        if user.share:
            return
        ip = self._waf_login_ip()
        code = _country_of(ip) if cfg.watch_logins else None
        if code:
            self.env["waf.login.country"].sudo()._note_login(user, code)
        # an API key and a directory (LDAP) password are not Odoo passwords
        if (cfg.check_leaked_passwords and credential.get("password")
                and auth_info.get("auth_method") == "password"
                and user.has_group("base.group_erp_manager")):
            dbname, uid = self.env.cr.dbname, user.id
            digest = leaked.sha1(credential["password"])
            self.env.cr.postcommit.add(
                lambda: leaked.start(dbname, uid, digest, ip))

    def _waf_report_leaked_password(self, times):
        """Called by core/leaked with the administrator as current user."""
        # sudo: an administrator need not be a firewall manager
        Event = self.env["waf.event"]
        if Event.sudo().search_count([
                ("kind", "=", "password"), ("user_id", "=", self.env.uid),
                ("create_date", ">=", fields.Datetime.now() - REMIND_AFTER)],
                limit=1):
            return
        Event._log(
            "password", "critical", "Administrator uses a leaked password",
            ["This password occurs %d times in public data leaks." % times,
             "Choose a new one, here and everywhere else it is used, and "
             "turn on two-factor authentication."])
