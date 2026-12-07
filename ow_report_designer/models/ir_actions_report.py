import json

from odoo import api, fields, models

from .report_designer_report import compute_band_margins

# Injected into the repeated header/footer documents of designer reports: their
# content is positioned in millimetres from the paper corner, so Bootstrap's
# ``.container`` padding and max-width centring must not apply there. (The body
# document carries the same override, see report_dynamic_document.)
_BAND_CSS = (
    "<style>body.o_body_pdf{padding:0 !important;margin:0 !important;"
    "max-width:none !important;width:auto !important;}</style>"
)


class IrActionsReport(models.Model):
    _inherit = "ir.actions.report"

    report_designer_report_id = fields.Many2one(
        "report.designer.report",
        string="Report Designer Report",
        index=True,
        copy=False,
        ondelete="cascade",
    )

    @api.model
    def _designer_replacement(self, report_ref, res_ids=None):
        """The report_ref of the design printed instead of the standard report
        ``report_ref`` for the company of the printed records (records without
        a company: the current one), or None. A batch whose companies would get
        different designs (or none) prints the standard report."""
        if not report_ref or self.env.context.get("rp_no_replace"):
            return None
        try:
            report = self._get_report(report_ref)
        except Exception:  # noqa: BLE001 - unknown refs: let the standard code raise
            return None
        if len(report) != 1 or report.report_designer_report_id:
            return None
        designs = (
            self.env["report.designer.report"]
            .sudo()
            .search([("replaces_report_id", "=", report.id), ("report_action_id", "!=", False)])
        )
        if not designs:
            return None
        company_ids = {self.env.company.id}
        if res_ids and report.model in self.env and "company_id" in self.env[report.model]._fields:
            if isinstance(res_ids, int):
                res_ids = [res_ids]
            records = self.env[report.model].sudo().browse(res_ids).exists()
            if records:
                company_ids = {rec.company_id.id or self.env.company.id for rec in records}
        by_company = {design.company_id.id: design for design in designs}
        chosen = {by_company.get(company_id) for company_id in company_ids}
        if len(chosen) != 1 or None in chosen:
            return None
        design = chosen.pop()
        if design.report_action_id.model != report.model:
            return None
        return design.report_action_id.id

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        # every way Odoo prints a report (Print menu, Send by email, portal,
        # invoice attachments) ends up here or in _render_qweb_html
        replacement = self._designer_replacement(report_ref, res_ids)
        if replacement:
            report_ref = replacement
        return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)

    def _pre_render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        # account's Send & Print renders invoice PDFs through this method
        # directly (not through _render_qweb_pdf)
        replacement = self._designer_replacement(report_ref, res_ids)
        if replacement:
            report_ref = replacement
        return super()._pre_render_qweb_pdf(report_ref, res_ids=res_ids, data=data)

    def _render_qweb_html(self, report_ref, docids, data=None):
        replacement = self._designer_replacement(report_ref, docids)
        if replacement:
            report_ref = replacement
        return super()._render_qweb_html(report_ref, docids, data=data)

    @api.model
    def _designer_design(self, report_ref=False):
        """The design dict of the designer report being rendered, or False.

        ``report_ref`` must win over ``self``: the standard print routes call
        ``_render_qweb_pdf`` / ``_run_wkhtmltopdf`` on an *empty*
        ``ir.actions.report`` and identify the report through ``report_ref``
        only (``self`` is the action itself just for direct calls).
        """
        report = self._get_report(report_ref) if report_ref else self
        designer_report = report.report_designer_report_id
        if len(designer_report) != 1:
            return False
        # _get_report() returns a sudo record; _get_design_raw() checks the
        # unsaved-design override against the caller's own rights (sudo(False))
        try:
            design = json.loads(designer_report._get_design_raw() or "{}")
        except (TypeError, ValueError):
            return False
        if not isinstance(design, dict) or not design:
            return False
        return design, designer_report.paper_format

    def _run_wkhtmltopdf(
        self,
        bodies,
        report_ref=False,
        header=None,
        footer=None,
        landscape=None,
        specific_paperformat_args=None,
        set_viewport_size=False,
    ):
        """Tune wkhtmltopdf for designer reports:

        * top/bottom margins follow the header & footer band heights of the
          design (passed as ``data-report-margin-*``, which the standard
          ``_build_wkhtmltopdf_args`` gives priority over the paperformat);
        * ``--header-spacing`` equal to the top margin: without it wkhtmltopdf
          anchors the repeated ``--header-html`` frame at the *content* edge
          (right where the body starts) instead of at the top of the page, so
          the header band would overlap the body;
        * zero left/right margins come from the report's own paperformat;
        * no ``--viewport-size``: 1 mm = 1 mm is already guaranteed by DPI 96 +
          ``--disable-smart-shrinking`` (our paperformat); an explicit viewport
          also resizes the header frame and crashes wkhtmltopdf combined with
          ``--header-spacing``.
        """
        found = self._designer_design(report_ref)
        if found:
            design, paper_key = found
            mt, mb = compute_band_margins(design, paper_key)
            specific_paperformat_args = dict(specific_paperformat_args or {})
            specific_paperformat_args["data-report-margin-top"] = mt
            specific_paperformat_args["data-report-margin-bottom"] = mb
            specific_paperformat_args["data-report-header-spacing"] = mt
            set_viewport_size = False
            header = self._designer_band_html(header)
            footer = self._designer_band_html(footer)
        return super()._run_wkhtmltopdf(
            bodies,
            report_ref=report_ref,
            header=header,
            footer=footer,
            landscape=landscape,
            specific_paperformat_args=specific_paperformat_args,
            set_viewport_size=set_viewport_size,
        )

    @api.model
    def _designer_band_html(self, html):
        if not html:
            return html
        # qweb hands us Markup objects whose replace() escapes its arguments:
        # work on str.
        html = str(html)
        if "</head>" in html:
            return html.replace("</head>", _BAND_CSS + "</head>", 1)
        return _BAND_CSS + html
