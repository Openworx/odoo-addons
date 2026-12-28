# Part of ow_mail.
"""Remote content must be recognised however it is spelled, and a Content-ID
must not be able to put markup back into sanitized HTML."""
from odoo.tests import TransactionCase, tagged

from ..controllers.main import _rewrite_inline
from ..models.ow_mail_imap import sanitize_and_detect

REMOTE = [
    '<img src="https://t.example/p.gif">',
    '<img src="//t.example/p.gif">',
    r'<img src="http:\\t.example/p.gif">',
    r'<img src="/\t.example/p.gif">',
    '<img src="ht\ntps://t.example/p.gif">',
    '<img src="https:t.example/p.gif">',
    '<img srcset="https://t.example/p.gif 1x">',
    '<img srcset="cid:a 1x, https://t.example/p.gif 2x">',
    '<picture><source srcset="//t.example/p.gif"><img></picture>',
    '<svg><image xlink:href="https://t.example/p.gif"/></svg>',
    '<svg><image><set attributeName="href" to="https://t.example/p"/></image></svg>',
    '<svg><rect fill="url(https://t.example/p.svg#a)"/></svg>',
    '<p style="background:url(https://t.example/p.gif)">x</p>',
    r'<p style="background:u\72l(https://t.example/p.gif)">x</p>',
    """<p style="background:image-set('https://t.example/p.gif' 1x)">x</p>""",
    '<style>@import "https://t.example/a.css";</style>',
    r'<style>@im\port "https://t.example/a.css";</style>',
    r'<style>@import "http:\\t.example/a.css";</style>',
    r'<style>@import "\68ttps://t.example/a.css";</style>',
]
LOCAL = [
    '<p style="color:red;margin:0">x</p>',
    '<img src="cid:logo@x">',
    '<img src="data:image/png;base64,//8AAA==">',
    '<p style="background:url(cid:bg@x)">x</p>',
    '<style>/* see https://example.com */ p { color: red }</style>',
    '<a href="https://example.com/a;b">x</a>',
    '<svg><a xlink:href="https://example.com"><text>x</text></a></svg>',
]


@tagged("post_install", "-at_install", "ow_mail")
class TestSafeMode(TransactionCase):

    def test_remote_content_is_detected(self):
        for html in REMOTE:
            with self.subTest(html=html):
                self.assertTrue(sanitize_and_detect(html)[1])

    def test_local_content_is_not_flagged(self):
        for html in LOCAL:
            with self.subTest(html=html):
                self.assertFalse(sanitize_and_detect(html)[1])

    def test_dangerous_scheme_in_disguise(self):
        for html in (
            '<a href="java&#9;script:alert(1)">x</a>',
            '<a href="&#1;javascript:alert(1)">x</a>',
            '<svg><a xlink:href="javascript:alert(1)"><text>x</text></a></svg>',
            '<svg><a><animate attributeName="href" values="#;javascript:alert(1)"/></a></svg>',
        ):
            with self.subTest(html=html):
                self.assertNotIn("alert", sanitize_and_detect(html)[0])


@tagged("post_install", "-at_install", "ow_mail")
class TestRewriteInline(TransactionCase):

    def _rewrite(self, html, *cids):
        return _rewrite_inline(html, 1, 2, [{"cid": c} for c in cids])

    def test_content_id_cannot_restore_markup(self):
        for cid in (r"\074script\076alert(1)\074/script\076",
                    r"x\042onerror=\042alert(1)"):
            with self.subTest(cid=cid):
                source, _remote = sanitize_and_detect(
                    f'<img src="cid:{cid}"><p>cid:{cid}</p>')
                html = self._rewrite(source, cid)
                self.assertNotIn("<script", html)
                self.assertNotIn('"onerror', html)
                self.assertIn("%5C042alert" if "042" in cid else "%5C074", html)

    def test_content_id_with_group_reference(self):
        """Used to raise "invalid group reference", so the mail did not open."""
        self.assertEqual(self._rewrite(r'<img src="cid:a\1">', r"a\1"),
                         '<img src="/ow_mail/inline/1/2/a%5C1">')

    def test_content_id_cannot_add_attributes(self):
        html = self._rewrite('<img src="cid:a&quot; onerror=x">', 'a" onerror=x')
        self.assertEqual(html, '<img src="/ow_mail/inline/1/2/a%22%20onerror%3Dx">')

    def test_usual_references(self):
        source, _remote = sanitize_and_detect(
            '<img src="cid:img1"><img src="CID:img10"><img src="cid:my logo@x">'
            '<p style="background:url(cid:Bg@x)">x</p>')
        html = self._rewrite(source, "img1", "img10", "my logo@x", "bg@x")
        for url in ('"/ow_mail/inline/1/2/img1"', '"/ow_mail/inline/1/2/img10"',
                    '"/ow_mail/inline/1/2/my%20logo@x"',
                    "(/ow_mail/inline/1/2/bg@x)"):
            self.assertIn(url, html)

    def test_no_inline_parts(self):
        self.assertEqual(self._rewrite("<p>cid:x</p>"), "<p>cid:x</p>")
