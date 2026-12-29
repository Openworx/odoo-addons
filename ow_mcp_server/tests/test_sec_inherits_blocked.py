"""Fields of a blocked model must stay unreachable through a model that is
allowed. `website.page` delegates to `ir.ui.view` (`_inherits`), so it used to
hand out `arch`: one create_record published a QWeb page of the client's
choice, which can print any system parameter.
"""
import json

from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.ow_mcp_server.protocol import tools

ARCH = '<t t-name="website.mcp_probe"><p>mcp probe</p></t>'


@tagged('post_install', '-at_install')
class TestInheritsBlockedModel(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'website.page' not in cls.env:
            cls.skipTest(cls, 'website is not installed')
        view = cls.env['ir.ui.view'].create({
            'name': 'MCP probe', 'type': 'qweb', 'key': 'website.mcp_probe',
            'arch': ARCH,
        })
        cls.page = cls.env['website.page'].create({
            'view_id': view.id, 'url': '/mcp-probe'})
        cls.other_view = view.copy({'key': 'website.mcp_probe_other'})
        cls.access = cls._expose('website.page')

    @classmethod
    def _expose(cls, model_name):
        Access = cls.env['ow.mcp.model.access']
        Access.with_context(active_test=False).search(
            [('model_name', '=', model_name)]).unlink()
        return Access.create({
            'model_id': cls.env['ir.model']._get_id(model_name),
            'allow_read': True, 'allow_write': True,
            'allow_create': True, 'allow_delete': True,
        })

    # -- writing ---------------------------------------------------------

    def test_create_cannot_set_view_content(self):
        with self.assertRaises(AccessError):
            tools.create_record(self.env, {
                'model': 'website.page',
                'values': {'name': 'x', 'type': 'qweb', 'url': '/mcp-x',
                           'arch': ARCH}})

    def test_update_cannot_change_view_content(self):
        for fname, value in (('arch', ARCH), ('arch_db', ARCH),
                             ('arch_base', ARCH), ('visibility', 'connected')):
            with self.subTest(field=fname), self.assertRaises(AccessError):
                tools.update_record(self.env, {
                    'model': 'website.page', 'id': self.page.id,
                    'values': {fname: value}})

    def test_field_list_cannot_open_a_blocked_field(self):
        self.access.allowed_fields_json = json.dumps(['url', 'arch'])
        with self.assertRaises(AccessError):
            tools.update_record(self.env, {
                'model': 'website.page', 'id': self.page.id,
                'values': {'arch': ARCH}})

    def test_page_cannot_be_pointed_at_another_view(self):
        with self.assertRaises(AccessError):
            tools.update_record(self.env, {
                'model': 'website.page', 'id': self.page.id,
                'values': {'view_id': self.other_view.id}})

    def test_related_field_cannot_write_to_a_blocked_model(self):
        """website.page.properties.visibility is a plain writable related
        field that ends on ir.ui.view."""
        self._expose('website.page.properties')
        props = self.env['website.page.properties'].create({
            'target_model_id': self.page.id,
            'website_id': self.env['website'].search([], limit=1).id})
        with self.assertRaises(AccessError):
            tools.update_record(self.env, {
                'model': 'website.page.properties', 'id': props.id,
                'values': {'visibility': 'connected'}})

    def test_own_fields_stay_writable(self):
        tools.update_record(self.env, {
            'model': 'website.page', 'id': self.page.id,
            'values': {'url': '/mcp-probe-moved'}})
        self.assertEqual(self.page.url, '/mcp-probe-moved')

    # -- reading ---------------------------------------------------------

    def test_read_does_not_return_view_content(self):
        out = tools.get_record(self.env, {
            'model': 'website.page', 'id': self.page.id,
            'fields': ['url', 'arch', 'arch_db']})
        self.assertEqual(out['records'], [
            {'id': self.page.id, 'url': '/mcp-probe'}])

    def test_default_read_with_a_field_list_skips_blocked_fields(self):
        self.access.allowed_fields_json = json.dumps(['url', 'arch'])
        out = tools.get_record(self.env, {
            'model': 'website.page', 'id': self.page.id})
        self.assertEqual(out['records'], [
            {'id': self.page.id, 'url': '/mcp-probe'}])

    def test_asking_only_for_a_blocked_field_is_refused(self):
        self.access.allowed_fields_json = json.dumps(['url', 'arch'])
        with self.assertRaises(AccessError):
            tools.get_record(self.env, {
                'model': 'website.page', 'id': self.page.id,
                'fields': ['arch']})

    def test_search_cannot_filter_on_view_content(self):
        with self.assertRaises(AccessError):
            tools.search_count(self.env, {
                'model': 'website.page',
                'domain': [['arch_db', 'ilike', 'mcp probe']]})

    def test_schema_leaves_blocked_fields_out(self):
        out = tools.get_model_schema(self.env, {'model': 'website.page'})
        names = {f['name'] for f in out['fields']}
        self.assertIn('url', names)
        self.assertFalse(names & {'arch', 'arch_db', 'arch_base', 'key'})

    # -- models that inherit from a model that is not blocked ------------

    def test_inherits_from_an_allowed_model_still_works(self):
        if 'product.product' not in self.env:
            self.skipTest('product is not installed')
        self._expose('product.product')
        out = tools.create_record(self.env, {
            'model': 'product.product',
            'values': {'name': 'MCP product', 'list_price': 5}})
        self.assertEqual(out['record']['name'], 'MCP product')
