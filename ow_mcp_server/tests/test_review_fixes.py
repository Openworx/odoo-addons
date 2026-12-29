"""Group limits on related models, malformed params, list_models and the
number of audit rows an unauthenticated client can cause.
"""
import json
from datetime import datetime, timedelta

from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.ow_mcp_server.protocol import authfail, jsonrpc, ratelimit
from odoo.addons.ow_mcp_server.protocol import tools


def expose(env, model_name, **vals):
    Access = env['ow.mcp.model.access']
    Access.with_context(active_test=False).search(
        [('model_name', '=', model_name)]).unlink()
    return Access.create({
        'model_id': env['ir.model']._get_id(model_name),
        'allow_read': True, **vals})


@tagged('post_install', '-at_install')
class TestRelatedModelLimits(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        user = new_test_user(
            cls.env, login='mcprel', groups='base.group_user')
        cls.uenv = cls.env(user=user, su=False)
        expose(cls.env, 'res.partner')
        cls.country = expose(cls.env, 'res.country')

    PROBES = (
        [['country_id.code', '=', 'NL']],
        [['country_id', 'any', [['code', '=', 'NL']]]],
        [['country_id', 'ilike', 'Nether']],
    )

    def _assert_refused(self):
        for domain in self.PROBES:
            with self.subTest(domain=domain), self.assertRaises(AccessError):
                tools.search_count(
                    self.uenv, {'model': 'res.partner', 'domain': domain})
        with self.assertRaises(AccessError):
            tools.search_records(self.uenv, {
                'model': 'res.partner', 'order': 'country_id.code'})

    def test_open_related_model_can_be_filtered_on(self):
        for domain in self.PROBES:
            with self.subTest(domain=domain):
                tools.search_count(
                    self.uenv, {'model': 'res.partner', 'domain': domain})

    def test_required_group_of_the_related_model_applies(self):
        self.country.group_ids = self.env.ref('base.group_system')
        self._assert_refused()

    def test_related_model_without_read_permission_is_closed(self):
        self.country.allow_read = False
        self._assert_refused()

    def test_id_filter_on_the_link_itself_still_works(self):
        self.country.group_ids = self.env.ref('base.group_system')
        tools.search_count(self.uenv, {
            'model': 'res.partner',
            'domain': [['country_id', '=', self.env.ref('base.nl').id]]})


@tagged('post_install', '-at_install')
class TestListModelsHidesBlocked(TransactionCase):
    def test_blocked_model_is_not_listed(self):
        expose(self.env, 'ir.ui.view')
        expose(self.env, 'res.partner')
        names = {m['model'] for m in tools.list_models(self.env, {})['models']}
        self.assertIn('res.partner', names)
        self.assertNotIn('ir.ui.view', names)


@tagged('post_install', '-at_install')
class TestMalformedAndUnauthenticated(HttpCase):
    def setUp(self):
        super().setUp()
        ratelimit.reset()
        authfail.reset()
        self.addCleanup(authfail.reset)
        self.env['ow.mcp.config'].get_singleton().write({
            'enable_http_transport': True, 'enable_cors': False,
            'rate_limit_per_minute': 0, 'audit_log': True,
            'ip_whitelist': False, 'require_https': False,
        })
        user = new_test_user(
            self.env, login='mcpmal',
            groups='base.group_user,ow_mcp_server.group_mcp_user')
        self.key = self.env['res.users.apikeys'].with_user(user)._generate(
            'mcp', 'mal', datetime.now() + timedelta(days=1))
        self.Audit = self.env['ow.mcp.audit.log'].sudo()
        self.Audit.search([]).unlink()
        self.env.flush_all()

    def _post(self, body, key=None):
        response = self.url_open('/mcp', data=json.dumps(body), headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {key or self.key}'})
        self.env.invalidate_all()
        return response

    def test_params_or_arguments_of_the_wrong_type(self):
        for params in (
                {'name': 'search_count', 'arguments': '{"model": "res.partner"}'},
                {'name': 'search_count', 'arguments': [1]},
                'search_count', [1]):
            with self.subTest(params=params):
                self.Audit.search([]).unlink()
                self.env.flush_all()
                response = self._post({
                    'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                    'params': params})
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(body['id'], 3)
                self.assertEqual(
                    body['error']['code'], jsonrpc.INVALID_PARAMS)
                row = self.Audit.search([])
                self.assertEqual(len(row), 1)
                self.assertFalse(row.success)

    def test_missing_arguments_still_work(self):
        response = self._post({
            'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
            'params': {'name': 'get_user_context'}})
        self.assertFalse(response.json()['result']['isError'])

    def test_throttled_client_cannot_fill_the_audit_log(self):
        for _i in range(authfail.THRESHOLD + 5):
            response = self._post(
                {'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}, key='wrong')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(
            self.Audit.search_count([]), authfail.THRESHOLD + 1)
        self.assertEqual(self.Audit.search_count(
            [('error_message', '=like', 'auth throttled%')]), 1)
