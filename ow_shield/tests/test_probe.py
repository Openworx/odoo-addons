from unittest.mock import patch

from odoo import SUPERUSER_ID, api
from odoo.exceptions import ValidationError
from odoo.sql_db import db_connect
from odoo.tests import HttpCase, TransactionCase, tagged

from ..core import engine, middleware

IP = "198.51.100.71"
MISSING = "/waf-no-such-page"


@tagged("post_install", "-at_install")
class TestProbe(HttpCase):
    """Scanners and floods, through the real web entry point."""

    @classmethod
    def _dbwrite(cls, fn):
        with db_connect(cls.env.cr.dbname).cursor() as cr:
            cr.rollback()  # fresh txn: pool may hold a stale RR transaction
            result = fn(api.Environment(cr, SUPERUSER_ID, {}))
            cr.commit()
        middleware.reset_caches()
        return result

    def _clean(self, env):
        env["waf.hit"].search([("ip", "=", IP)]).unlink()
        env["waf.ip.entry"].search([("network", "=like", IP + "%")]).unlink()
        env["waf.rate.hit"].search([("network", "like", IP)]).unlink()
        env["mail.mail"].search([("subject", "=like", "OW Shield%")]).unlink()

    def _config(self, **vals):
        def write(env):
            self._clean(env)
            env["waf.config"].get_singleton().write(dict({
                "mode": "enforce", "trusted_proxies": "127.0.0.0/8, ::1",
                "probe_action": "block", "probe_max": 3, "probe_window": 5,
                "flood_max": 0, "probe_minutes": 30}, **vals))
        self._dbwrite(write)

    def setUp(self):
        super().setUp()
        names = ["mode", "trusted_proxies", "probe_action", "probe_max",
                 "probe_window", "flood_max", "probe_minutes"]
        before = self._dbwrite(lambda env: {
            name: env["waf.config"].get_singleton()[name] for name in names})

        def restore(env):
            middleware.flush_hits()
            self._clean(env)
            env["waf.config"].get_singleton().write(before)
        self.addCleanup(self._dbwrite, restore)

    def _get(self, path=MISSING, times=1, ip=IP):
        return [self.url_open(path, headers={"X-Real-IP": ip},
                              allow_redirects=False).status_code
                for _i in range(times)]

    def _state(self):
        middleware.flush_hits()
        return self._dbwrite(lambda env: (
            env["waf.hit"].search([("ip", "=", IP),
                                   ("kind", "=", "behaviour")]
                                  ).mapped("rule_name"),
            env["waf.ip.entry"].search([("network", "=", IP + "/32")]
                                       ).mapped("reason")))

    def test_01_missing_pages_block(self):
        self._config()
        self.assertEqual(self._get(times=3), [404] * 3)
        self.assertEqual(self._state(), ([], []))
        self.assertEqual(self._get(times=2), [404, 403])
        hits, entries = self._state()
        self.assertEqual(hits, ["too many missing pages (4 in 5 min)"])
        self.assertEqual(len(entries), 1)
        self.assertEqual(self._get("/web/login", ip="198.51.100.72"), [200])

    def test_02_log_only_logs_once_and_never_blocks(self):
        for vals in ({"probe_action": "log"}, {"mode": "learning"}):
            with self.subTest(**vals):
                self._config(**vals)
                self.assertEqual(self._get(times=8), [404] * 8)
                hits, entries = self._state()
                self.assertEqual(len(hits), 1)
                self.assertFalse(entries)

    def test_03_off(self):
        self._config(probe_action="off")
        self.assertEqual(self._get(times=6), [404] * 6)
        self.assertEqual(self._state(), ([], []))

    def test_04_what_does_not_count(self):
        self._config()
        # style files and images of an existing page
        self._get("/ow_shield/static/no-such.css", 6)
        # pages that do exist
        self.assertEqual(self._get("/web/login", 6), [200] * 6)
        self.assertEqual(self._state(), ([], []))
        # an allowed address
        self._dbwrite(lambda env: env["waf.ip.entry"].create({
            "network": IP + "/32", "kind": "allow", "source": "manual",
            "reason": "office"}))
        self.assertEqual(self._get(times=6), [404] * 6)
        self.assertEqual(self._state(), ([], ["office"]))

    def test_05_employees_do_not_count(self):
        self._config()
        self.authenticate("admin", "admin")
        self.assertEqual(self._get(times=6), [404] * 6)
        self.assertEqual(self._state(), ([], []))

    def test_06_flood_blocks(self):
        self._config(probe_max=0, flood_max=60)
        # counted in batches of 6: the 66th request is the first past 60
        self.assertEqual(self._get("/web/login", 66), [200] * 66)
        self.assertEqual(self._get("/web/login"), [403])
        hits, entries = self._state()
        self.assertEqual(hits, ["too many requests (66 in 1 min)"])
        self.assertEqual(len(entries), 1)

    def test_07_normal_visitor_never_reaches_the_database(self):
        self._config(probe_action="log", flood_max=300)
        with patch.object(middleware, "_bump_lockout") as bump:
            self._get("/web/login", 10)
        bump.assert_not_called()

    def test_08_limits_are_checked(self):
        cfg = self.env["waf.config"].get_singleton()
        for vals in ({"flood_max": 10}, {"probe_max": -1},
                     {"probe_window": 0}, {"probe_window": 61},
                     {"probe_minutes": 0}):
            with self.subTest(**vals), self.assertRaises(ValidationError), \
                    self.env.cr.savepoint():
                cfg.write(vals)
        cfg.write({"flood_max": 0, "probe_max": 0})

    def test_09_a_failure_does_not_break_the_page(self):
        self._config()
        with patch.object(middleware, "_probe_bump", side_effect=ValueError):
            middleware._last_error_ts = 0.0
            with self.assertLogs("odoo.addons.ow_shield", "ERROR"):
                self.assertEqual(self._get(), [404])


@tagged("post_install", "-at_install")
class TestScannerNames(TransactionCase):
    """The bundled rules against names scanners and visitors really send."""

    def _verdict(self, ua):
        rows = [dict(row, id=i, code=row["id"], case_sensitive=False)
                for i, row in enumerate(
                    self.env["waf.rule"]._read_builtin_rules(), 1)
                if row["scope"] == "ua"]
        snap = engine.build_snapshot({"mode": "enforce"}, rows, [])
        decision = engine.evaluate(snap, {
            "ip": IP, "path": "/", "query": "", "ua": ua, "method": "GET"})
        return decision and decision["action"]

    def test_01_scanners_are_blocked(self):
        for ua in (
                "Mozilla/5.00 (Nikto/2.1.6) (Evasions:None) (Test:000003)",
                "sqlmap/1.9.9#stable (https://sqlmap.org)",
                "Nuclei - Open-source project "
                "(github.com/projectdiscovery/nuclei)",
                "httpx - Open-source project "
                "(github.com/projectdiscovery/httpx)",
                "Fuzz Faster U Fool v2.1.0", "feroxbuster/2.13.1",
                "gobuster/3.6", "WPScan v3.8.25 (https://wpscan.com)",
                "ARTEX-Assessment/1.0 (engagement=FS-17)",
                "artex-enrich/1.0", "Mozilla/5.0 (spa-api-recon)"):
            with self.subTest(ua=ua):
                self.assertEqual(self._verdict(ua), "block")

    def test_02_programs_others_use_too_are_logged(self):
        for ua in ("Go-http-client/1.1", "norma/0.4", "curl/8.11.0",
                   "python-httpx/0.28.1"):
            with self.subTest(ua=ua):
                self.assertEqual(self._verdict(ua), "log")

    def test_03_visitors_pass(self):
        for ua in (
                "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 "
                "Firefox/140.0",
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 "
                "Mobile/15E148 Safari/604.1",
                "Mozilla/5.0 (compatible; Googlebot/2.1; "
                "+http://www.google.com/bot.html)",
                "Mozilla/5.0 (compatible; bingbot/2.0; "
                "+http://www.bing.com/bingbot.htm)",
                "CartexApp/2.0", "Mollie.nl HTTP client/1.0", ""):
            with self.subTest(ua=ua):
                self.assertFalse(self._verdict(ua))
