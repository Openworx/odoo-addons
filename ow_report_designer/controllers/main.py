import base64

from odoo import http
from odoo.http import request

from ..models.designer_renderer import barcode_png

# 1x1 transparent PNG
_PLACEHOLDER_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwACh"
    "wGA6FEOowAAAABJRU5ErkJggg=="
)


class ReportDesignerController(http.Controller):

    @http.route("/ow_report_designer/barcode", type="http", auth="user", methods=["GET"])
    def barcode(self, kind="barcode", symbology="code128", data="1234567", **kwargs):
        """PNG barcode / QR preview for the designer canvas."""
        png = barcode_png(request.env, kind, symbology, data) or _PLACEHOLDER_PNG
        return request.make_response(
            png,
            headers=[
                ("Content-Type", "image/png"),
                ("Content-Length", len(png)),
                ("Cache-Control", "no-cache"),
            ],
        )

    @http.route("/ow_report_designer/builtin_templates", type="jsonrpc", auth="user")
    def builtin_templates(self):
        return request.env["report.designer.report"].get_builtin_templates()

