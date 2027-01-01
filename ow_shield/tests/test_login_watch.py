import hashlib
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged

from ..core import leaked, middleware

PASSWORD = "Shield-Test-Password-1"
DIGEST = hashlib.sha1(PASSWORD.encode()).hexdigest().upper()
COUNTRIES = {"8.8.4.1": "NL", "8.8.4.2": "DE", "8.8.4.3": "US"}


@tagged("post_install", "-at_install")
class TestLoginWatch(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cfg = cls.env["waf.config"].get_singleton()
        cls.cfg.write({"watch_logins": True, "check_leaked_passwords": False,
                       "change_alert_level": "high"})
        cls.env["waf.alert.channel"].search([]).unlink()
        cls.staff = new_test_user(
            cls.env, "waf_staff", "base.group_user", password=PASSWORD)
        cls.admin = new_test_user(
            cls.env, "waf_admin", "base.group_system", password=PASSWORD)
        cls.portal = new_test_user(
            cls.env, "waf_portal", "base.group_portal", password=PASSWORD)
        cls.env.cr.flush()
        cls.Event = cls.env["waf.event"]
        cls.Event.search([]).unlink()

    def setUp(self):
        super().setUp()
        leaked._next_check.clear()
        self.addCleanup(leaked._next_check.clear)
        self.startPatcher(patch.object(
            middleware, "_geo_country",
            lambda ip, dbname=None: COUNTRIES.get(ip)))

    def _login(self, user, ip="8.8.4.1", password=PASSWORD):
        # as the public user, like the login page does
        users = self.env["res.users"].with_user(
            self.env.ref("base.public_user")).with_context(ip=ip)
        return users.authenticate(
            {"type": "password", "login": user.login, "password": password},
            {"interactive": True})

    def _age(self, user, **delta):
        rows = self.env["waf.login.country"].search(
            [("user_id", "=", user.id)])
        for row in rows:
            row.last_seen -= timedelta(**delta)

    def _events(self, kind="login"):
        return self.Event.search([("kind", "=", kind)], order="id")

    # ------------------------------------------------------------ country

    def test_01_first_country_is_the_baseline(self):
        self._login(self.staff)
        self._login(self.staff)
        self.assertFalse(self._events())

    def test_02_new_country_is_reported_once(self):
        self._login(self.staff)
        self._age(self.staff, days=3)
        self._login(self.staff, "8.8.4.2")
        event = self._events()
        self.assertEqual(len(event), 1)
        self.assertEqual(event.severity, "high")
        self.assertEqual(event.user_id, self.staff)
        self.assertEqual(event.ip, "8.8.4.2")
        self.assertIn("Country: Germany", event.detail)
        self.assertIn("Previous login: Netherlands, 3 days earlier",
                      event.detail)
        self.assertTrue(event.notified)
        self._login(self.staff, "8.8.4.2")
        self.assertEqual(len(self._events()), 1)

    def test_03_administrator_is_critical(self):
        self._login(self.admin)
        self._login(self.admin, "8.8.4.3")
        self.assertEqual(self._events().severity, "critical")

    def test_04_two_known_countries_at_once_is_medium(self):
        self._login(self.staff)
        self._login(self.staff, "8.8.4.2")
        self._age(self.staff, days=3)
        self._login(self.staff)
        self.assertEqual(len(self._events()), 1, "known country, days later")
        self._login(self.staff, "8.8.4.2")
        event = self._events()[1:]
        self.assertEqual(event.severity, "medium")
        self.assertFalse(event.notified)

    def test_05_devices_odoo_already_knows_are_the_baseline(self):
        self.env["res.device.log"].create({
            "session_identifier": "x" * 42, "user_id": self.staff.id,
            "ip_address": "8.8.4.1", "platform": "linux",
            "browser": "firefox",
            "first_activity": fields.Datetime.now() - timedelta(days=9),
            "last_activity": fields.Datetime.now() - timedelta(days=9)})
        self._login(self.staff, "8.8.4.2")
        self.assertIn("Previous login: Netherlands", self._events().detail)

    def test_06_not_for_portal_unknown_or_switched_off(self):
        self._login(self.portal)
        self._login(self.portal, "8.8.4.2")
        self._login(self.staff)
        self._login(self.staff, "192.168.1.5")
        self.cfg.watch_logins = False
        self._login(self.staff, "8.8.4.3")
        self.assertFalse(self._events())

    def test_07_a_failure_does_not_break_the_login(self):
        with patch.object(type(self.env["waf.login.country"]), "_note_login",
                          side_effect=ValueError), \
                self.assertLogs("odoo.addons.ow_shield", "ERROR"):
            auth_info = self._login(self.staff)
        self.assertEqual(auth_info["uid"], self.staff.id)

    def test_09_warns_without_country_database(self):
        for reader, missing in ((None, True), (object(), False)):
            with patch.object(middleware, "_geo_reader", lambda *a: reader):
                self.cfg.invalidate_recordset(["geoip_missing"])
                self.assertEqual(self.cfg.geoip_missing, missing)

    def test_08_forgotten_after_a_year(self):
        self._login(self.staff)
        self._age(self.staff, days=366)
        self.env["waf.config"]._cron_cleanup()
        self.assertFalse(self.env["waf.login.country"].search(
            [("user_id", "=", self.staff.id)]))

    # ---------------------------------------------------- leaked password

    def _started(self, user):
        self.env.cr.postcommit.clear()
        with patch.object(leaked.threading, "Thread") as thread:
            self._login(user)
            self.env.cr.postcommit.run()
        return thread

    def test_10_off_by_default(self):
        self.assertFalse(
            self.env["waf.config"]._fields["check_leaked_passwords"].default)
        self._started(self.admin).assert_not_called()

    def test_11_only_administrators_once_a_day(self):
        self.cfg.check_leaked_passwords = True
        self._started(self.staff).assert_not_called()
        thread = self._started(self.admin)
        self.assertEqual(
            thread.call_args.kwargs["args"],
            (self.env.cr.dbname, self.admin.id, DIGEST, "8.8.4.1"))
        self._started(self.admin).assert_not_called()

    def test_12_only_five_characters_leave_the_server(self):
        answer = MagicMock(status_code=200, text="%s:42\r\n%s:0" % (
            DIGEST[5:], "0" * 35))
        with patch.object(leaked.requests, "get", return_value=answer) as get:
            self.assertEqual(leaked.count(DIGEST), 42)
            self.assertEqual(leaked.count(DIGEST[:5] + "0" * 35), 0)
            self.assertEqual(leaked.count(DIGEST[:5] + "1" * 35), 0)
        sent = str(get.call_args_list[0])
        self.assertIn(leaked.API_URL + DIGEST[:5], sent)
        self.assertNotIn(DIGEST[5:10], sent)
        self.assertNotIn("waf_admin", sent)

    def test_13_failure_is_retried_sooner(self):
        key = (self.env.cr.dbname, self.admin.id, DIGEST[:5])
        with patch.object(leaked.requests, "get",
                          side_effect=requests.ConnectionError(DIGEST)), \
                self.assertLogs(leaked._logger, "WARNING") as log:
            leaked.check(*key[:2], DIGEST, "8.8.4.1")
        self.assertNotIn(DIGEST[:5], log.output[0])
        self.assertLess(leaked._next_check[key],
                        leaked.time.monotonic() + leaked.CHECK_EVERY / 2)

    def test_14_reported_once_a_week(self):
        users = self.env["res.users"].with_user(self.admin).with_context(
            ip="8.8.4.1")
        users._waf_report_leaked_password(42)
        users._waf_report_leaked_password(42)
        event = self._events("password")
        self.assertEqual(len(event), 1)
        self.assertEqual((event.severity, event.user_id, event.ip),
                         ("critical", self.admin, "8.8.4.1"))
        self.assertIn("42 times", event.detail)
        self.assertTrue(event.notified)
        self.env.cr.execute(
            "UPDATE waf_event SET create_date = create_date - interval "
            "'8 days' WHERE id = %s", [event.id])
        self.env.invalidate_all()
        users._waf_report_leaked_password(42)
        self.assertEqual(len(self._events("password")), 2)
