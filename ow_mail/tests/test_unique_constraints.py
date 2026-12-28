# Part of ow_mail.
"""The unique constraints exist in the database, not just in the code."""
from psycopg2 import IntegrityError

from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install", "ow_mail")
class TestUniqueConstraints(TransactionCase):

    def test_duplicates_are_refused(self):
        user = self.env.ref("base.user_admin")
        account = self.env["ow.mail.account"].create({
            "name": "A", "email": "a@ow.test", "user_id": user.id,
            "imap_host": "imap.ow.test", "imap_login": "x", "imap_password": "x",
            "smtp_host": "smtp.ow.test",
        })
        self.env["ow.mail.preferences"].search([]).unlink()
        for model, vals in (
            ("ow.mail.tag", {"name": "Uniq", "user_id": user.id}),
            ("ow.mail.contact", {"name": "U", "email": "u@x.test", "user_id": user.id}),
            ("ow.mail.trusted.sender", {"email": "u@x.test", "user_id": user.id}),
            ("ow.mail.preferences", {"user_id": user.id}),
            ("ow.mail.folder", {"name": "U", "full_path": "U", "account_id": account.id}),
        ):
            with self.subTest(model=model):
                self.env[model].create(dict(vals))
                with mute_logger("odoo.sql_db"), self.cr.savepoint(), \
                        self.assertRaises(IntegrityError):
                    self.env[model].create(dict(vals))
                    self.env.flush_all()
