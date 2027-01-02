from collections import Counter

from odoo import _, api, fields, models

FEW_DAYS = 3


class WafGoLive(models.TransientModel):
    _name = "waf.go.live"
    _description = "Switch the Firewall to Enforce"

    days = fields.Integer(string="Days Learned", readonly=True)
    request_count = fields.Integer(
        string="Requests That Would Be Blocked", readonly=True)
    ip_count = fields.Integer(string="From Addresses", readonly=True)
    employee_ip_count = fields.Integer(
        string="Used by Employees", readonly=True)
    few_days = fields.Boolean(readonly=True)
    country_warning = fields.Char(readonly=True)
    rule_ids = fields.One2many("waf.go.live.rule", "wizard_id",
                               string="Most Frequent Rules", readonly=True)

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        first = self.env["waf.hit"].search(
            [("mode", "=", "learning")], order="id", limit=1)
        days = (fields.Datetime.now() - first.create_date).days if first else 0
        Suggest = self.env["waf.allow.suggest"]
        ips, rules = set(), Counter()
        for ip, _country, rule, count in Suggest._would_block():
            rules[rule or ""] += count
            if ip:
                ips.add(ip)
        vals.update({
            "days": days,
            "few_days": days < FEW_DAYS,
            "country_warning": self.env["waf.config"].get_singleton()
            .own_country_warning,
            "request_count": sum(rules.values()),
            "ip_count": len(ips),
            "employee_ip_count": len(Suggest._employees(list(ips))),
            "rule_ids": [
                fields.Command.create({"name": name, "request_count": count})
                for name, count in rules.most_common(5)],
        })
        return vals

    def action_go_live(self):
        self.ensure_one()
        self.env["waf.config"].get_singleton().mode = "enforce"
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("The firewall is live"),
                "message": _("Matching requests are now blocked."),
                "type": "success",
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    def action_suggest(self):
        return self.env["waf.config"].get_singleton().action_suggest_allow()


class WafGoLiveRule(models.TransientModel):
    _name = "waf.go.live.rule"
    _description = "Rule That Would Block"

    wizard_id = fields.Many2one("waf.go.live", ondelete="cascade")
    name = fields.Char(string="Rule", readonly=True)
    request_count = fields.Integer(string="Requests", readonly=True)
