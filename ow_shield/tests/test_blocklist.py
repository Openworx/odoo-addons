import hashlib
import json
import socket
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user
from odoo.tools import mute_logger

from ..core import engine, middleware
from ..models.waf_blocklist import DOWNLOAD_MAX_BYTES, MAX_NETWORKS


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
        cls.manager = new_test_user(
            cls.env, "waf_blocklist_manager",
            "base.group_user,ow_shield.group_waf_manager")

    def _refresh(self, content=b"", status=200, headers=None, error=None,
                 addresses=("1.1.1.1",)):
        """Let the cron run against a fake server."""
        response = MagicMock(status_code=status, headers=headers or {})
        response.__enter__.return_value = response
        response.iter_content.return_value = [content]
        found = [(0, 0, 0, "", (address, 443)) for address in addresses]
        with patch.object(requests, "get", side_effect=error,
                          return_value=response) as get, \
                patch.object(socket, "getaddrinfo", return_value=found,
                             side_effect=None if found else socket.gaierror):
            self.Blocklist._cron_refresh()
        return get

    def _fetch_now(self, content=b"", **response):
        blocklist = self.blocklist.with_user(self.manager)
        with patch.object(type(self.Blocklist), "_cron_refresh",
                          lambda _self: results.append(
                              blocklist.action_fetch_now())):
            results = []
            get = self._refresh(content, **response)
        return get.called, results[0]["params"]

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

    def test_fetch_now(self):
        self.blocklist.action = "off"
        called, result = self._fetch_now(b"1.2.3.4\n1.10.16.0/20")
        self.assertTrue(called)
        self.assertEqual(result["type"], "success")
        self.assertIn("2", result["message"])
        self.assertEqual(self.blocklist.network_count, 2)
        self.assertEqual(self.blocklist.action, "off")
        # the button is no way around the limit of once an hour
        self._rewind(minutes=50)
        called, result = self._fetch_now(b"1.2.3.4")
        self.assertFalse(called)
        self.assertEqual(result["type"], "warning")
        self.assertIn("10 minutes", result["message"])
        self._rewind(minutes=11)
        called, result = self._fetch_now(b"<html>")
        self.assertTrue(called)
        self.assertEqual(result["type"], "danger")
        self.assertEqual(result["message"], self.blocklist.last_error)
        self.assertEqual(self.blocklist.network_count, 2)

    def test_fetch_now_needs_a_manager(self):
        user = new_test_user(self.env, "waf_blocklist_fetch_user")
        with self.assertRaises(AccessError):
            self.blocklist.with_user(user).action_fetch_now()

    def test_login_in_the_source_stays_out_of_messages(self):
        self.blocklist.url = "https://me:s3cret@list.invalid/ips"
        self._refresh(error=requests.ConnectionError("https://me:s3cret@x"))
        self.assertTrue(self.blocklist.last_error)
        self.assertNotIn("s3cret", self.blocklist.last_error)

    def test_own_interval(self):
        self.blocklist.with_user(self.manager).refresh_hours = 24
        self._refresh(drop_file("1.10.16.0/20"))
        self._rewind(hours=23)
        self.assertFalse(self._refresh().called)
        self._rewind(hours=1)
        self.assertTrue(self._refresh(status=500).called)
        # after a failure it does not wait another day
        self._rewind(minutes=58)
        self.assertFalse(self._refresh().called)
        self._rewind(minutes=3)
        self.assertTrue(self._refresh(drop_file("1.10.16.0/20")).called)
        self._rewind(hours=2)
        self.assertFalse(self._refresh().called)

    def test_interval_limits(self):
        for hours in (-1, 0, 169):
            with self.subTest(hours=hours), \
                    self.assertRaises(Exception) as caught, \
                    mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                self.blocklist.refresh_hours = hours
                self.blocklist.flush_recordset()
            self.assertIn("waf_blocklist_refresh_hours_range",
                          str(caught.exception))
            self.blocklist.invalidate_recordset()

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
                {"content": b"# nothing today\n"},
                {"content": b"1.0.0.0/24\n<html>busy</html>"},
                # a table: the first column is not the whole story
                {"content": b"1.0.0.0\t1.0.0.255\t24"},
                {"content": b"1.0.0.0-1.0.0.255"},
                {"content": b"1.0.0.1\n" * (MAX_NETWORKS + 1)},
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
        user = new_test_user(self.env, "waf_blocklist_user")
        self.blocklist.with_user(self.manager).action = "block"
        self.assertEqual(self.blocklist.action, "block")
        as_user = self.blocklist.with_user(user)
        with self.assertRaises(AccessError):
            as_user.read(["name"])
        with self.assertRaises(AccessError):
            as_user.create({"name": "x", "url": "https://x.invalid/"})
        with self.assertRaises(AccessError):
            as_user.unlink()

    def test_manager_adds_a_text_list(self):
        form = Form(self.Blocklist.with_user(self.manager))
        form.name = "Mine"
        form.url = "https://mine.invalid/list.txt"
        mine = form.save()
        self.assertEqual(mine.action, "off")
        self.assertFalse(mine.is_shipped)
        self.blocklist.action = "off"
        mine.action = "block"
        self._refresh(
            b"\xef\xbb\xbf# My list\xe9\r\n\r\n1.10.16.0/20 ; SBL1\r\n"
            b"1.2.3.4 # seen today\r\n5.6.7.8/24\r\n10.0.0.0/8\r\n"
            b"2a06:5280::1\r\n")
        self.assertFalse(mine.last_error)
        self.assertEqual(
            mine.networks,
            "1.10.16.0/20\n1.2.3.4/32\n5.6.7.0/24\n2a06:5280::1/128")
        self.assertFalse(mine.notice)
        mine.unlink()
        self.assertFalse(mine.exists())

    def test_create_switched_on_downloads_soon(self):
        cron = self.env.ref("ow_shield.ir_cron_waf_blocklist")
        triggers = self.env["ir.cron.trigger"].search_count
        before = triggers([("cron_id", "=", cron.id)])
        blocklists = self.Blocklist.with_user(self.manager)
        blocklists.create({"name": "a", "url": "https://a.invalid/"})
        self.assertEqual(triggers([("cron_id", "=", cron.id)]), before)
        blocklists.create({"name": "b", "url": "https://b.invalid/",
                           "action": "log"})
        self.assertEqual(triggers([("cron_id", "=", cron.id)]), before + 1)

    def test_source_must_be_https(self):
        for url in ("http://list.invalid/", "list.invalid/x", "https://",
                    "https:///x", "file:///etc/passwd", "https://x:port/"):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                self.blocklist.url = url

    def test_same_source_only_once(self):
        with self.assertRaises(Exception) as caught, \
                mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            self.Blocklist.create({
                "name": "Again", "url": self.blocklist.url})
        self.assertIn("waf_blocklist_url_uniq", str(caught.exception))

    def test_source_inside_the_network_is_refused(self):
        for addresses in (
                ["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"],
                ["100.64.0.1"], ["0.0.0.0"], ["::1"], ["fe80::1%eth0"],
                ["fd00::1"], ["::ffff:127.0.0.1"], ["64:ff9b::a00:5"],
                ["1.1.1.1", "192.168.1.1"], []):
            with self.subTest(addresses=addresses):
                self.blocklist.last_check = False
                self.blocklist.last_error = False
                self.assertFalse(self._refresh(addresses=addresses).called)
                self.assertTrue(self.blocklist.last_error)
        self.blocklist.last_check = False
        self._refresh(b"1.2.3.4", addresses=["1.1.1.1", "2606:4700::1111"])
        self.assertFalse(self.blocklist.last_error)

    def test_other_source_starts_afresh(self):
        self.blocklist.action = "block"
        self._refresh(drop_file("1.10.16.0/20"),
                      headers={"Last-Modified": "yesterday"})
        with patch.object(type(self.env["waf.event"]),
                          "_log_settings_change") as announce:
            self.blocklist.url = self.blocklist.url
            self.assertTrue(self.blocklist.version)
            self.assertFalse(announce.called)
            self.blocklist.with_user(self.manager).url = (
                "https://other.invalid/")
            announce.assert_called_once_with(
                ["Source of blocklist changed: Test list"])
        self.assertFalse(self.blocklist.networks)
        self.assertFalse(self.blocklist.version)
        get = self._refresh(b"1.2.3.4")
        self.assertEqual(get.call_args.kwargs["headers"], {})
        self.assertEqual(self.blocklist.networks, "1.2.3.4/32")

    def test_deleting_a_blocking_list_is_announced(self):
        self.blocklist.action = "block"
        with patch.object(type(self.env["waf.event"]),
                          "_log_settings_change") as announce:
            self.blocklist.with_user(self.manager).unlink()
            announce.assert_called_once_with(["Blocklist deleted: Test list"])

    def test_shipped_lists_are_fixed(self):
        shipped = self.env.ref("ow_shield.blocklist_spamhaus_drop_v4")
        self.assertTrue(shipped.is_shipped)
        as_manager = shipped.with_user(self.manager)
        for vals in ({"url": "https://other.invalid/"}, {"name": "x"}):
            with self.assertRaises(UserError):
                as_manager.write(vals)
        with self.assertRaises(UserError):
            as_manager.unlink()
        as_manager.write({"action": "log", "refresh_hours": 24})
        self.assertEqual(shipped.action, "log")

    def test_alert_escapes_the_name(self):
        self.blocklist.name = "<b>x</b>"
        self.blocklist.failing_since = (
            fields.Datetime.now() - timedelta(days=3, minutes=1))
        self.blocklist.last_check = (
            fields.Datetime.now() - timedelta(minutes=61))
        with patch.object(type(self.env["waf.config"]),
                          "_notify_admins") as notify:
            self._refresh(status=500)
        self.assertIn("&lt;b&gt;x", notify.call_args.kwargs["body"])
        self.assertIn("no earlier version", notify.call_args.kwargs["chat"])

    def test_neutralized_copy_does_not_download(self):
        sql = (Path(__file__).parents[1] / "data/neutralize.sql").read_text()
        self.env.flush_all()
        self.env.cr.execute(sql)
        self.env.invalidate_all()
        self.assertEqual(self.blocklist.action, "off")
