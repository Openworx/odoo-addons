# -*- coding: utf-8 -*-
"""Date/time writes, images in answers and updating the only record of a model."""
from datetime import datetime

from odoo.tests import TransactionCase

from ..engine.html_output import sanitize_ai_html
from ..tools import write_common as wc
from .test_tools_write import WriteToolCase


class TestResolveDatetime(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.tz = 'Europe/Amsterdam'

    def resolve(self, value, model='mail.message', name='date'):
        return wc.resolve_date(self.env, self.env[model]._fields[name], value)

    def test_value_with_an_offset_is_converted_to_utc(self):
        expected = datetime(2026, 12, 28, 13, 0)
        for value in ('2026-12-28T14:00:00+01:00', '2026-12-28 14:00:00+01:00', '2026-12-28T13:00:00Z',
                      '2026-12-28T14:00+01:00'):
            with self.subTest(value=value):
                self.assertEqual(self.resolve(value), expected)

    def test_what_a_read_returns_can_be_written_back(self):
        from ..utils.serialize import serialize_value
        stored = datetime(2026, 7, 1, 12, 30)
        self.assertEqual(self.resolve(serialize_value(self.env, self.env['mail.message']._fields['date'], stored)), stored)

    def test_value_without_a_time_zone_is_refused_with_the_right_spelling(self):
        for value, spelling in (
                ('2026-12-28 14:00:00', '2026-12-28T14:00:00+01:00'),
                ('2026-07-01T14:00', '2026-07-01T14:00:00+02:00'),
                ('2026-07-01', '2026-07-01T00:00:00+02:00')):
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as caught:
                    self.resolve(value)
                self.assertIn(spelling, str(caught.exception))
                self.assertIn('Europe/Amsterdam', str(caught.exception))

    def test_compute_date_offers_a_value_that_can_be_written(self):
        from ..engine.tools_registry import ToolContext
        from ..tools.dates import compute_date
        ctx = ToolContext(env=self.env(user=self.env.ref('base.user_admin'), su=False))
        ctx.env.user.tz = 'Europe/Amsterdam'
        response = compute_date(ctx, 'mail.message', 'date', pin={'time': '17:00'}).response
        self.assertIn('T17:00:00+0', response['write_value'])
        self.assertEqual(str(self.resolve(response['write_value'])), response['value'])
        response = compute_date(ctx, 'mail.activity', 'date_deadline').response
        self.assertNotIn('write_value', response)

    def test_nonsense_is_refused(self):
        for value in ('tomorrow', '2026-13-45T00:00:00Z', 5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.resolve(value)

    def test_empty_value_clears_the_field(self):
        self.assertIs(self.resolve(None), False)
        self.assertIs(self.resolve(''), False)

    def test_date_field_stays_a_plain_date(self):
        self.assertEqual(str(self.resolve('2026-12-28', 'mail.activity', 'date_deadline')), '2026-12-28')


class TestImagesInAnswers(TransactionCase):
    BASE = 'https://odoo.example'

    def kept(self, src):
        return '<img' in sanitize_ai_html(f'<p>x<img src="{src}"></p>', base_url=self.BASE)

    def test_image_that_calls_another_route_is_removed(self):
        """A browser loads an image by itself, so its address must not do anything."""
        for src in (
                '/web/session/logout', '/web/become', '/web/login?redirect=/x', '/ow_ai/session/advance',
                'https://odoo.example/web/session/logout', '/web/image/../session/logout',
                '/web/image/%2e%2e/session/logout', '/web/image/%2E./session/logout', '/web/image/..\\session/logout',
                '/web/image/.\t./session/logout', '/web/imagelogout', '//evil.example/web/image/1'):
            with self.subTest(src=src):
                self.assertFalse(self.kept(src))

    def test_image_of_odoo_itself_is_kept(self):
        for src in ('/web/image/5', '/web/image?model=res.partner&amp;id=1&amp;field=avatar_128',
                    '/web/image/res.partner/1/avatar_128', '/web/content/5', 'https://odoo.example/web/image/5'):
            with self.subTest(src=src):
                self.assertTrue(self.kept(src))


class TestUpdateTheOnlyRecord(WriteToolCase):

    def setUp(self):
        super().setUp()
        self.env['res.partner.category'].search([('id', '!=', self.category.id)]).unlink()
        self.category.color = 0

    def update(self, domain, refused=False):
        self.queue_tool_calls([('update_records', {'explanation': "x", 'updates': [{
            'model_name': 'res.partner.category', 'domain': domain,
            'changes': [{'field': 'color', 'value': 5}]}]}, 'call_1')])
        if refused:
            self.queue_text('Noted.')
        self.say(self.channel, 'Update it', self.user)

    def test_domain_that_names_the_record_is_accepted(self):
        for domain in ([['id', '=', self.category.id]], [['id', 'in', [self.category.id]], ['name', '!=', False]]):
            with self.subTest(domain=domain):
                self.update(domain)
                self.assertEqual(self.session.loop_state, 'waiting_confirmation')

    def test_domain_that_names_no_record_is_still_refused(self):
        for domain in ([['name', '!=', False]], [['id', '>=', 1]], [['id', 'not in', [0]]],
                       ['|', ['id', '=', self.category.id], ['name', '!=', False]]):
            with self.subTest(domain=domain):
                self.update(domain, refused=True)
                self.assertEqual(self.session.loop_state, 'ready')
