# Part of ow_mail.
"""One odd message must not be unreadable, and an attached message must not
pass for the message it is attached to."""
import base64
import email
from unittest.mock import Mock, patch

from odoo.tests import TransactionCase, tagged

from ..models import ow_mail_imap as imap_utils

HEAD = (b"From: Kim <kim@acme.test>\r\nTo: demo@ow.test\r\nSubject: outer\r\n"
        b"Message-ID: <outer@acme.test>\r\nMIME-Version: 1.0\r\n")
INNER = (b"From: boss@corp.test\r\nSubject: Inner: subject\r\n"
         b"X-Long: " + b"word " * 40 + b"\r\n"
         b"Content-Type: text/html\r\n\r\n<b>INNER HTML</b>\r\n")


def _with_attached_mail(headers=b"", inner=INNER):
    return email.message_from_bytes(
        HEAD + b"Content-Type: multipart/mixed; boundary=B\r\n\r\n"
        b"--B\r\nContent-Type: text/plain\r\n\r\nOUTER TEXT\r\n"
        b"--B\r\nContent-Type: message/rfc822\r\n" + headers + b"\r\n" + inner
        + b"\r\n--B--\r\n")


@tagged("post_install", "-at_install", "ow_mail")
class TestMalformedMail(TransactionCase):

    def _text(self, charset, body):
        return imap_utils.extract_parts(email.message_from_bytes(
            HEAD + b"Content-Type: text/plain; charset=" + charset
            + b"\r\n\r\n" + body))[0].strip()

    def test_unknown_charset(self):
        for charset in (b"x-unknown", b"unknown-8bit", b"hex"):
            with self.subTest(charset=charset):
                self.assertEqual(self._text(charset, "caf\u00e9".encode()), "caf\u00e9")
                self.assertEqual(self._text(charset, b"caf\xe9"), "caf\u00e9")

    def test_known_charset(self):
        self.assertEqual(self._text(b"iso-8859-15", b"\xa4 5"), "\u20ac 5")
        self.assertEqual(self._text(b"utf-8", b"a\xffb"), "a\ufffdb")

    def test_raw_8bit_message_id_does_not_break_the_list(self):
        def row(uid, message_id):
            return [(b"%d (UID %d FLAGS () RFC822.SIZE 9 BODY[HEADER.FIELDS (X)] {9}"
                     % (uid, uid),
                     b"Subject: s\r\nFrom: a@b.test\r\nMessage-ID: " + message_id
                     + b"\r\nIn-Reply-To: " + message_id
                     + b"\r\nReferences: " + message_id + b"\r\n\r\n"), b")"]

        conn = Mock()
        conn.uid.return_value = ("OK", row(1, b"<ok@x>") + row(2, b"<caf\xe9@x>"))
        rows = imap_utils.fetch_envelopes(conn, [1, 2])
        self.assertEqual([r["uid"] for r in rows], [1, 2])
        self.assertEqual(rows[0]["message_id"], "<ok@x>")
        self.assertIsInstance(rows[1]["message_id"], str)

    def test_odd_part_headers(self):
        _text, _html, inline, atts = imap_utils.extract_parts(email.message_from_bytes(
            HEAD + b"Content-Type: multipart/mixed; boundary=B\r\n\r\n"
            b"--B\r\nContent-Type: image/png\r\nContent-ID: <caf\xe9>\r\n\r\nx\r\n"
            b"--B\r\nContent-Type: image/png; name*=a\x00b''c.png\r\n\r\nx\r\n--B--\r\n"))
        self.assertEqual((len(inline), len(atts)), (1, 1))

    def test_invite_with_impossible_date(self):
        def invite(start):
            return imap_utils.extract_invite(email.message_from_bytes(
                HEAD + b"Content-Type: text/calendar; charset=x-unknown\r\n\r\n"
                b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Overleg\r\n"
                + start + b"\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"),
                default_tz="Europe/Amsterdam")

        for start in (b"DTSTART:20261345T990000Z", b"DTSTART:20261345",
                      b"DTSTART;VALUE=DATE:20260230", b"DTSTART:morgen"):
            with self.subTest(start=start):
                parsed = invite(start)
                self.assertEqual(parsed["summary"], "Overleg")
                self.assertIsNone(parsed["dtstart_iso"])
        self.assertEqual(invite(b"DTSTART:20260418T140000Z")["dtstart_iso"],
                         "2026-04-18T14:00:00+00:00")
        self.assertEqual(invite(b"DTSTART:20260418T140000")["dtstart_iso"],
                         "2026-04-18T12:00:00+00:00")
        self.assertEqual(invite(b"DTSTART;VALUE=DATE:20260418")["dtstart_iso"],
                         "2026-04-18")

    def test_attached_mail_is_an_attachment(self):
        text, html, inline, atts = imap_utils.extract_parts(_with_attached_mail())
        self.assertEqual(text.strip(), "OUTER TEXT")
        self.assertFalse(html)
        self.assertFalse(inline)
        self.assertEqual(len(atts), 1)
        self.assertEqual(atts[0]["section"], "2")
        self.assertEqual(atts[0]["filename"], "Inner subject.eml")
        self.assertGreater(atts[0]["size"], 0)

    def _attached(self, msg):
        return next(part for part, _section, kind in imap_utils.walk_parts(msg)
                    if kind == "attachment")

    def test_attached_mail_content(self):
        part = self._attached(_with_attached_mail(
            b'Content-Disposition: attachment; filename="fwd.eml"\r\n'))
        self.assertEqual(imap_utils.part_filename(part), "fwd.eml")
        self.assertEqual(imap_utils.part_payload(part).replace(b"\r\n", b"\n").strip(),
                         INNER.replace(b"\r\n", b"\n").strip())

    def test_attached_mail_in_base64(self):
        part = self._attached(_with_attached_mail(
            b"Content-Transfer-Encoding: base64\r\n",
            base64.encodebytes(INNER)))
        self.assertEqual(imap_utils.part_payload(part), INNER)

    def test_mail_that_is_only_an_attached_mail(self):
        msg = email.message_from_bytes(
            HEAD + b"Content-Type: message/rfc822\r\n\r\n" + INNER)
        text, html, _inline, atts = imap_utils.extract_parts(msg)
        self.assertFalse(text or html)
        self.assertEqual(atts[0]["section"], "1")

    def test_delivery_report(self):
        msg = email.message_from_bytes(
            HEAD + b"Content-Type: multipart/report; boundary=B\r\n\r\n"
            b"--B\r\nContent-Type: text/plain\r\n\r\nNot delivered\r\n"
            b"--B\r\nContent-Type: message/delivery-status\r\n\r\n"
            b"Reporting-MTA: dns; mx\r\n\r\nFinal-Recipient: rfc822; a@b.c\r\n"
            b"--B\r\nContent-Type: text/rfc822-headers\r\n\r\nSubject: x\r\n--B--\r\n")
        text, _html, _inline, atts = imap_utils.extract_parts(msg)
        self.assertEqual(text.strip(), "Not delivered")
        self.assertIn(b"Final-Recipient: rfc822; a@b.c", imap_utils.part_payload(
            self._attached(msg)))
        self.assertEqual(len(atts), 2)

    def test_attached_mail_can_be_sent_on(self):
        account = self.env["ow.mail.account"].new({"name": "A", "email": "a@ow.test"})
        out = account._build_outgoing("b@ow.test", "", "s", "<p>x</p>", attachments=[{
            "content": INNER, "filename": "fwd.eml",
            "maintype": "message", "subtype": "rfc822"}])
        part = self._attached(email.message_from_bytes(out.as_bytes()))
        self.assertEqual(imap_utils.part_filename(part), "fwd.eml")
        self.assertEqual(imap_utils.part_payload(part), INNER)


@tagged("post_install", "-at_install", "ow_mail")
class TestSenderIsNoFollower(TransactionCase):

    def test_sender_gets_no_later_messages(self):
        user = self.env.ref("base.user_admin")
        user.partner_id.email = "admin@ow.test"
        account = self.env["ow.mail.account"].create({
            "name": "A", "email": "demo@ow.test", "user_id": user.id,
            "imap_host": "imap.ow.test", "imap_login": "x", "imap_password": "x",
            "smtp_host": "smtp.ow.test",
        })
        folder = self.env["ow.mail.folder"].create({
            "account_id": account.id, "name": "INBOX", "full_path": "INBOX",
            "kind": "inbox",
        })
        sender, record = self.env["res.partner"].create([
            {"name": "Kim", "email": "kim@acme.test"}, {"name": "Case"}])
        Link = self.env["ow.mail.record.link"].with_user(user)
        raw = _with_attached_mail().as_bytes()
        with patch.object(type(Link), "_fetch_raw", lambda s, folder, uid: raw):
            message = Link.attach_email(
                folder.with_user(user), 1, "res.partner", record.id)
        # still filed under the sender's name, with the attached mail as a file
        self.assertEqual(message.author_id, sender)
        self.assertEqual(message.attachment_ids.mapped("name"), ["Inner subject.eml"])
        self.assertNotIn("INNER HTML", message.body)
        self.assertNotIn(sender, record.message_partner_ids)
        later = record.with_user(user).message_post(
            body="internal", message_type="comment", subtype_xmlid="mail.mt_comment")
        self.assertNotIn(sender, later.sudo().notified_partner_ids)
