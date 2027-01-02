import gzip
import io
import os
import tarfile
import tempfile
from unittest.mock import MagicMock, patch

import requests
from freezegun import freeze_time

from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged
from odoo.tools import config

from ..core import countrydb, middleware

GOOD = b"a database"


def _gz(content):
    return gzip.compress(content)


def _tar(name, content):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        info = tarfile.TarInfo(name)
        info.size = len(content)
        archive.addfile(info, io.BytesIO(content))
    return stream.getvalue()


def _mmdb(code, kind="Test-Country"):
    """A complete MaxMind DB that puts every address in one country."""
    def text(value):
        return bytes([0x40 | len(value)]) + value.encode()

    def number(value, kind, size):
        raw = value.to_bytes(size, "big")
        return (bytes([kind << 5 | size]) if kind < 8
                else bytes([size, kind - 7])) + raw

    def table(*pairs):
        return bytes([0xE0 | len(pairs)]) + b"".join(
            text(name) + value for name, value in pairs)

    # one node; both branches point to the first record of the data section
    node = (1 + 16).to_bytes(3, "big") * 2
    return (node + bytes(16)
            + table(("country", table(("iso_code", text(code)))))
            + b"\xab\xcd\xefMaxMind.com"
            + table(
                ("node_count", number(1, 6, 4)),
                ("record_size", number(24, 5, 2)),
                ("ip_version", number(6, 5, 2)),
                ("database_type", text(kind)),
                ("languages", bytes([0x00, 0x04])),
                ("binary_format_major_version", number(2, 5, 2)),
                ("binary_format_minor_version", number(0, 5, 2)),
                ("build_epoch", number(1798761600, 9, 8)),
                ("description", table())))


def _answer(content=b"", status=200, **headers):
    response = MagicMock(status_code=status, headers=headers)
    response.iter_content = lambda size: iter([content])
    response.__enter__.return_value = response
    return response


@tagged("post_install", "-at_install")
class TestCountryDb(TransactionCase):

    def setUp(self):
        super().setUp()
        self.cfg = self.env["waf.config"].get_singleton()
        self.dbname = self.env.cr.dbname
        # never the real data directory
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.startPatcher(patch.dict(config.options, data_dir=folder.name))
        self.assertTrue(countrydb.path(self.dbname).startswith(folder.name))
        self.addCleanup(middleware.reset_caches)
        middleware.reset_caches()
        self.check = self.startPatcher(patch.object(
            countrydb, "check", return_value=("Test-Country", 1798761600)))
        self.cfg.write({"country_source": "none", "country_mode": "off"})
        self.cfg.country_source = "dbip"

    def _cron(self, *answers):
        with patch.object(requests, "get", side_effect=answers) as get:
            self.env["waf.config"]._cron_country_db()
        return [call.args[0] for call in get.call_args_list]

    def _file(self):
        try:
            with open(countrydb.path(self.dbname), "rb") as stream:
                return stream.read()
        except FileNotFoundError:
            return None

    @freeze_time("2027-01-15")
    def test_01_dbip_once_a_month(self):
        self.assertEqual(self._cron(_answer(_gz(GOOD))), [
            "https://download.db-ip.com/free/"
            "dbip-country-lite-2027-01.mmdb.gz"])
        self.assertEqual(self._file(), GOOD)
        self.assertEqual(self.cfg.country_db_info, "Test-Country, 2027-01-01")
        self.assertEqual(self.cfg.country_db_path,
                         countrydb.path(self.dbname))
        self.assertEqual(self._cron(), [], "this month is there already")
        os.unlink(countrydb.path(self.dbname))
        self.assertEqual(len(self._cron(_answer(_gz(GOOD)))), 1,
                         "a lost file is downloaded again")
        with freeze_time("2027-02-01"):
            self.assertEqual(len(self._cron(_answer(status=404))), 1)
            self.assertFalse(self.cfg.country_db_error, "not published yet")
        with freeze_time("2027-02-09"), \
                self.assertLogs("odoo.addons.ow_shield", "WARNING"):
            self._cron(_answer(status=404))
        self.assertIn("404", self.cfg.country_db_error)
        self.assertEqual(self._file(), GOOD, "the old one stays in use")
        with freeze_time("2027-02-10"):
            self._cron(_answer(_gz(b"new")))
        self.assertFalse(self.cfg.country_db_error)
        self.assertEqual(self._file(), b"new")

    @freeze_time("2027-02-01")
    def test_02_first_download_before_publication(self):
        urls = self._cron(_answer(status=404), _answer(_gz(GOOD)))
        self.assertIn("2027-01.mmdb", urls[1])
        self.assertEqual(self._file(), GOOD)
        self.assertEqual(self._cron(_answer(status=404)), [
            "https://download.db-ip.com/free/"
            "dbip-country-lite-2027-02.mmdb.gz"], "still looks for this month")
        self.assertFalse(self.cfg.country_db_error)
        with freeze_time("2027-02-03"):
            self._cron(_answer(_gz(b"february")))
            self.assertEqual(self._file(), b"february")
            self.assertEqual(self._cron(), [])

    def test_03_maxmind(self):
        with self.assertRaises(ValidationError):
            self.cfg.country_source = "maxmind"
        for login in (("123", "abc\u2026"), ("\u0661\u0662", "abc")):
            # the web library cannot send these
            with self.assertRaises(ValidationError):
                self.cfg.write({
                    "country_source": "maxmind",
                    "maxmind_account": login[0], "maxmind_key": login[1]})
        self.cfg.write({"country_source": "maxmind",
                        "maxmind_account": "123", "maxmind_key": "s3cr3t"})
        packed = _tar("GeoLite2-Country_20270101/GeoLite2-Country.mmdb", GOOD)
        with patch.object(requests, "get", side_effect=[
                _answer(status=302, Location="https://files.example.com/x"),
                _answer(packed)]) as get:
            self.cfg.action_country_db_fetch()
        first, second = get.call_args_list
        self.assertEqual(first.kwargs["auth"], ("123", "s3cr3t"))
        self.assertEqual(second.args[0], "https://files.example.com/x")
        self.assertIsNone(second.kwargs["auth"], "the key stays at MaxMind")
        self.assertEqual(self._file(), GOOD)
        self.assertEqual(self._cron(), [])
        self.cfg.country_db_update = "2026-12-01"
        with self.assertLogs("odoo.addons.ow_shield", "WARNING"):
            self._cron(_answer(status=302, Location="http://files.example"))
        self.assertIn("not secure", self.cfg.country_db_error)
        with self.assertLogs("odoo.addons.ow_shield", "WARNING") as logs:
            self._cron(_answer(status=401))
        self.assertIn("license key", self.cfg.country_db_error)
        self.assertNotIn("s3cr3t", "".join(logs.output))

    def test_04_bad_files_change_nothing(self):
        self._cron(_answer(_gz(GOOD)))
        self.check.side_effect = countrydb.CountryDbError("no database")
        for answer in (_answer(b"<html>"), _answer(_gz(GOOD)[:-9]),
                       _answer(_gz(b"something else")), _answer(status=500),
                       requests.ConnectionError("x")):
            self.cfg.country_db_update = False
            with self.assertLogs("odoo.addons.ow_shield", "WARNING"):
                self._cron(answer)
            self.assertTrue(self.cfg.country_db_error)
            self.assertEqual(self._file(), GOOD)
        self.assertEqual(
            os.listdir(os.path.dirname(countrydb.path(self.dbname))),
            ["country.mmdb"], "no half files left")
        with patch.object(countrydb, "FILE_MAX_BYTES", 5), \
                self.assertRaisesRegex(countrydb.CountryDbError, "too large"), \
                patch.object(requests, "get",
                             return_value=_answer(_gz(GOOD))):
            countrydb.download_dbip(2027, 1)

    def test_05_one_alert_per_outage(self):
        Config = type(self.cfg)
        with patch.object(Config, "_notify_admins") as notify, \
                self.assertLogs("odoo.addons.ow_shield", "WARNING"):
            for day in range(1, 20):
                with freeze_time("2027-01-%02d 03:00:00" % day):
                    self._cron(_answer(status=500))
            self.assertEqual(notify.call_count, 1)
            with freeze_time("2027-01-20"):
                self._cron(_answer(_gz(GOOD)))
            # a next outage; the server is off on day 7
            for day in ("02-09", "02-18"):
                with freeze_time("2027-%s 09:00:00" % day):
                    self._cron(_answer(status=500))
            self.assertEqual(notify.call_count, 2, "late, but not skipped")
            with freeze_time("2027-02-18 10:00:00"), \
                    patch.object(requests, "get",
                                 side_effect=[_answer(status=500)] * 2):
                self.cfg.action_country_db_fetch()
                self.cfg.action_country_db_fetch()
            self.assertEqual(notify.call_count, 2, "the button repeats nothing")

    def test_06_workers_see_the_file(self):
        reader = MagicMock()
        reader.return_value.country.return_value.country.iso_code = "BE"
        with patch("geoip2.database.Reader", reader):
            self._cron(_answer(_gz(GOOD)))
            self.assertEqual(
                middleware._geo_country("8.8.8.8", self.dbname), "BE")
            middleware._geo_country("8.8.8.8", self.dbname)
            self.assertEqual(reader.call_count, 1, "opened once")
            self.assertFalse(self.cfg.geoip_missing)
            countrydb.save(self.dbname, b"newer")
            middleware._geo_country("8.8.8.8", self.dbname)
            self.assertEqual(reader.call_count, 2, "a new file is noticed")
            countrydb.remove(self.dbname)
            self.assertIsNone(countrydb.reader(self.dbname))

    def test_07_switched_off_removes_the_file(self):
        self._cron(_answer(_gz(GOOD)))
        self.cfg.country_source = "none"
        self.assertEqual(self._file(), GOOD, "only after the commit")
        self.env.cr.postcommit.run()
        self.assertIsNone(self._file())
        self.assertFalse(self.cfg.country_db_info)
        self.assertEqual(self._cron(), [])

    def test_08_warns_before_blocking_yourself(self):
        nl, be = self.env.ref("base.nl"), self.env.ref("base.be")
        self.env["waf.ip.entry"].search([]).unlink()
        with patch.object(middleware, "_geo_country", lambda *a: "NL"), \
                patch.object(type(self.cfg), "_client_ip",
                             lambda cfg: "8.8.4.4"):
            form = Form(self.cfg)
            form.country_mode = "deny"
            self.assertFalse(form.own_country_warning)
            form.country_ids.add(nl)
            self.assertIn("8.8.4.4", form.own_country_warning)
            form.country_mode = "allow"
            self.assertFalse(form.own_country_warning)
            form.country_ids.remove(nl.id)
            self.assertIn("No country", form.own_country_warning)
            form.country_ids.add(be)
            self.assertIn("Netherlands", form.own_country_warning)
            form.save()
            self.assertIn("Netherlands", Form(
                self.env["waf.go.live"]).country_warning)
            self.env["waf.ip.entry"].create(
                {"network": "8.8.4.4", "kind": "allow"})
            self.cfg.invalidate_recordset(["own_country_warning"])
            self.assertFalse(self.cfg.own_country_warning)


@tagged("post_install", "-at_install")
class TestCountryDbFile(TransactionCase):
    """Nothing of the library is replaced here."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.startPatcher(patch.dict(config.options, data_dir=folder.name))
        self.addCleanup(countrydb.forget)

    def test_01_real_file(self):
        self.assertEqual(countrydb.save("some_db", _mmdb("NL")),
                         ("Test-Country", 1798761600))
        self.assertEqual(middleware._geo_country("8.8.8.8", "some_db"), "NL")
        self.assertEqual(middleware._geo_country("2a00::1", "some_db"), "NL")
        countrydb.save("some_db", _mmdb("BE"))
        self.assertEqual(middleware._geo_country("8.8.8.8", "some_db"), "BE")

    def test_02_other_files_are_refused(self):
        countrydb.save("some_db", _mmdb("NL"))
        for content in (b"", b"<html></html>", b"x" * 5000,
                        _mmdb("NL", kind="Test-City"), _mmdb("")):
            with self.assertRaises(countrydb.CountryDbError):
                countrydb.save("some_db", content)
        self.assertEqual(middleware._geo_country("8.8.8.8", "some_db"), "NL")
        self.assertEqual(
            os.listdir(os.path.dirname(countrydb.path("some_db"))),
            ["country.mmdb"])
