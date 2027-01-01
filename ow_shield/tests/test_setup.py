from unittest.mock import MagicMock, patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from ..core import middleware

CINS = "https://cinsscore.com/list/ci-badguys.txt"


@tagged("post_install", "-at_install")
class TestSetup(TransactionCase):

    def setUp(self):
        super().setUp()
        self.cfg = self.env["waf.config"].get_singleton()
        self.cfg.write({
            "mode": "learning", "setup_done": False, "watch_logins": False,
            "check_leaked_passwords": False, "country_source": "none",
            "go_live_reminder": False})
        self.env["waf.alert.channel"].search([]).unlink()
        self.env["waf.ip.entry"].search([]).unlink()
        self.env["waf.blocklist"].search([("url", "=", CINS)]).unlink()
        self.spamhaus = self.env["waf.setup"]._blocklists("use_spamhaus")
        self.spamhaus.action = "off"
        self.manager = new_test_user(
            self.env, "waf_setup_mgr", email="mgr@example.com",
            groups="base.group_user,ow_shield.group_waf_manager")
        self.startPatcher(patch.object(
            middleware, "_geo_country", lambda *a: "NL"))
        self.startPatcher(patch.object(
            middleware, "_geo_reader", lambda *a: None))
        self.startPatcher(patch.object(
            type(self.cfg), "_client_ip", lambda cfg: "8.8.4.4"))

    def _start(self):
        return Form(self.env["waf.setup"].with_user(self.manager))

    def _walk(self, wizard):
        steps = [wizard.step]
        while wizard.step != "start":
            action = wizard.action_next()
            self.assertEqual(action["res_id"], wizard.id)
            steps.append(wizard.step)
        return steps

    def test_01_all_defaults(self):
        form = self._start()
        self.assertEqual(
            (form.email, form.my_ip, form.my_country, form.country_source),
            ("mgr@example.com", "8.8.4.4", "Netherlands", "dbip"))
        wizard = form.save()
        self.assertEqual(self._walk(wizard), [
            "alerts", "address", "blocklists", "logins", "start"])
        self.assertFalse(self.env["waf.alert.channel"].search([]),
                         "nothing changes before the last button")
        self.assertFalse(self.cfg.setup_done)
        wizard.action_finish()
        self.assertEqual(self.env["waf.alert.channel"].search([]).email,
                         "mgr@example.com")
        entry = self.env["waf.ip.entry"].search([])
        self.assertEqual((entry.network, entry.kind),
                         ("8.8.4.4/32", "allow"))
        self.assertAlmostEqual(
            (entry.expires - fields.Datetime.now()).total_seconds() / 86400,
            30, places=2)
        self.assertEqual(set(self.spamhaus.mapped("action")), {"log"})
        self.assertFalse(
            self.env["waf.blocklist"].search([("url", "=", CINS)]))
        self.assertTrue(self.cfg.setup_done and self.cfg.watch_logins
                        and self.cfg.check_leaked_passwords)
        self.assertEqual((self.cfg.country_source, self.cfg.mode),
                         ("dbip", "learning"))
        self.assertEqual(
            (self.cfg.go_live_reminder - fields.Date.today()).days, 7)

    def test_02_second_time_repeats_and_undoes_nothing(self):
        self._start().save().action_finish()
        self.spamhaus[0].action = "block"
        self.cfg.write({"mode": "enforce", "check_leaked_passwords": False})
        form = self._start()
        self.assertFalse(form.email)
        self.assertFalse(form.check_leaked_passwords)
        self.assertEqual(form.channel_names, "mgr@example.com")
        self.assertTrue(form.my_ip_allowed)
        wizard = form.save()
        wizard.use_cins = True
        wizard.action_finish()
        self.assertEqual(self.cfg.mode, "enforce", "never back to learning")
        self.assertEqual(self.spamhaus[0].action, "block")
        self.assertEqual(self.env["waf.blocklist"].search(
            [("url", "=", CINS)]).action, "log")
        self.assertEqual(self.env["waf.alert.channel"].search_count([]), 1)
        self.assertEqual(self.env["waf.ip.entry"].search_count([]), 1)

    def test_03_mistakes_are_reported_in_their_step(self):
        form = self._start()
        form.email = "a@example.com, no address"
        wizard = form.save()
        with self.assertRaises(UserError):
            wizard.action_next()
        wizard.write({"email": False, "step": "logins",
                      "country_source": "maxmind"})
        with self.assertRaises(UserError):
            wizard.action_next()
        wizard.write({"maxmind_account": "12", "maxmind_key": "k\u2026"})
        with self.assertRaises(UserError):
            wizard.action_next()
        wizard.maxmind_key = "k"
        wizard.action_next()
        wizard.action_back()
        self.assertEqual(wizard.step, "logins")
        wizard.action_finish()
        self.assertEqual(self.cfg.maxmind_key, "k")

    def test_04_test_message(self):
        wizard = self._start().save()
        action = wizard.action_test_email()
        self.assertEqual(action["params"]["type"], "success")
        self.assertEqual(action["params"]["next"]["res_id"], wizard.id)
        self.assertFalse(self.env["waf.alert.channel"].search([]))

    def test_05_reminder(self):
        today = fields.Date.today()
        Config = type(self.cfg)
        with patch.object(Config, "_notify_admins") as notify:
            self.cfg.go_live_reminder = fields.Date.add(today, days=1)
            self.cfg._cron_cleanup()
            self.assertFalse(notify.called, "not yet")
            self.cfg.go_live_reminder = today
            self.cfg._cron_cleanup()
            self.cfg._cron_cleanup()
            self.assertEqual(notify.call_count, 1, "once")
            self.cfg.write({"go_live_reminder": today, "mode": "enforce"})
            self.cfg._cron_cleanup()
            self.assertEqual(notify.call_count, 1, "already live")
        self.assertFalse(self.cfg.go_live_reminder)

    def test_07_never_suggest_to_allow_a_proxy(self):
        form = self._start()
        self.assertTrue(form.my_ip and not form.my_ip_unsure)
        with patch.object(type(self.cfg), "_client_ip",
                          lambda cfg: "172.18.0.1"):
            form = self._start()
            self.assertTrue(form.my_ip_unsure)
            self.assertFalse(form.allow_ip)
            form.save().action_finish()
        self.assertFalse(self.env["waf.ip.entry"].search([]))
        environ = {"REMOTE_ADDR": "8.8.4.4", "HTTP_X_FORWARDED_FOR": "9.9.9.9"}
        request = MagicMock()
        request.httprequest.environ = environ
        with patch("odoo.http.request", request):
            self.assertTrue(self.cfg._may_be_proxy("8.8.4.4"))
            self.assertFalse(self.cfg._may_be_proxy("9.9.9.9"))

    def test_06_only_for_firewall_managers(self):
        staff = new_test_user(self.env, "waf_setup_staff")
        with self.assertRaises(AccessError):
            self.env["waf.setup"].with_user(staff).create({})
