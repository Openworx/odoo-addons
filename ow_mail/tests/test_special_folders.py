# Part of ow_mail.
"""An account's special folders can only be folders of that account.

``inbox_folder_id`` and friends are plain Many2one fields: the ORM does not
check read access on their target, and the field ``domain`` only binds the
UI. The counts cron follows them as superuser, so a pointer to another
user's folder must neither be storable nor be acted upon.
"""
from unittest.mock import MagicMock, patch

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from ..models.ow_mail_account import SPECIAL_FOLDER_FIELDS

_STATUS = "odoo.addons.ow_mail.models.ow_mail_imap.status_counts"


@tagged("post_install", "-at_install", "ow_mail")
class TestSpecialFolders(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        group_user = cls.env.ref("base.group_user").id
        cls.user_a, cls.user_b = (
            cls.env["res.users"].create({
                "name": f"Special {x}", "login": f"ow_special_{x}",
                "groups_id": [(4, group_user)],
            })
            for x in ("a", "b")
        )
        cls.account_a, cls.account_b = (
            cls.env["ow.mail.account"].create(cls._account_vals(user))
            for user in (cls.user_a, cls.user_b)
        )
        cls.folder_a, cls.folder_b = (
            cls.env["ow.mail.folder"].create({
                "account_id": account.id, "name": "INBOX",
                "full_path": "INBOX", "kind": "inbox",
            })
            for account in (cls.account_a, cls.account_b)
        )

    @staticmethod
    def _account_vals(user):
        return {
            "name": user.name, "email": f"{user.login}@ow.test",
            "user_id": user.id, "state": "confirmed",
            "imap_host": "imap.ow.test", "imap_port": 993, "imap_ssl": True,
            "imap_login": user.login, "imap_password": "x",
            "smtp_host": "smtp.ow.test", "smtp_port": 465,
            "smtp_encryption": "ssl", "smtp_same_as_imap": True,
            "notify_new_mail": True, "auto_link_replies": True,
        }

    def _force(self, field_name, folder):
        """Store a pointer behind the constraint's back, like a row written
        before the constraint existed."""
        self.env.flush_all()
        self.env.cr.execute(
            f"UPDATE ow_mail_account SET {field_name} = %s WHERE id = %s",
            (folder.id, self.account_a.id))
        self.env.invalidate_all()

    def _cron_handled_accounts(self):
        """Run the real cron with IMAP mocked; return the accounts whose
        inbox was checked for new mail and for replies to auto-file."""
        checked, linked = [], []
        Account = type(self.account_a)
        with (
            patch.object(Account, "_imap_connect", return_value=MagicMock()),
            patch.object(Account, "_check_new_mail",
                         lambda s, acc, conn, utils: checked.append(acc.id)),
            patch.object(Account, "_auto_link_new_mail",
                         lambda s, acc, conn, utils: linked.append(acc.id)),
            patch(_STATUS, return_value=(0, 0)),
            patch.object(self.env.cr, "commit", lambda: None),
        ):
            self.env["ow.mail.account"]._cron_refresh_counts()
        return checked, linked

    def test_cannot_point_at_another_users_folder(self):
        account = self.account_a.with_user(self.user_a)
        for field_name in SPECIAL_FOLDER_FIELDS.values():
            with self.subTest(field=field_name), \
                    self.assertRaises(ValidationError):
                account.write({field_name: self.folder_b.id})

    def test_cannot_create_account_with_another_users_folder(self):
        vals = self._account_vals(self.user_a)
        vals["inbox_folder_id"] = self.folder_b.id
        with self.assertRaises(ValidationError):
            self.env["ow.mail.account"].with_user(self.user_a).create(vals)

    def test_own_folder_is_accepted(self):
        account = self.account_a.with_user(self.user_a)
        for field_name in SPECIAL_FOLDER_FIELDS.values():
            account.write({field_name: self.folder_a.id})
            self.assertEqual(account[field_name], self.folder_a)
            account.write({field_name: False})

    def test_cron_ignores_foreign_inbox(self):
        self.account_b.inbox_folder_id = self.folder_b
        self._force("inbox_folder_id", self.folder_b)
        checked, linked = self._cron_handled_accounts()
        self.assertNotIn(self.account_a.id, checked)
        self.assertNotIn(self.account_a.id, linked)
        # the rightful owner keeps being served
        self.assertIn(self.account_b.id, checked)
        self.assertIn(self.account_b.id, linked)

    def test_sync_repairs_foreign_pointers(self):
        self._force("inbox_folder_id", self.folder_b)
        self._force("sent_folder_id", self.folder_b)
        account = self.account_a.with_user(self.user_a)
        account._map_special_folders()
        self.assertEqual(account.inbox_folder_id, self.folder_a)
        self.assertFalse(account.sent_folder_id)
