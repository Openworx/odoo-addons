import json
import logging
import re
import smtplib
from datetime import timedelta
from urllib.parse import urlsplit, urlunsplit

import requests

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import email_normalize, plaintext2html

from odoo.addons.base.models.ir_mail_server import MailDeliveryException

_logger = logging.getLogger(__name__)

TIMEOUT = 10             # seconds per delivery
BATCH = 50               # messages per cron run
GIVE_UP_HOURS = 24       # an undeliverable message is dropped after this
BODY_MAX = 2500          # characters; Google Chat and ntfy cap at 4096

# HTTP statuses worth another try: everything the administrator can still fix
# (credentials, a restored webhook) or that passes by itself. Any other 4xx
# means this very message is refused, and it would block the ones behind it.
RETRY_4XX = (401, 403, 404, 408, 429)

NTFY_PRIORITY = {"critical": 5, "high": 4, "medium": 3}
_MATTERMOST_MD = re.compile(r"([\\`*_\[\]()#|~<>!])")


class DeliveryError(Exception):
    """Failed delivery. The message is safe to store and show: it never holds
    the channel URL, which is itself the credential on most services."""

    def __init__(self, message, permanent=False):
        super().__init__(message)
        self.permanent = permanent


def _defang(text):
    # names and logins in an alert can come from an attacker: keep them from
    # turning into a clickable link in the chat
    return text.replace("://", ":\u200b//")


def _escape_slack(text):
    # also stops <!channel> and <http://...|label>
    return (_defang(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _escape_mattermost(text):
    return _MATTERMOST_MD.sub(r"\\\1", _defang(text)).replace("@", "@\u200b")


def _escape_google(text):
    # Google Chat has no escape syntax; <users/all> would mention everyone
    return _defang(text).replace("<", "‹").replace(">", "›")


class WafAlertChannel(models.Model):
    _name = "waf.alert.channel"
    _description = "OW Shield Alert Channel"
    _order = "name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    kind = fields.Selection(
        [("email", "E-mail"), ("ntfy", "ntfy"), ("mattermost", "Mattermost"),
         ("slack", "Slack"), ("google_chat", "Google Chat"),
         ("webhook", "Webhook (JSON)")],
        string="Service", required=True, default="email")
    email = fields.Char(
        string="E-mail Address", copy=False,
        help="Several addresses are separated by commas.")
    url = fields.Char(
        string="URL", copy=False,
        help="ntfy: the topic address, e.g. https://ntfy.example.com/odoo. "
             "Webhook: the address that receives the alerts. "
             "Other services: the incoming webhook address. Treat it as a "
             "password: whoever knows it can post to (ntfy: also read) the "
             "channel.")
    token = fields.Char(
        string="Access Token", copy=False,
        help="Sent as 'Authorization: Bearer <token>'. Only for a protected "
             "ntfy topic or webhook.")
    last_sent = fields.Datetime(readonly=True, copy=False)
    last_error = fields.Char(readonly=True, copy=False)

    @api.model
    def _are_emails(self, text):
        """Every part has to be an address: one that is silently skipped is
        somebody who never gets an alert."""
        parts = [part for part in re.split(r"[,;\n]", text or "")
                 if part.strip()]
        return bool(parts) and all(map(email_normalize, parts))

    @api.constrains("kind", "email")
    def _check_email(self):
        for channel in self:
            if channel.kind == "email" \
                    and not self._are_emails(channel.email):
                raise ValidationError(_(
                    "Enter a valid e-mail address, or several separated by "
                    "commas."))

    @api.constrains("kind", "url")
    def _check_url(self):
        for channel in self:
            if channel.kind == "email":
                continue
            try:
                parts = urlsplit((channel.url or "").strip())
                valid = (parts.scheme in ("http", "https")
                         and bool(parts.hostname))
            except ValueError:
                valid = False
            if not valid:
                raise ValidationError(_(
                    "Enter the complete address of the channel, starting "
                    "with https://."))
            if channel.kind in ("slack", "google_chat") \
                    and parts.scheme != "https":
                raise ValidationError(_(
                    "Slack and Google Chat only accept https:// addresses."))
            if channel.kind == "ntfy" and not parts.path.strip("/"):
                raise ValidationError(_(
                    "The ntfy address must end with the topic, for example "
                    "https://ntfy.example.com/odoo."))

    # ------------------------------------------------- tamper awareness

    def _announce(self, vals=None):
        """Tell every channel, this one included, that alerting is about to
        change: switching alerts off must not be the silent first step."""
        lines = []
        for channel in self.filtered("active"):
            if vals is None:
                lines.append("Alert channel deleted: %s" % channel.name)
            elif "active" in vals and not vals["active"]:
                lines.append("Alert channel switched off: %s" % channel.name)
            elif any(f in vals and (vals[f] or False) != (channel[f] or False)
                     for f in ("kind", "url", "token", "email")):
                lines.append("Alert channel now posts elsewhere: %s"
                             % channel.name)
        if lines:
            self.env["waf.event"]._log_settings_change(lines)

    @api.model
    def _email_channels(self):
        return self.sudo().with_context(active_test=True).search(
            [("kind", "=", "email")])

    @api.model
    def _announce_first_email(self, name):
        """Without an e-mail channel every administrator is mailed; the first
        one ends that, so they hear it while they still can."""
        if not self._email_channels():
            self.env["waf.event"]._log_settings_change([
                "Alert e-mails no longer go to all administrators, only to "
                "the channel: %s" % name])

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("active", True) \
                    and vals.get("kind", "email") == "email":
                self._announce_first_email(vals.get("name") or "")
                break
        return super().create(vals_list)

    def write(self, vals):
        self._announce(vals)
        for channel in self:
            if vals.get("active", channel.active) \
                    and vals.get("kind", channel.kind) == "email" \
                    and not (channel.active and channel.kind == "email"):
                channel._announce_first_email(channel.name)
                break
        return super().write(vals)

    def unlink(self):
        self._announce()
        return super().unlink()

    # ---------------------------------------------------------- queueing

    @api.model
    def _queue(self, title, body="", severity="high"):
        """Queue one alert for every active chat channel. E-mail has its own
        queue, see waf.config._notify_admins.

        Never posts here: alerts arise inside attacker-triggered requests and
        inside users' transactions, and neither may wait for a chat server.
        """
        channels = self.sudo().with_context(active_test=True).search(
            [("kind", "!=", "email")])
        if not channels:
            return
        self.env["waf.alert.message"].sudo().create([{
            "channel_id": channel.id,
            "title": title,
            "body": body,
            "severity": severity,
        } for channel in channels])
        cron = self.env.ref("ow_shield.ir_cron_waf_alert_mail",
                            raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()

    # ---------------------------------------------------------- delivery

    def _payload(self, title, body, severity):
        """(url, json payload, headers) for one message."""
        self.ensure_one()
        url = self.url.strip()
        body = body or ""
        if len(body) > BODY_MAX:
            body = body[:BODY_MAX] + "…"
        headers = {}
        if self.kind in ("ntfy", "webhook") and self.token:
            headers["Authorization"] = "Bearer %s" % self.token.strip()
        if self.kind == "webhook":
            # plain text: how to escape it depends on what the receiver does
            return url, {
                "source": "ow_shield",
                "database": self.env.cr.dbname,
                "url": self.env["ir.config_parameter"].sudo().get_param(
                    "web.base.url") or "",
                "severity": severity,
                "title": title,
                "message": body,
            }, headers
        if self.kind == "ntfy":
            # publish as JSON on the server root: unlike the header variant
            # this carries any character in the title
            parts = urlsplit(url)
            base, _sep, topic = parts.path.rstrip("/").rpartition("/")
            payload = {
                "topic": topic,
                "title": _defang(title),
                "message": _defang(body or title),
                "priority": NTFY_PRIORITY.get(severity, 3),
                "tags": ["rotating_light" if severity == "critical"
                         else "warning"],
            }
            return (urlunsplit((parts.scheme, parts.netloc, base + "/",
                                "", "")), payload, headers)
        if self.kind == "mattermost":
            esc, bold = _escape_mattermost, "**%s**"
        elif self.kind == "slack":
            esc, bold = _escape_slack, "*%s*"
        else:
            esc, bold = _escape_google, "*%s*"
        text = bold % esc(title)
        if body:
            text += "\n" + esc(body)
        return url, {"text": text}, {}

    def _post(self, title, body, severity):
        """Deliver one message; raises DeliveryError."""
        if self.kind == "email":
            self._send_mail(title, body)
            return
        url, payload, headers = self._payload(title, body, severity)
        try:
            # no redirects: they would carry the alert (and the token) to an
            # address nobody configured
            response = requests.post(
                url, data=json.dumps(payload).encode(),
                headers=dict(headers, **{"Content-Type": "application/json"}),
                timeout=TIMEOUT, allow_redirects=False, stream=True)
            status = response.status_code
            response.close()
        except (requests.RequestException, ValueError) as error:
            # the text of a requests exception contains the full URL
            raise DeliveryError(
                "No connection (%s)" % type(error).__name__) from None
        if not 200 <= status < 300:
            raise DeliveryError(
                "The server answered HTTP %d" % status,
                permanent=400 <= status < 500 and status not in RETRY_4XX)

    def _send_mail(self, title, body):
        """Mail this channel at once. Only for the test button and for what
        was queued before a chat channel became an e-mail channel."""
        # sudo: a firewall manager has no rights on outgoing mail
        mail = self.env["mail.mail"].sudo().create({
            "subject": title,
            "body_html": plaintext2html(body or title),
            "email_to": self.email,
        })
        try:
            mail.send(raise_exception=True)
        except (MailDeliveryException, smtplib.SMTPException,
                OSError) as error:
            reason = " ".join(str(part) for part in error.args if part)
        else:
            if not mail.exists() or mail.state != "exception":
                return
            reason = mail.failure_reason or ""
        mail.exists().unlink()      # or the mail queue sends it later on
        raise DeliveryError(
            "The mail server refused the message: %s" % reason[:200])

    def action_send_test(self):
        self.ensure_one()
        try:
            self._post("OW Shield: test message",
                       "Alerts of this Odoo server arrive in this channel.\n"
                       + self.env["waf.event"]._instance_line(), "medium")
        except DeliveryError as error:
            self.last_error = str(error)
            kind, message = "danger", str(error)
        else:
            self.write({"last_sent": fields.Datetime.now(),
                        "last_error": False})
            kind, message = "success", _("The test message was delivered.")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"title": self.name, "message": message, "type": kind,
                       "next": {"type": "ir.actions.client",
                                "tag": "soft_reload"}},
        }


class WafAlertMessage(models.Model):
    _name = "waf.alert.message"
    _description = "OW Shield Queued Chat Alert"
    _order = "id"

    channel_id = fields.Many2one("waf.alert.channel", required=True,
                                 index=True, ondelete="cascade")
    title = fields.Char(required=True)
    body = fields.Text()
    severity = fields.Char()

    @api.model
    def _flush_queue(self):
        """Deliver queued messages, oldest first. A channel that fails is left
        alone until the next run, so one dead server costs one timeout.

        Messages queued before a channel was archived are still delivered: the
        announcement that it was switched off is one of them.
        """
        in_cron = bool(self.env.context.get("ir_cron_progress_id"))
        expired = fields.Datetime.now() - timedelta(hours=GIVE_UP_HOURS)
        sent, failing = 0, []
        for _attempt in range(BATCH):
            # searched again for each one: what waits for a dead channel must
            # not take the places of messages for the others
            message = self.search(
                [("channel_id", "not in", failing)], limit=1)
            if not message:
                break
            channel = message.channel_id
            try:
                channel._post(message.title, message.body, message.severity)
            except DeliveryError as error:
                channel.last_error = str(error)
                _logger.warning("OW Shield: alert channel %s (%d): %s",
                                channel.name, channel.id, error)
                if error.permanent:
                    message.unlink()
                else:
                    failing.append(channel.id)
                    self.search([("channel_id", "=", channel.id),
                                 ("create_date", "<", expired)]).unlink()
            else:
                channel.write({"last_sent": fields.Datetime.now(),
                               "last_error": False})
                message.unlink()
                sent += 1
            if in_cron:
                # a delivered message must not go out twice when a later step
                # of this run fails
                self.env.cr.commit()
        return sent
