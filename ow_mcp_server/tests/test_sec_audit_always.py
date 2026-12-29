"""A write must never be committed without its audit row.

An unpaired surrogate in an ignored extra argument made the INSERT of the
audit row fail. The error was only logged, so the write itself stayed.
"""
import json
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from odoo.addons.ow_mcp_server.controllers.mcp_controller import MCPController
from odoo.addons.ow_mcp_server.protocol import authfail, ratelimit

CONTROLLER = 'odoo.addons.ow_mcp_server.controllers.mcp_controller'


@tagged('post_install', '-at_install')
class TestAuditAlways(HttpCase):
    def setUp(self):
        super().setUp()
        ratelimit.reset()
        authfail.reset()
        self.env['ow.mcp.config'].get_singleton().write({
            'enable_http_transport': True, 'enable_cors': False,
            'rate_limit_per_minute': 0, 'audit_log': True,
            'ip_whitelist': False, 'require_https': False,
        })
        user = self.env['res.users'].create({
            'login': 'mcpalways', 'name': 'MCP Always',
            'group_ids': [
                (4, self.env.ref('ow_mcp_server.group_mcp_user').id),
                (4, self.env.ref('base.group_user').id),
                (4, self.env.ref('base.group_partner_manager').id)],
        })
        self.key = self.env['res.users.apikeys'].with_user(user)._generate(
            'mcp', 'always', datetime.now() + timedelta(days=1))
        Access = self.env['ow.mcp.model.access']
        Access.with_context(active_test=False).search(
            [('model_name', '=', 'res.partner')]).unlink()
        Access.create({
            'model_id': self.env.ref('base.model_res_partner').id,
            'allow_read': True, 'allow_write': True})
        self.partner = self.env['res.partner'].create({'name': 'Before'})
        self.Audit = self.env['ow.mcp.audit.log'].sudo()
        self.Audit.search([]).unlink()
        self.env.flush_all()

    def _call(self, tool, **arguments):
        # json.dumps escapes "\ud800" to ASCII, as any client could send it.
        response = self.url_open('/mcp', data=json.dumps({
            'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call',
            'params': {'name': tool, 'arguments': arguments}}),
            headers={'Content-Type': 'application/json',
                     'Authorization': f'Bearer {self.key}'})
        self.env.invalidate_all()
        return response

    def _rename(self, **extra):
        return self._call('update_record', model='res.partner',
                          id=self.partner.id, values={'name': 'After'}, **extra)

    def test_unencodable_argument_is_still_audited(self):
        response = self._rename(note='x\ud800y')
        self.assertFalse(response.json()['result']['isError'])
        self.assertEqual(self.partner.name, 'After')
        row = self.Audit.search([])
        self.assertEqual(len(row), 1)
        self.assertTrue(row.success)
        self.assertEqual(row.tool_name, 'update_record')
        self.assertIn('After', row.request_payload)

    def test_refused_call_with_odd_model_name_is_audited(self):
        for name in ('res.\ud800partner', 'res.\x00partner'):
            with self.subTest(model=ascii(name)):
                self.Audit.search([]).unlink()
                self._call('search_count', model=name)
                self.assertEqual(len(self.Audit.search([])), 1)

    def test_write_is_undone_when_the_audit_row_cannot_be_written(self):
        def broken(*args, **kwargs):
            raise ValueError('disk full')
        with patch.object(MCPController, '_record_audit', broken), \
                mute_logger(CONTROLLER):
            response = self._rename()
        self.assertEqual(self.partner.name, 'Before')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()['id'], 7)
        self.assertIn('not saved', response.json()['error']['message'])
        self.assertNotIn('disk full', response.text)

    def test_write_is_undone_when_the_database_refuses_the_audit_row(self):
        def broken(controller, *args, **kwargs):
            from odoo.http import request
            request.env.cr.execute('SELECT 1/0')
        with patch.object(MCPController, '_record_audit', broken), \
                mute_logger(CONTROLLER, 'odoo.sql_db'):
            response = self._rename()
        self.assertEqual(self.partner.name, 'Before')
        self.assertEqual(response.status_code, 500)

    def test_read_is_still_answered_when_the_audit_row_cannot_be_written(self):
        def broken(*args, **kwargs):
            raise ValueError('disk full')
        with patch.object(MCPController, '_record_audit', broken), \
                mute_logger(CONTROLLER):
            response = self._call('search_count', model='res.partner')
        self.assertEqual(response.status_code, 200)

    def test_write_without_audit_log_still_works(self):
        self.env['ow.mcp.config'].get_singleton().audit_log = False
        self.env.flush_all()
        self._rename()
        self.assertEqual(self.partner.name, 'After')
        self.assertFalse(self.Audit.search([]))
