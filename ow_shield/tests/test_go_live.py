from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestGoLive(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cfg = cls.env["waf.config"].get_singleton()
        cls.cfg.mode = "learning"
        cls.env["waf.hit"].search([]).unlink()
        cls.env["waf.ip.entry"].search([]).unlink()
        cls.manager = new_test_user(
            cls.env, "waf_live_mgr",
            groups="base.group_user,ow_shield.group_waf_manager")
        cls.staff = new_test_user(cls.env, "waf_live_staff", name="Anna")
        cls.portal = new_test_user(cls.env, "waf_live_portal",
                                   groups="base.group_portal")
        cls._hits("8.8.4.1", 5)                         # stranger
        cls._hits("8.8.4.2", 2, rule_name="Rule B")     # employee
        cls._hits("8.8.4.3", 3)                         # customer
        cls._hits("8.8.4.4", 4)                         # allowed already
        cls._hits("8.8.4.5", 9, action="log")
        cls._hits("8.8.4.6", 9, blocked=True)
        cls._hits("", 1)
        cls.env["waf.ip.entry"].create(
            {"network": "8.8.4.4/31", "kind": "allow"})
        now = fields.Datetime.now()
        cls.env["res.device.log"].create([{
            "session_identifier": "x" * 42, "user_id": user.id,
            "ip_address": ip, "platform": "linux", "browser": "firefox",
            "first_activity": now, "last_activity": now,
        } for user, ip in ((cls.staff, "8.8.4.2"), (cls.portal, "8.8.4.3"))])

    @classmethod
    def _hits(cls, ip, count, **vals):
        cls.env["waf.hit"].create([dict({
            "ip": ip, "country": "NL", "mode": "learning", "kind": "rule",
            "action": "block", "blocked": False, "rule_name": "Rule A",
        }, **vals) for _i in range(count)])

    def _wizard(self, model):
        return Form(self.env[model].with_user(self.manager))

    def test_01_go_live(self):
        form = self._wizard("waf.go.live")
        self.assertEqual(
            (form.request_count, form.ip_count, form.employee_ip_count,
             form.few_days), (11, 3, 1, True))
        wizard = form.save()
        self.assertEqual(
            wizard.rule_ids.mapped(lambda r: (r.name, r.request_count)),
            [("Rule A", 9), ("Rule B", 2)])
        self.assertEqual(self.cfg.mode, "learning", "not before the click")
        wizard.action_go_live()
        self.assertEqual(self.cfg.mode, "enforce")

    def test_02_suggestions(self):
        wizard = self._wizard("waf.allow.suggest").save()
        self.assertEqual(
            wizard.line_ids.mapped(
                lambda l: (l.ip, l.selected, l.employees or "")),
            [("8.8.4.2", True, "Anna"), ("8.8.4.1", False, ""),
             ("8.8.4.3", False, "")])
        wizard.action_allow()
        entry = self.env["waf.ip.entry"].search(
            [("network", "=", "8.8.4.2/32")])
        self.assertEqual((entry.kind, entry.source), ("allow", "manual"))
        self.assertIn("Anna", entry.reason)
        self.assertAlmostEqual(
            (entry.expires - fields.Datetime.now()).total_seconds() / 86400,
            365, places=2)
        self.assertNotIn("8.8.4.2", self._wizard("waf.allow.suggest").save()
                         .line_ids.mapped("ip"))
        form = self._wizard("waf.go.live")
        self.assertEqual((form.request_count, form.employee_ip_count), (9, 0))

    def test_06_only_what_still_blocks(self):
        """Tuning in learning mode shows in the numbers at once."""
        self.env["waf.hit"].search([]).unlink()
        rules = self.env["waf.rule"].create([{
            "name": name, "code": name, "category": "test",
            "pattern": "waf-none", "action": "block",
        } for name in ("waf-t-keep", "waf-t-log", "waf-t-off")])
        for rule in rules:
            self._hits("8.8.4.1", 1, rule_id=rule.id, rule_name=rule.name)
        policies = self.env["waf.endpoint.policy"].create([{
            "code": name, "name": name, "route_re": "^/waf-none$",
            "action": "block"} for name in ("waf-p", "waf-p long")])
        self._hits("8.8.4.1", 1, kind="endpoint", rule_name="waf-p (4 in 5 min)")
        self._hits("8.8.4.1", 1, kind="endpoint", rule_name="waf-p long")
        blocklist = self.env["waf.blocklist"].create({
            "name": "waf-l", "url": "https://example.com/l",
            "action": "block"})
        self._hits("8.8.4.1", 1, kind="blocklist", rule_name="listed in waf-l")
        self.cfg.write({"country_mode": "deny", "probe_action": "block",
                        "country_ids": [(6, 0, self.env.ref("base.nl").ids)]})
        self._hits("8.8.4.1", 1, kind="country", rule_name="country NL denied")
        self._hits("8.8.4.1", 1, kind="behaviour", rule_name="too many requests")

        def names():
            return sorted(row[2] for row in
                          self.env["waf.allow.suggest"]._would_block())
        self.assertEqual(len(names()), 8)
        rules[1].action = "log"
        rules[2].active = False
        policies[1].action = "log"
        blocklist.action = "log"
        self.cfg.write({"country_mode": "allow", "probe_action": "log"})
        self.assertEqual(names(), ["waf-p (4 in 5 min)", "waf-t-keep"])
        policies[0].active = False
        rules[0].action = "auto"
        self.assertEqual(names(), ["waf-t-keep"])

    def test_05_internal_address_is_not_selected(self):
        self.env["res.device.log"].search(
            [("ip_address", "=", "8.8.4.2")]).ip_address = "172.18.0.1"
        self._hits("172.18.0.1", 1)
        line = self._wizard("waf.allow.suggest").save().line_ids.filtered(
            lambda l: l.ip == "172.18.0.1")
        self.assertEqual((line.employees, line.selected), ("Anna", False))

    def test_03_no_end_date_and_nothing_selected(self):
        wizard = self._wizard("waf.allow.suggest").save()
        wizard.days = "0"
        wizard.line_ids.selected = False
        with self.assertRaises(UserError):
            wizard.action_allow()
        wizard.line_ids[1].selected = True
        wizard.action_allow()
        self.assertFalse(self.env["waf.ip.entry"].search(
            [("network", "=", "8.8.4.1/32")]).expires)

    def test_04_only_for_firewall_managers(self):
        for model in ("waf.go.live", "waf.allow.suggest"):
            with self.subTest(model=model), self.assertRaises(AccessError):
                self.env[model].with_user(self.staff).create({})
