from unittest.mock import MagicMock, patch

from werkzeug.middleware.proxy_fix import ProxyFix

from odoo.tests import TransactionCase, new_test_user, tagged

from ..core import iputil, masterbp, middleware
from ..models import res_users

PASSWORD = "Shield-Test-Password-1"


@tagged("post_install", "-at_install")
class TestClientIp(TransactionCase):
    """Who is the visitor, once Odoo's proxy_mode has changed the request?"""

    def setUp(self):
        super().setUp()
        self.cfg = self.env["waf.config"].get_singleton()
        self.cfg.write({"trusted_proxies": "127.0.0.0/8, ::1",
                        "mode": "enforce"})
        self.env.flush_all()

    def _environ(self, peer, forwarded=None):
        """The environ as Odoo's own code sees it with proxy_mode on."""
        environ = {"REMOTE_ADDR": peer, "wsgi.url_scheme": "http",
                   "HTTP_HOST": "localhost"}
        if forwarded:
            environ["HTTP_X_FORWARDED_FOR"] = forwarded
            environ["HTTP_X_FORWARDED_HOST"] = "localhost"
        seen = []
        ProxyFix(lambda env, start: seen.append(env))(environ, None)
        return seen[0]

    def _request(self, *args):
        request = MagicMock()
        request.httprequest.environ = self._environ(*args)
        return patch("odoo.http.request", request)

    def test_01_forged_header_changes_nothing(self):
        # straight to the Odoo port, past nginx
        with self._request("9.9.9.66", "8.8.8.1"):
            self.assertEqual(
                self.env["res.users"]._waf_login_ip(), "9.9.9.66")
            self.assertEqual(self.cfg._client_ip(), "9.9.9.66")

    def test_02_behind_the_proxy(self):
        with self._request("127.0.0.1", "8.8.4.4"):
            self.assertEqual(
                self.env["res.users"]._waf_login_ip(), "8.8.4.4")
            self.assertEqual(self.cfg._client_ip(), "8.8.4.4")
            self.assertFalse(self.cfg._may_be_proxy("8.8.4.4"),
                             "the proxy is known, this is the visitor")

    def test_03_unlisted_proxy_on_the_internet(self):
        with self._request("9.9.9.9", "8.8.4.4"):
            self.assertTrue(self.cfg._may_be_proxy(self.cfg._client_ip()))

    def test_04_unlisted_internal_proxy(self):
        # one wrong password must never count against all visitors together
        with self._request("172.18.0.5", "8.8.4.4"):
            self.assertEqual(
                self.env["res.users"]._waf_login_ip(), "8.8.4.4")
            # the firewall sees the proxy, and the setup has to say so
            self.assertEqual(self.cfg._client_ip(), "172.18.0.5")
            self.assertTrue(self.cfg._may_be_proxy("172.18.0.5"))

    def test_05_master_password(self):
        snap = {"master": {"enabled": True}, "allow_entries": [],
                "trusted_networks": iputil.parse_cidrs("127.0.0.0/8")}
        with patch.object(masterbp, "scope_db", lambda: "some_db"), \
                patch.object(middleware, "_get_snapshot", lambda db: snap):
            ctx = masterbp._ctx(self._environ("9.9.9.66", "8.8.8.1"))
        self.assertEqual(ctx["ip"], "9.9.9.66")

    def test_06_device_log(self):
        from odoo.addons.base.models.res_device import ResDeviceLog
        for peer, forwarded, expected in (
                ("9.9.9.66", "8.8.8.1", "9.9.9.66"),
                ("127.0.0.1", "8.8.4.4", "8.8.4.4")):
            environ = self._environ(peer, forwarded)

            class Http:
                remote_addr = environ["REMOTE_ADDR"]
            http = Http()
            http.environ = environ
            seen = []
            with patch.object(ResDeviceLog, "_update_device",
                              lambda s, r: seen.append(
                                  r.httprequest.remote_addr)):
                self.env["res.device.log"]._update_device(
                    MagicMock(httprequest=http))
            self.assertEqual(seen, [expected])


@tagged("post_install", "-at_install")
class TestLoginCounter(TransactionCase):

    def test_01_only_an_employee_ends_the_window(self):
        cfg = self.env["waf.config"].get_singleton()
        cfg.write({"login_fail_enabled": True, "mode": "enforce"})
        for group, cleared in (("base.group_portal", False),
                               ("base.group_user", True)):
            user = new_test_user(self.env, "waf_" + group[-6:], group,
                                 password=PASSWORD)
            with self.subTest(group=group), patch.object(
                    res_users.ResUsers, "_waf_clear_login_hits") as clear:
                self.env["res.users"].with_context(ip="8.8.4.4").authenticate(
                    {"type": "password", "login": user.login,
                     "password": PASSWORD}, {"interactive": True})
                self.assertEqual(clear.called, cleared)
