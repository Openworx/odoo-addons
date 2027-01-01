import hashlib
import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user

from ..core import engine, middleware
from ..models.waf_blocklist import DOWNLOAD_MAX_BYTES


def drop_file(*networks, records=None):
    rows = [{"cidr": net, "sblid": "SBL1", "rir": "ripencc"}
            for net in networks]
    rows.append({
        "type": "metadata", "timestamp": 1798378004,
        "records": len(networks) if records is None else records,
        "copyright": "(c) 2026 The Example Project"})
    return "\n".join(json.dumps(row) for row in rows).encode()


class TestBlocklistEngine(TransactionCase):

    def _snap(self, action="block", networks="1.10.16.0/20\n2a06:5280::/29",
              rules=(), ips=(), **config):
        return engine.build_snapshot(
            dict({"mode": "enforce", "trusted_proxies": "127.0.0.0/8"},
                 **config), rules, ips, blocklists=[{
                     "name": "Test", "action": action,
                     "ranges": engine.compile_networks(networks)}])

    def _evaluate(self, snap, ip, path="/"):
        return engine.evaluate(
            snap, {"ip": ip, "path": path, "query": "", "ua": ""})

    def test_range_boundaries(self):
        snap = self._snap()
        for ip, listed in (
                ("1.10.15.255", False), ("1.10.16.0", True),
                ("1.10.31.255", True), ("1.10.32.0", False),
                ("2a06:527f::1", False), ("2a06:5280::", True),
                ("2a06:5287:ffff::1", True), ("2a06:5288::", False),
                ("0.0.0.1", False), ("::1", False)):
            decision = self._evaluate(snap, ip)
            self.assertEqual(bool(decision), listed, ip)
            if listed:
                self.assertEqual(decision["kind"], "blocklist")
                self.assertEqual(decision["rule_name"], "listed in Test")

    def test_nested_networks_do_not_hide_the_wider_one(self):
        snap = self._snap(networks="5.0.0.0/16\n5.0.1.0/24\n5.1.0.0/16")
        for ip in ("5.0.1.9", "5.0.200.1", "5.1.255.255"):
            self.assertTrue(self._evaluate(snap, ip), ip)
        self.assertFalse(self._evaluate(snap, "5.2.0.0"))

    def test_allow_entry_and_trusted_proxy_win(self):
        allow = [{"id": 1, "network": "1.10.16.7/32", "kind": "allow"}]
        for action in ("block", "log"):
            snap = self._snap(action, ips=allow,
                              trusted_proxies="1.10.17.1/32")
            for ip in ("1.10.16.7", "1.10.17.1"):
                self.assertIsNone(engine.match_blocklist(
                    snap, engine.iputil.parse_ip(ip)))
            self.assertTrue(engine.match_blocklist(
                snap, engine.iputil.parse_ip("1.10.16.8")))

    def test_log_only_list_does_not_shadow_the_rules(self):
        rule = {"id": 1, "code": "r", "name": "r", "category": "x",
                "scope": "url", "pattern": "/evil", "action": "block",
                "severity": 5, "no_session": False, "case_sensitive": False}
        snap = self._snap("log", rules=[rule])
        self.assertIsNone(self._evaluate(snap, "1.10.16.7"))
        decision = self._evaluate(snap, "1.10.16.7", "/evil")
        self.assertEqual(
            (decision["kind"], decision["action"]), ("rule", "block"))

    def test_pre_database_manager(self):
        environ = {"PATH_INFO": "/web/database/manager",
                   "REQUEST_METHOD": "GET", "REMOTE_ADDR": "1.10.16.7"}
        for action, mode, blocked in (
                ("block", "enforce", True), ("block", "learning", False),
                ("log", "enforce", False)):
            snap = self._snap(action, mode=mode)
            with patch.object(middleware, "_loaded_dbs", lambda: ["db"]), \
                    patch.object(middleware, "_get_snapshot",
                                 lambda db, snap=snap: snap), \
                    patch.object(middleware, "_buffer_hit"):
                handled = middleware._pre_db_guard(dict(environ), None)
            self.assertEqual(bool(handled), blocked, (action, mode))


class TestBlocklistModel(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Blocklist = cls.env["waf.blocklist"]
        cls.Blocklist.search([]).action = "off"
        cls.blocklist = cls.Blocklist.create({
            "name": "Test list", "url": "https://blocklist.invalid/v4.json",
            "action": "log"})

    def _refresh(self, content=b"", status=200, headers=None, error=None):
        """Let the cron run against a fake server."""
        response = MagicMock(status_code=status, headers=headers or {})
        response.__enter__.return_value = response
        response.iter_content.return_value = [content]
        with patch.object(requests, "get", side_effect=error,
                          return_value=response) as get:
            self.Blocklist._cron_refresh()
        return get

    def _rewind(self, **delta):
        self.blocklist.last_check -= timedelta(**delta)

    def test_shipped_lists_are_off(self):
        for name in ("v4", "v6"):
            shipped = self.env.ref("ow_shield.blocklist_spamhaus_drop_" + name)
            self.assertTrue(shipped.url.startswith("https://"))
        self.assertEqual(
            self.Blocklist.default_get(["action"]), {"action": "off"})

    def test_refresh_stores_the_list(self):
        get = self._refresh(drop_file("1.10.16.0/20", "2a06:5280::/29"),
                            headers={"Last-Modified": "yesterday"})
        self.assertTrue(get.call_args.kwargs["timeout"])
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        blocklist = self.blocklist
        self.assertEqual(blocklist.networks, "1.10.16.0/20\n2a06:5280::/29")
        self.assertEqual(blocklist.network_count, 2)
        self.assertEqual(
            blocklist.version,
            hashlib.sha256(blocklist.networks.encode()).hexdigest())
        self.assertEqual(blocklist.notice,
                         "(c) 2026 The Example Project, "
                         "2026-12-27 13:26:44 UTC")
        self.assertTrue(blocklist.last_update)

    def test_at_most_once_an_hour(self):
        self._refresh(drop_file("1.10.16.0/20"))
        self._rewind(minutes=58)
        # switching off and on is no way around the limit either
        self.blocklist.action = "off"
        self.blocklist.action = "block"
        self.assertFalse(self._refresh().called)
        self._rewind(minutes=3)
        self.assertTrue(self._refresh(drop_file("1.10.16.0/20")).called)

    def test_failed_refresh_waits_an_hour_too(self):
        self._refresh(status=503)
        self._rewind(minutes=58)
        self.assertFalse(self._refresh().called)

    def test_switched_off_is_not_downloaded(self):
        self.blocklist.action = "off"
        self.assertFalse(self._refresh().called)

    def test_not_modified_keeps_the_list(self):
        self._refresh(drop_file("1.10.16.0/20"),
                      headers={"Last-Modified": "yesterday"})
        self._rewind(hours=2)
        get = self._refresh(status=304)
        self.assertEqual(get.call_args.kwargs["headers"],
                         {"If-Modified-Since": "yesterday"})
        self.assertEqual(self.blocklist.networks, "1.10.16.0/20")
        self.assertFalse(self.blocklist.last_error)

    def test_bad_answers_keep_the_last_good_list(self):
        self._refresh(drop_file("1.10.16.0/20"))
        good = (self.blocklist.networks, self.blocklist.version,
                self.blocklist.last_update)
        for case in (
                {"status": 500}, {"status": 302}, {"content": b""},
                {"content": b"<html>busy</html>"}, {"content": b"[1]"},
                {"content": b"\xff\xfe"},
                {"content": b'{"cidr": "not a network"}'},
                # cut off: without the closing line, or with rows missing
                {"content": drop_file("1.0.0.0/24").splitlines()[0]},
                {"content": drop_file("1.0.0.0/24", records=2)},
                {"content": drop_file("10.0.0.0/8")},
                {"content": b"x" * (DOWNLOAD_MAX_BYTES + 1)},
                {"error": requests.ConnectionError("secret address")}):
            with self.subTest(case=str(case)[:60]):
                self._rewind(hours=2)
                self._refresh(**case)
                self.assertEqual(good, (
                    self.blocklist.networks, self.blocklist.version,
                    self.blocklist.last_update))
                self.assertTrue(self.blocklist.last_error)
                self.assertNotIn("secret", self.blocklist.last_error)
        self._rewind(hours=2)
        self._refresh(drop_file("1.10.16.0/20"))
        self.assertFalse(self.blocklist.last_error)
        self.assertFalse(self.blocklist.failing_since)

    def test_private_and_too_wide_networks_are_skipped(self):
        self._refresh(drop_file(
            "0.0.0.0/0", "10.1.0.0/16", "192.168.1.0/24", "192.0.0.0/8",
            "4.0.0.0/6", "::/0", "fc00::/18", "fe80::/64", "1.10.16.0/20",
            "2a06:5280::/29"))
        self.assertEqual(
            self.blocklist.networks, "1.10.16.0/20\n2a06:5280::/29")

    def test_one_alert_when_it_keeps_failing(self):
        with patch.object(type(self.env["waf.config"]),
                          "_notify_admins") as notify:
            self._refresh(status=500)
            self.assertFalse(notify.called)
            self.blocklist.failing_since -= timedelta(days=3, minutes=-30)
            self._rewind(hours=1)
            self._refresh(status=500)
            self.assertFalse(notify.called, "not three days yet")
            self.blocklist.failing_since -= timedelta(hours=1)
            # the previous check was before the limit, this one is after it
            self.blocklist.last_check = (
                self.blocklist.failing_since + timedelta(days=3, minutes=-31))
            self._refresh(status=500)
            self.assertEqual(notify.call_count, 1)
            self.blocklist.last_check = (
                fields.Datetime.now() - timedelta(minutes=61))
            self.blocklist.failing_since -= timedelta(hours=1)
            self._refresh(status=500)
            self.assertEqual(notify.call_count, 1)

    def test_no_longer_blocking_is_announced(self):
        self.blocklist.action = "block"
        with patch.object(type(self.env["waf.event"]),
                          "_log_settings_change") as announce:
            self.blocklist.action = "block"
            self.blocklist.name = "Renamed"
            self.assertFalse(announce.called)
            self.blocklist.action = "log"
            announce.assert_called_once_with(
                ["Blocklist no longer blocks: Renamed"])
            self.blocklist.action = "off"
            self.assertEqual(announce.call_count, 1)

    def test_access(self):
        manager = new_test_user(self.env, "waf_blocklist_manager",
                                "base.group_user,ow_shield.group_waf_manager")
        user = new_test_user(self.env, "waf_blocklist_user")
        self.blocklist.with_user(manager).action = "block"
        self.assertEqual(self.blocklist.action, "block")
        with self.assertRaises(AccessError):
            self.blocklist.with_user(manager).unlink()
        with self.assertRaises(AccessError):
            self.blocklist.with_user(user).read(["name"])

    def test_neutralized_copy_does_not_download(self):
        sql = (Path(__file__).parents[1] / "data/neutralize.sql").read_text()
        self.env.flush_all()
        self.env.cr.execute(sql)
        self.env.invalidate_all()
        self.assertEqual(self.blocklist.action, "off")
