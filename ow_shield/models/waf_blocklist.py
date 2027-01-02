import hashlib
import ipaddress
import json
import logging
import math
import re
import socket
import time
from datetime import timedelta

import requests
from markupsafe import Markup
from urllib3.util import parse_url

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

TIMEOUT = 10                 # seconds without any data
DOWNLOAD_MAX_SECONDS = 30    # for the whole file
DOWNLOAD_MAX_BYTES = 5 * 1024 * 1024
MAX_NETWORKS = 50000         # compiling this takes every worker about 1 s
ALERT_AFTER = timedelta(days=3)
MIN_INTERVAL = timedelta(hours=1)    # the limit of Spamhaus, for any list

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

    name = fields.Char(required=True)
    url = fields.Char(
        string="Source", required=True,
        help="Address of the list, starting with https://. A text file with "
             "one address or network per line, or a file in the JSON format "
             "of Spamhaus DROP.")
    is_shipped = fields.Boolean(compute="_compute_is_shipped")
    action = fields.Selection(
        [("off", "Off"), ("log", "Log only"), ("block", "Block")],
        required=True, default="off",
        help="Log only: visitors on this list are recorded in the traffic "
             "log. Block: they are refused, once the firewall mode is "
             "Enforce. Allow entries always win.")
    refresh_hours = fields.Integer(
        string="Refresh Every (Hours)", required=True, default=1,
        help="1 to 168 hours (a week). Follow the terms of the publisher: "
             "downloading too often can get your server refused. After a "
             "failed refresh the next attempt is an hour later.")
    networks = fields.Text(
        string="Network List", readonly=True, prefetch=False)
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

    _url_uniq = models.Constraint(
        "UNIQUE(url)", "This blocklist is already there.")
    _refresh_hours_range = models.Constraint(
        "CHECK(refresh_hours BETWEEN 1 AND 168)",
        "Refresh a blocklist every 1 to 168 hours.")

    def _compute_is_shipped(self):
        external_ids = self._get_external_ids()
        for blocklist in self:
            blocklist.is_shipped = any(
                xmlid.startswith("ow_shield.")
                for xmlid in external_ids.get(blocklist._origin.id, ()))

    @api.constrains("url")
    def _check_url(self):
        for blocklist in self:
            try:
                parts = parse_url(blocklist.url)
            except ValueError:
                parts = None
            if not parts or parts.scheme != "https" or not parts.host:
                raise ValidationError(_(
                    "The source of a blocklist must be a full address "
                    "starting with https://."))

    @api.model_create_multi
    def create(self, vals_list):
        blocklists = super().create(vals_list)
        if any(blocklist.action != "off" for blocklist in blocklists):
            self._trigger_refresh()
        return blocklists

    def write(self, vals):
        # an upgrade of the module (superuser) may correct its own lists
        if not self.env.su and {"name", "url"} & vals.keys() and any(
                blocklist.is_shipped for blocklist in self):
            raise UserError(_(
                "The name and source of a built-in blocklist are fixed. Add "
                "your own blocklist instead."))
        moved = self.filtered(
            lambda blocklist: "url" in vals and blocklist.url != vals["url"])
        blocking = self.filtered(lambda blocklist: blocklist.action == "block")
        if vals.get("action", "block") != "block":
            self._announce("Blocklist no longer blocks: %s", blocking)
        else:
            self._announce("Source of blocklist changed: %s", blocking & moved)
        result = super().write(vals)
        if moved:
            # the networks and the dates belong to the old source
            super(WafBlocklist, moved).write(dict.fromkeys((
                "networks", "version", "network_count", "notice",
                "last_modified", "last_check", "last_update",
                "failing_since", "last_error"), False))
        if vals.get("action", "off") != "off" or any(
                blocklist.action != "off" for blocklist in moved):
            self._trigger_refresh()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_shipped(self):
        if any(blocklist.is_shipped for blocklist in self):
            raise UserError(_(
                "A built-in blocklist cannot be deleted. Switch it off "
                "instead."))
        self._announce(
            "Blocklist deleted: %s",
            self.filtered(lambda blocklist: blocklist.action == "block"))

    @api.model
    def _announce(self, text, blocklists):
        """Record weakened protection; call this before the change."""
        if blocklists:
            self.env["waf.event"]._log_settings_change(
                [text % blocklist.name for blocklist in blocklists])

    @api.model
    def _trigger_refresh(self):
        # sudo: firewall managers may not touch scheduled actions; this
        # only asks our own one to run now instead of within 5 minutes
        self.env.ref("ow_shield.ir_cron_waf_blocklist").sudo()._trigger()

    # ---------------------------------------------------------- refreshing

    @api.model
    def _cron_refresh(self):
        now = fields.Datetime.now()
        for blocklist in self.search([("action", "!=", "off")]):
            # a failure must not leave a daily list a day behind
            hours = 1 if blocklist.last_error else blocklist.refresh_hours
            last_check = blocklist.last_check
            if not last_check or last_check <= now - timedelta(hours=hours):
                blocklist._refresh()

    def action_fetch_now(self):
        """Download the list at once, also when it is off: a way to try a
        source before it blocks anybody."""
        self.ensure_one()
        self.check_access("write")
        since = self.last_check and fields.Datetime.now() - self.last_check
        if since and since < MIN_INTERVAL:
            kind = "warning"
            message = _(
                "This list was already checked less than an hour ago. Try "
                "again in %s minutes: publishers refuse servers that "
                "download too often.",
                math.ceil((MIN_INTERVAL - since).total_seconds() / 60))
        else:
            self._refresh()
            if self.last_error:
                kind, message = "danger", self.last_error
            else:
                kind = "success"
                message = _("%s networks loaded.", self.network_count)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"title": self.name, "message": message, "type": kind,
                       "next": {"type": "ir.actions.client",
                                "tag": "soft_reload"}},
        }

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
            text = ("Blocklist %s has not been refreshed for %d days. %s "
                    "Reason: %s" % (
                        self.name, ALERT_AFTER.days,
                        "The last good version stays in use." if self.version
                        else "There is no earlier version to use.", message))
            self.env["waf.config"].get_singleton()._notify_admins(
                subject="OW Shield: blocklist not refreshed",
                body=Markup("<p>%s</p>") % text, chat=text, severity="medium")

    def _check_host(self):
        """Refuse a source inside the network of the server.

        A firewall manager chooses the address, the server opens it. A name
        that points elsewhere by the time of the download gains nothing: no
        request is sent before the certificate matches the name.
        """
        parts = parse_url(self.url)
        try:
            found = socket.getaddrinfo(
                parts.host.strip("[]"), parts.port or 443,
                type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            raise RefreshError("The server name is unknown") from None
        for *_info, address in found:
            ip = ipaddress.ip_address(address[0].split("%")[0])
            if not ip.is_global or not self._is_usable(
                    ipaddress.ip_network(ip)):
                raise RefreshError("The source is not on the public internet")

    def _download(self):
        """Values of the new version, {} when nothing changed."""
        if not self.is_shipped:
            self._check_host()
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
                if 300 <= response.status_code < 400:
                    raise RefreshError("The list has moved: enter the address "
                                       "it forwards to")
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
        """(networks, copyright notice) of a downloaded file."""
        text = content.decode("utf-8-sig", errors="replace")
        try:
            if text.lstrip().startswith("{"):
                found, notice = self._parse_drop(text)
            else:
                found, notice = self._parse_text(text), False
        except (ValueError, KeyError, TypeError, AttributeError):
            raise RefreshError("The file has an unknown format") from None
        if not found:
            raise RefreshError("The file is empty")
        if len(found) > MAX_NETWORKS:
            raise RefreshError(
                "The list has more than %d networks" % MAX_NETWORKS)
        usable = [net for net in found if self._is_usable(net)]
        if len(usable) < len(found):
            _logger.warning(
                "OW Shield: %d private or too wide networks in a blocklist "
                "were skipped", len(found) - len(usable))
        if not usable:
            raise RefreshError("The file has no usable networks")
        return [str(net) for net in usable], notice

    @api.model
    def _parse_text(self, text):
        """One address or network per line; # and ; start a comment.

        Anything else on a line makes the whole file unknown: in a table the
        first column alone would be a guess.
        """
        lines = (re.split("[#;]", line, maxsplit=1)[0].strip()
                 for line in text.splitlines())
        return [ipaddress.ip_network(line, strict=False)
                for line in lines if line]

    @api.model
    def _parse_drop(self, text):
        """Spamhaus DROP: one JSON object per line, the last one holding the
        number of records."""
        found, metadata = [], {}
        for line in text.splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("type") == "metadata":
                metadata = row
            else:
                found.append(ipaddress.ip_network(row["cidr"]))
        if metadata.get("records") != len(found):
            raise RefreshError("The file is incomplete")
        # the terms of use ask to keep the date and the copyright text
        notice = str(metadata.get("copyright") or "")
        try:
            published = fields.Datetime.to_string(
                fields.Datetime.to_datetime("1970-01-01")
                + timedelta(seconds=metadata["timestamp"]))
            notice = "%s, %s UTC" % (notice, published)
        except (KeyError, TypeError, OverflowError):
            pass
        return found, notice

    @api.model
    def _is_usable(self, net):
        if net.prefixlen < MIN_PREFIX[net.version]:
            return False
        if net.version == 6:
            return net.subnet_of(GLOBAL_V6)
        return not any(net.overlaps(special) for special in SPECIAL_V4)
