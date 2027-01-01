import ipaddress
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

MAX_LINES = 200
# what Enforce would have refused; manual blocks are refused in every mode
WOULD_BLOCK = [("mode", "=", "learning"), ("action", "=", "block"),
               ("blocked", "=", False)]


class WafAllowSuggest(models.TransientModel):
    _name = "waf.allow.suggest"
    _description = "Suggest Addresses to Allow"

    days = fields.Selection(
        [("30", "30 days"), ("365", "1 year"), ("0", "No end date")],
        string="Allow For", required=True, default="365")
    line_ids = fields.One2many("waf.allow.suggest.line", "wizard_id")

    @api.model
    def _employees(self, ips):
        """Names of the employees who logged in from each of these addresses.

        sudo: a firewall manager may not read other users' devices. Only names
        come out, and the caller has read the traffic log as itself.
        """
        names = {}
        for ip, user in self.env["res.device.log"].sudo()._read_group(
                [("ip_address", "in", ips), ("user_id.share", "=", False)],
                ["ip_address", "user_id"]):
            names.setdefault(ip, []).append(user.name)
        return names

    @api.model
    def _is_public(self, ip):
        try:
            return ipaddress.ip_address(ip).is_global
        except ValueError:
            return False

    @api.model
    def _would_block(self):
        """(ip, country, rule, count) of what Enforce would refuse, without
        the addresses that have been allowed since."""
        allowed = self.env["waf.ip.entry"]._allowed_networks()
        skip = {}
        rows = []
        for row in self.env["waf.hit"]._read_group(
                WOULD_BLOCK, ["ip", "country", "rule_name"], ["__count"],
                order="__count desc"):
            ip = row[0]
            if ip not in skip:
                try:
                    address = ipaddress.ip_address(ip or "")
                    skip[ip] = any(address in network for network in allowed)
                except ValueError:
                    skip[ip] = False
            if not skip[ip]:
                rows.append(row)
        return rows

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        found = {}
        for ip, country, rule, count in self._would_block():
            if not ip:
                continue
            row = found.setdefault(ip, {
                "ip": ip, "country": country, "rules": [],
                "request_count": 0})
            row["request_count"] += count
            row["rules"].append(rule or "")
        employees = self._employees(list(found))
        rows = []
        for ip, row in found.items():
            names = employees.get(ip, [])
            rows.append(dict(
                row, rules=", ".join(row["rules"][:3]),
                employees=", ".join(names[:3]) + (
                    " +%d" % (len(names) - 3) if len(names) > 3 else ""),
                # the suggestion itself: only who is known to work here. An
                # internal address can be a proxy that everybody comes through
                selected=bool(names) and self._is_public(ip)))
        rows.sort(key=lambda row: (not row["selected"],
                                   -row["request_count"]))
        vals["line_ids"] = [fields.Command.create(row)
                            for row in rows[:MAX_LINES]]
        return vals

    def action_allow(self):
        self.ensure_one()
        lines = self.line_ids.filtered("selected")
        if not lines:
            raise UserError(_("Select at least one address."))
        days = int(self.days)
        expires = days and fields.Datetime.now() + timedelta(days=days)
        self.env["waf.ip.entry"].create([{
            "network": line.ip,
            "kind": "allow",
            "reason": _("Allowed from learning mode%s",
                        ": %s" % line.employees if line.employees else ""),
            "expires": expires,
        } for line in lines])
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Allow list updated"),
                "message": _("%d address(es) added.", len(lines)),
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }


class WafAllowSuggestLine(models.TransientModel):
    _name = "waf.allow.suggest.line"
    _description = "Address to Allow"

    wizard_id = fields.Many2one("waf.allow.suggest", ondelete="cascade")
    selected = fields.Boolean(string="Allow")
    ip = fields.Char(string="IP", required=True)
    country = fields.Char()
    employees = fields.Char(string="Logged In From Here")
    rules = fields.Char()
    request_count = fields.Integer(string="Requests")
