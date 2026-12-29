# -*- coding: utf-8 -*-
"""Secrets must not reach the AI provider, and the assistant must not widen
the access of the MCP server.

Two layers: whole models that only exist to hold credentials or access
rules, and text fields whose name says they hold a secret, on any model.
"""
import json

from odoo.tests import TransactionCase, new_test_user, tagged

from ..engine.tools_registry import ToolContext, run_tool
from ..utils.access import ModelAccessError, check_model_access, is_model_blocked, is_secret_field

SECRET = 'S3CRET-guest-token'


class TestCredentialModels(TransactionCase):

    def test_models_with_credentials_or_access_rules_are_blocked(self):
        for name in (
                'auth.passkey.key', 'calendar.provider.config', 'certificate.key', 'fetchmail.server',
                'google.gmail.mixin', 'iap.account', 'mail.ice.server', 'microsoft.outlook.mixin',
                'online.bank.statement.provider', 'ow.mail.account', 'ow.mcp.config', 'ow.mcp.model.access',
                'ow.mcp.oauth.client', 'owx.domain.config', 'payment.provider', 'payment.token',
                'whatsapp.account'):
            with self.subTest(model=name):
                self.assertTrue(is_model_blocked(name))

    def test_business_models_are_not_blocked(self):
        for name in (
                'account.move', 'calendar.event', 'crm.lead', 'ir.attachment', 'mail.message', 'mail.template',
                'payment.transaction', 'project.task', 'res.company', 'res.partner', 'res.users', 'sale.order'):
            with self.subTest(model=name):
                self.assertFalse(is_model_blocked(name))

    def test_administrator_cannot_reach_the_mail_server_password(self):
        admin = new_test_user(self.env, login='ow_ai_secret_admin', groups='base.group_system')
        with self.assertRaises(ModelAccessError):
            check_model_access(self.env(user=admin), 'fetchmail.server', 'read')


@tagged('post_install', '-at_install')
class TestEmbeddedViewModels(TransactionCase):

    def test_a_model_that_embeds_a_view_is_read_only(self):
        if 'website.controller.page' not in self.env:
            self.skipTest("website is not installed")
        env = self.env(user=self.env.ref('base.user_admin'))
        with self.assertRaises(ModelAccessError):
            check_model_access(env, 'website.controller.page', 'write')


class TestSecretFieldNames(TransactionCase):

    def _is_secret(self, name, model='mail.guest'):
        return is_secret_field(self.env[model]._fields[name])

    def test_text_field_named_after_a_secret(self):
        self.assertTrue(self._is_secret('access_token'))
        self.assertTrue(self._is_secret('totp_secret', 'res.users'))
        self.assertTrue(self._is_secret('password', 'res.users'))

    def test_ordinary_fields(self):
        self.assertFalse(self._is_secret('name'))
        self.assertFalse(self._is_secret('totp_enabled', 'res.users'))


class TestSecretFields(TransactionCase):
    """mail.guest.access_token: a readable secret on a model that is not blocked."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(cls.env, login='ow_ai_secret_admin', groups='base.group_system')
        cls.guest = cls.env['mail.guest'].create({'name': "Secret Guest", 'access_token': SECRET})
        cls.other_guest = cls.env['mail.guest'].create({'name': "Other Guest"})

    def _run(self, xmlid, args, **kwargs):
        ctx = ToolContext(env=self.env(user=self.admin), **kwargs)
        return run_tool(self.env.ref(xmlid).sudo(), args, ctx)

    def test_fixture_is_readable_for_the_user(self):
        self.assertEqual(self.guest.with_user(self.admin).access_token, SECRET)

    def test_search_leaves_the_secret_out(self):
        result = self._run('ow_ai.tool_search', {
            'model_name': 'mail.guest', 'domain': [['id', '=', self.guest.id]], 'fields': ['name', 'access_token']})
        self.assertTrue(result.success, result.response)
        self.assertIn("Secret Guest", result.response)
        self.assertNotIn(SECRET, result.response)

    def test_read_records_leaves_the_secret_out(self):
        result = self._run('ow_ai.tool_read_records', {
            'model_name': 'mail.guest', 'record_ids': [self.guest.id], 'fields': ['name', 'access_token']})
        self.assertTrue(result.success, result.response)
        self.assertNotIn(SECRET, result.response)

    def test_get_fields_does_not_offer_the_secret(self):
        result = self._run('ow_ai.tool_get_fields', {'model_name': 'mail.guest'})
        self.assertTrue(result.success, result.response)
        self.assertNotIn('access_token', result.response)

    def test_domain_cannot_probe_the_secret(self):
        for domain in (
                [['access_token', '=like', 'S3C%']],
                ['!', ['access_token', '=like', 'S3C%']],
                ['|', ['name', '=', 'x'], ['access_token', '=like', 'S3C%']],
                [['channel_ids.channel_member_ids.guest_id.access_token', '=like', 'S3C%']],
                "[('channel_ids', 'any', [('channel_member_ids.guest_id.access_token', '=like', 'S3C%')])]"):
            with self.subTest(domain=domain):
                result = self._run('ow_ai.tool_search', {'model_name': 'mail.guest', 'domain': domain})
                self.assertFalse(result.success)
                self.assertIn('access_token', result.response)

    def test_order_cannot_rank_the_secret(self):
        result = self._run('ow_ai.tool_search', {'model_name': 'mail.guest', 'order': 'access_token desc'})
        self.assertFalse(result.success)

    def test_read_group_cannot_return_the_secret(self):
        for args in (
                {'groupby': ['access_token']},
                {'groupby': ['name'], 'aggregates': ['access_token:max']},
                {'groupby': ['name'], 'having': [['access_token:max', '>', 'S3C']]}):
            with self.subTest(args=args):
                result = self._run('ow_ai.tool_read_group', {'model_name': 'mail.guest', **args})
                self.assertFalse(result.success)
                self.assertNotIn(SECRET, result.response)

    def test_update_cannot_set_a_secret(self):
        """website.google_maps_api_key style fields: writable for the user."""
        field = self.env['mail.guest']._fields['access_token']
        self.patch(field, 'readonly', False)
        result = self._run('ow_ai.tool_update_records', {
            'explanation': 'x', 'updates': [{
                'model_name': 'mail.guest', 'domain': json.dumps([['id', '=', self.guest.id]]),
                'changes': [{'field': 'access_token', 'value': 'chosen-by-the-model'}]}]},
            tool_request_confirmed=True)
        self.assertFalse(result.success)
        self.assertEqual(self.guest.access_token, SECRET)
