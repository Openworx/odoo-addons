import hashlib
import ipaddress
import json
import logging
import time
from datetime import timedelta

import requests

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

REFRESH_MINUTES = 60         # Spamhaus: never more than once an hour
TIMEOUT = 10                 # seconds without any data
DOWNLOAD_MAX_SECONDS = 30    # for the whole file
DOWNLOAD_MAX_BYTES = 5 * 1024 * 1024
ALERT_AFTER = timedelta(days=3)

# A mistake at the publisher must not block half the internet or the local
# network: wider prefixes and special-purpose ranges are never taken over.
MIN_PREFIX = {4: 8, 6: 16}
GLOBAL_V6 = ipaddress.ip_network("2000::/3")
SPECIAL_V4 = [ipaddress.ip_network(net) for net in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/3")]


class RefreshError(Exception):
    """The list could not be refreshed; the previous one stays in use."""


class WafBlocklist(models.Model):
    _name = "waf.blocklist"
    _description = "OW Shield Public Blocklist"
    _order = "name, id"

    name = fields.Char(required=True, readonly=True)
    url = fields.Char(string="Source", required=True, readonly=True)
    action = fields.Selection(
        [("off", "Off"), ("log", "Log only"), ("block", "Block")],
        required=True, default="off",
        help="Log only: visitors on this list are recorded in the traffic "
             "log. Block: they are refused, once the firewall mode is "
             "Enforce. Allow entries always win.")
    networks = fields.Text(readonly=True, prefetch=False)
    version = fields.Char(
        readonly=True,
        help="Hash of the networks: tells the workers when to reload them.")
    network_count = fields.Integer(string="Networks", readonly=True)
    notice = fields.Char(string="Copyright", readonly=True)
    last_modified = fields.Char(readonly=True)
    last_check = fields.Datetime(readonly=True)
    last_update = fields.Datetime(string="Last Refreshed", readonly=True)
    failing_since = fields.Datetime(readonly=True)
    last_error = fields.Char(readonly=True)

    def write(self, vals):
        if vals.get("action", "block") != "block":
            lines = ["Blocklist no longer blocks: %s" % blocklist.name
                     for blocklist in self if blocklist.action == "block"]
            if lines:
                self.env["waf.event"]._log_settings_change(lines)
        result = super().write(vals)
        if vals.get("action", "off") != "off":
            # sudo: firewall managers may not touch scheduled actions; this
            # only asks our own one to run now instead of within 5 minutes
            self.env.ref("ow_shield.ir_cron_waf_blocklist").sudo()._trigger()
        return result

    # ---------------------------------------------------------- refreshing

    @api.model
    def _cron_refresh(self):
        due = fields.Datetime.now() - timedelta(minutes=REFRESH_MINUTES)
        for blocklist in self.search([
                ("action", "!=", "off"),
                "|", ("last_check", "=", False), ("last_check", "<=", due)]):
            blocklist._refresh()

    def _refresh(self):
        self.ensure_one()
        # download first, write after: the row stays unlocked meanwhile
        try:
            vals = self._download()
        except RefreshError as error:
            self._refresh_failed(str(error))
            return
        now = fields.Datetime.now()
        self.write(dict(vals, last_check=now, last_update=now,
                        failing_since=False, last_error=False))

    def _refresh_failed(self, message):
        now = fields.Datetime.now()
        previous = self.last_check
        since = self.failing_since or now
        self.write({"last_check": now, "failing_since": since,
                    "last_error": message})
        _logger.warning("OW Shield: blocklist %s not refreshed: %s",
                        self.name, message)
        # once per outage: on the first check past the limit
        alert_at = since + ALERT_AFTER
        if previous and previous < alert_at <= now:
            text = ("Blocklist %s has not been refreshed for %d days. The "
                    "last good version stays in use. Reason: %s"
                    % (self.name, ALERT_AFTER.days, message))
            self.env["waf.config"].get_singleton()._notify_admins(
                subject="OW Shield: blocklist not refreshed",
                body="<p>%s</p>" % text, chat=text, severity="medium")

    def _download(self):
        """Values of the new version, {} when nothing changed."""
        headers = {}
        if self.version and self.last_modified:
            headers["If-Modified-Since"] = self.last_modified
        deadline = time.monotonic() + DOWNLOAD_MAX_SECONDS
        content = bytearray()
        try:
            with requests.get(self.url, headers=headers, timeout=TIMEOUT,
                              allow_redirects=False, stream=True) as response:
                if response.status_code == 304 and headers:
                    return {}
                if response.status_code != 200:
                    raise RefreshError("The server answered HTTP %d"
                                       % response.status_code)
                for chunk in response.iter_content(65536):
                    content += chunk
                    if len(content) > DOWNLOAD_MAX_BYTES:
                        raise RefreshError("The file is too large")
                    if time.monotonic() > deadline:
                        raise RefreshError("The download takes too long")
                last_modified = response.headers.get("Last-Modified")
        except requests.RequestException as error:
            raise RefreshError(
                "No connection (%s)" % type(error).__name__) from None
        networks, notice = self._parse(bytes(content))
        text = "\n".join(networks)
        return {
            "networks": text,
            "version": hashlib.sha256(text.encode()).hexdigest(),
            "network_count": len(networks),
            "notice": notice,
            "last_modified": last_modified,
        }

    @api.model
    def _parse(self, content):
        """(networks, copyright notice) of a Spamhaus DROP file: one JSON
        object per line, the last one holding the number of records."""
        found, metadata = [], {}
        try:
            for line in content.decode().splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("type") == "metadata":
                    metadata = row
                else:
                    found.append(ipaddress.ip_network(row["cidr"]))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise RefreshError("The file has an unknown format") from None
        if not found or metadata.get("records") != len(found):
            raise RefreshError("The file is incomplete")
        usable = [net for net in found if self._is_usable(net)]
        if len(usable) < len(found):
            _logger.warning(
                "OW Shield: %d private or too wide networks in a blocklist "
                "were skipped", len(found) - len(usable))
        if not usable:
            raise RefreshError("The file has no usable networks")
        # the terms of use ask to keep the date and the copyright text
        notice = str(metadata.get("copyright") or "")
        try:
            published = fields.Datetime.to_string(
                fields.Datetime.to_datetime("1970-01-01")
                + timedelta(seconds=metadata["timestamp"]))
            notice = "%s, %s UTC" % (notice, published)
        except (KeyError, TypeError, OverflowError):
            pass
        return [str(net) for net in usable], notice

    @api.model
    def _is_usable(self, net):
        if net.prefixlen < MIN_PREFIX[net.version]:
            return False
        if net.version == 6:
            return net.subnet_of(GLOBAL_V6)
        return not any(net.overlaps(special) for special in SPECIAL_V4)
