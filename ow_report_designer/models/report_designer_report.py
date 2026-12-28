import base64
import json
import logging
import math
import re

from lxml import etree
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.misc import file_open

from . import builtin_templates, demo_designs

_logger = logging.getLogger(__name__)

# field name -> form section label, per model (cosmetic, process-lifetime cache)
_FORM_SECTIONS_CACHE = {}


def _mm(value, default):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def design_paper_key(design, default="a4"):
    """The PAPER_FORMATS key of ``design``, falling back to ``default`` (the
    report record's paper format). Shared by the renderer and the margin
    computation so both always use the same page height."""
    settings = design.get("settings") if isinstance(design.get("settings"), dict) else {}
    key = settings.get("paper_format")
    if key in PAPER_FORMATS:
        return key
    return default if default in PAPER_FORMATS else "a4"


def compute_band_margins(design, default_paper="a4"):
    """Return the (top, bottom) margins in mm actually required on the page by
    the header/footer bands of the design. Shared by the renderer (element
    coordinates) and the wkhtmltopdf argument override so both always agree."""
    settings = design.get("settings") if isinstance(design.get("settings"), dict) else {}
    _label, _page_w, page_h, _landscape = PAPER_FORMATS[design_paper_key(design, default_paper)]
    elements = [e for e in (design.get("elements") or []) if isinstance(e, dict) and e.get("type")]
    mt = _mm(settings.get("margin_top"), 15.0)
    header_els = [e for e in elements if e["type"] == "header"]
    if header_els:
        mt = max(_mm(e.get("y"), 0.0) + _mm(e.get("h"), 0.0) for e in header_els)
    mt = min(max(mt, 1.0), page_h / 2)
    mb = _mm(settings.get("margin_bottom"), 12.0)
    footer_els = [e for e in elements if e["type"] in ("footer", "page_number")]
    if footer_els:
        mb = max(page_h - _mm(e.get("y"), 0.0) for e in footer_els)
    mb = min(max(mb, 1.0), page_h / 2)
    return mt, mb

DEFAULT_DESIGN = {
    "version": 1,
    "settings": {
        "paper_format": "a4",
        "report_type": "pdf",
        "margin_left": 10.0,
        "margin_right": 10.0,
        "margin_top": 15.0,
        "margin_bottom": 12.0,
    },
    "elements": [],
}

PAPER_FORMATS = {
    # label, width mm, height mm, landscape
    "a4": ("Dynamic Report A4", 210.0, 297.0, False),
    "a4_landscape": ("Dynamic Report A4 Landscape", 297.0, 210.0, True),
    "letter": ("Dynamic Report US Letter", 215.9, 279.4, False),
    "letter_landscape": ("Dynamic Report US Letter Landscape", 279.4, 215.9, True),
    "a5": ("Dynamic Report A5", 148.0, 210.0, False),
    "a5_landscape": ("Dynamic Report A5 Landscape", 210.0, 148.0, True),
}

# {field.path} placeholders of the file name pattern (no leading underscore:
# never private attributes)
_PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*)\}")


def filename_expression(pattern, default):
    """Turn a file name pattern like ``Invoice {name}`` into the python
    expression Odoo evaluates (safe_eval) for ``print_report_name`` /
    ``attachment``. Only literal text and field placeholders: users never
    write code."""
    pattern = (pattern or "").strip()
    if not pattern:
        return repr(str(default or "Report"))
    parts, pos = [], 0
    for match in _PLACEHOLDER_RE.finditer(pattern):
        if match.start() > pos:
            parts.append(repr(pattern[pos : match.start()]))
        parts.append("str(object.%s or '')" % match.group(1))
        pos = match.end()
    if pos < len(pattern):
        parts.append(repr(pattern[pos:]))
    return " + ".join(parts)


# display_type of order / invoice lines printed as one full-width text row
SECTION_LINE_TYPES = ("line_section", "line_subsection", "line_note")

# templates in static/templates/ (the others are built in builtin_templates.py)
BUILTIN_JSON_TEMPLATES = [
    "builtin_partner",
    "builtin_product",
]


class ReportDesignerReport(models.Model):
    _name = "report.designer.report"
    _description = "Report Designer Report"
    _order = "name asc, id desc"

    name = fields.Char(required=True, default=lambda self: _("New Report"))
    model_id = fields.Many2one(
        "ir.model",
        string="Model",
        required=True,
        ondelete="cascade",
        index=True,
        default=lambda self: self._default_model_id(),
        domain=[
            ("transient", "=", False),
            ("abstract", "=", False),
            # v19: `like` auto-wraps wildcards (contains); `=like` is raw SQL LIKE
            ("model", "not =like", "ir.%"),
            ("model", "not =like", ".%"),
        ],
    )
    report_type = fields.Selection(
        [("pdf", "PDF"), ("html", "HTML")], required=True, default="pdf", string="Report Type"
    )
    paper_format = fields.Selection(
        lambda self: [(k, v[0]) for k, v in PAPER_FORMATS.items()],
        required=True,
        default="a4",
        string="Paper Format",
    )
    design = fields.Text(required=True, default=lambda self: json.dumps(DEFAULT_DESIGN))
    active = fields.Boolean(default=True)
    is_template = fields.Boolean(
        copy=False,
        help="Templates can be reused to start new reports and are added to "
        "the Print menu of the model so that any user can print them.",
    )
    description = fields.Text()
    report_action_id = fields.Many2one(
        "ir.actions.report", string="Print Menu Action", ondelete="set null", copy=False, index=True
    )
    user_id = fields.Many2one("res.users", string="Designer", default=lambda self: self.env.user)
    company_id = fields.Many2one(
        "res.company", string="Company", default=lambda self: self.env.company, required=True
    )
    model_name = fields.Char(related="model_id.model", string="Model Name")
    replaces_report_id = fields.Many2one(
        "ir.actions.report",
        string="Replaces Standard Report",
        ondelete="set null",
        copy=False,
        index=True,
        domain="[('model', '=', model_name), ('report_designer_report_id', '=', False), "
        "('report_type', 'in', ('qweb-pdf', 'qweb-html'))]",
        help="Print this design instead of the standard report, everywhere Odoo prints it: "
        "the Print menu, sending by email and the customer portal (for this company).",
    )
    version_ids = fields.One2many("report.designer.version", "report_id", string="Versions")

    @api.constrains("replaces_report_id", "model_id", "company_id", "active")
    def _check_replaces_report(self):
        for rec in self.filtered("replaces_report_id"):
            standard = rec.replaces_report_id.sudo()
            if standard.model != rec.model_id.sudo().model:
                raise ValidationError(_("A design can only replace a report of its own model."))
            if standard.report_designer_report_id:
                raise ValidationError(_("A design cannot replace another design."))
            if rec.active and self.sudo().search_count(
                [
                    ("id", "!=", rec.id),
                    ("replaces_report_id", "=", standard.id),
                    ("company_id", "=", rec.company_id.id),
                ]
            ):
                raise ValidationError(
                    _("Another design already replaces the report '%s' in this company.", standard.name)
                )

    def _check_replace_rights(self, values=None):
        """A design printed instead of a standard report is what every user (and
        customer) gets: setting that up, and changing or deleting such a design,
        is for Report Designer managers only."""
        if self.env.su or self.env.user.has_group("ow_report_designer.group_report_designer_manager"):
            return
        if values and "replaces_report_id" in values:
            new = values.get("replaces_report_id") or False
            if not (self and all(rec.replaces_report_id.id == new for rec in self)) and (new or self):
                raise AccessError(_("Only Report Designer managers can replace standard reports."))
        if self.filtered("replaces_report_id"):
            raise AccessError(
                _("This design is printed instead of a standard report: only Report Designer managers can change it.")
            )

    def _check_print_action_rights(self, values):
        """``report_action_id`` is maintained by _sync_bound_actions(), which
        writes and deletes that action with sudo: never let a user choose it."""
        if "report_action_id" in values and not self.env.su:
            raise AccessError(_("The print action of a design is managed by the Report Designer."))

    def _own_print_action(self):
        """The print actions (sudo) that really belong to these designs. An
        action of anything else, e.g. a standard report, must never be written
        or deleted on behalf of a design."""
        return self.sudo().report_action_id.filtered(lambda action: action.report_designer_report_id in self.sudo())

    @api.model
    def _default_model_id(self):
        return self.env["ir.model"].sudo().search([("model", "=", "res.partner")], limit=1)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self.browse()._check_replace_rights(vals)
            self._check_print_action_rights(vals)
        records = super().create(vals_list)
        # the values can also come from default_* context keys
        records._check_replace_rights()
        records._sync_bound_actions()
        return records

    def write(self, values):
        self._check_replace_rights(values)
        self._check_print_action_rights(values)
        res = super().write(values)
        if values.keys() & {
            "name", "model_id", "report_type", "paper_format", "design", "active", "is_template",
            "replaces_report_id",
        }:
            self._sync_bound_actions()
        return res

    def unlink(self):
        self._check_replace_rights()
        actions = self._own_print_action()
        papers = actions.mapped("paperformat_id")
        keys = ["ow_report_designer.dynamic_%s" % rid for rid in self.ids]
        xmlnames = ["action_dynamic_%s" % rid for rid in self.ids]
        res = super().unlink()
        actions.exists().unlink()
        self.env["ir.ui.view"].sudo().search(
            [("key", "in", keys), ("type", "=", "qweb")]
        ).exists().unlink()
        self.env["ir.model.data"].sudo().search(
            [("module", "=", "ow_report_designer"), ("name", "in", xmlnames)]
        ).exists().unlink()
        self._unlink_unused_paperformats(papers)
        return res

    @api.model
    def _unlink_unused_paperformats(self, papers):
        """Delete our own (``Dynamic Report ...``) paperformats no action uses."""
        for paper in papers.sudo().exists():
            if not (paper.name or "").startswith("Dynamic Report "):
                continue
            if not self.env["ir.actions.report"].sudo().search_count([("paperformat_id", "=", paper.id)]):
                paper.unlink()

    @api.model
    def _changed_vals(self, record, vals):
        """The subset of ``vals`` that would actually change ``record``."""
        changed = {}
        for key, value in vals.items():
            field = record._fields[key]
            current = record[key]
            if field.type == "many2one":
                current = current.id
            elif field.type in ("many2many", "one2many"):
                # only the (6, 0, ids) command is used here
                if value and value[0][0] == 6 and set(value[0][2]) == set(current.ids):
                    continue
                changed[key] = value
                continue
            if current != value:
                changed[key] = value
        return changed

    def _check_designer_access(self, operation="read"):
        """RPC entry points of the designer: Report Designer users only, and
        ``operation`` access on the report itself."""
        if not self.env.user.has_group("ow_report_designer.group_report_designer_user"):
            raise AccessError(_("Only Report Designer users can use the report designer."))
        self.check_access(operation)

    def _get_design_raw(self):
        """The design JSON to render: the stored one, or the unsaved design the
        designer previews. The override travels in the context, which HTTP
        clients control (``/report/...?context=``), so it is honoured only for
        this very report and only for users allowed to edit it."""
        self.ensure_one()
        ctx = self.env.context
        override = ctx.get("rp_design")
        if (
            override
            and ctx.get("rp_design_report_id") == self.id
            and self.sudo(False).has_access("write")
            and self.env.user.has_group("ow_report_designer.group_report_designer_user")
        ):
            return override
        return self.design

    def _target_model(self, model_name=None):
        """The (validated) model the designer works on: ``model_name`` when the
        designer switched model without saving yet, else the stored one."""
        self.ensure_one()
        if model_name and model_name != self.model_id.sudo().model:
            ir_model = self.env["ir.model"].sudo().search(
                [("model", "=", model_name), ("transient", "=", False), ("abstract", "=", False)], limit=1
            )
            if not ir_model or model_name.startswith("ir.") or model_name not in self.env:
                raise UserError(_("Unknown model: %s", model_name))
            return model_name
        return self.model_id.sudo().model

    def _get_visible_group_ids(self):
        """Non-template reports are only printable by Report Designer users."""
        self.ensure_one()
        if self.is_template or self.replaces_report_id:
            return [(6, 0, [])]
        group = self.env.ref("ow_report_designer.group_report_designer_user", raise_if_not_found=False)
        return [(6, 0, group.ids)] if group else [(6, 0, [])]

    def _sync_bound_actions(self):
        for rec in self:
            if not rec.model_id or not rec.design:
                continue
            if not rec.active:
                # v19 report actions have no "active" field: drop the binding
                # (and its now unused paperformat).
                stale = rec._own_print_action()
                paper = stale.paperformat_id
                stale.unlink()
                if rec.report_action_id:
                    super(ReportDesignerReport, rec).write({"report_action_id": False})
                rec._unlink_unused_paperformats(paper)
                continue
            try:
                design = json.loads(rec.design)
            except (TypeError, ValueError):
                design = {}
            if not isinstance(design, dict):
                design = {}
            paper = rec._get_or_create_paperformat(design)
            settings = design.get("settings") if isinstance(design.get("settings"), dict) else {}
            filename = filename_expression(settings.get("filename"), rec.name)
            qweb_key = "ow_report_designer.dynamic_%s" % rec.id
            rec._create_or_update_dynamic_template(qweb_key)
            vals = {
                "name": rec.name,
                "model": rec.model_id.sudo().model,
                "report_name": qweb_key,
                "report_type": "qweb-html" if rec.report_type == "html" else "qweb-pdf",
                "paperformat_id": paper.id,
                "print_report_name": filename,
                # PDF kept as attachment of the record (reprints return it)
                "attachment": "(%s) + '.pdf'" % filename if settings.get("attachment") else False,
                "attachment_use": bool(settings.get("attachment")),
                # a design replacing a standard report prints through that
                # report's own Print entry: no second entry in the menu
                "binding_model_id": False if rec.replaces_report_id else rec.model_id.id,
                "binding_type": "report",
                "binding_view_types": "form,list",
                "report_designer_report_id": rec.id,
                "group_ids": rec._get_visible_group_ids(),
            }
            if "is_invoice_report" in self.env["ir.actions.report"]._fields:
                # account refuses to print journal entries with an invoice report:
                # only a design replacing one becomes one
                vals["is_invoice_report"] = bool(rec.replaces_report_id.sudo().is_invoice_report)
            action = rec._own_print_action()
            try:
                if action:
                    # writing ir.actions.* clears the registry caches: only on change
                    changed = rec._changed_vals(action, vals)
                    if changed:
                        action.write(changed)
                else:
                    action = self.env["ir.actions.report"].sudo().create(dict(vals, report_file=None))
                    action.report_designer_report_id = rec.id
            except Exception as e:  # noqa: BLE001 - never block design saving because of binding issues
                _logger.exception("Report Designer: could not sync print-menu action for %s", rec.display_name)
                if self.env.context.get("raise_on_bind_error"):
                    raise UserError(_("Could not create the print menu action: %s", e)) from e
            if rec.report_action_id != action:
                super(ReportDesignerReport, rec).write({"report_action_id": action.id})
            rec._ensure_action_xmlid(action)
        return True

    def _ensure_action_xmlid(self, action):
        """Actions created programmatically have no xml_id; minimal_layout then
        resolves the *default* paperformat (css_margins) and breaks margins.
        Give every bound action a stable xml id to avoid that."""
        self.ensure_one()
        name = "action_dynamic_%s" % self.id
        ImD = self.env["ir.model.data"].sudo()
        imd = ImD.search([("module", "=", "ow_report_designer"), ("name", "=", name)], limit=1)
        if imd:
            if imd.res_id != action.id:
                imd.res_id = action.id
        else:
            ImD.create(
                {
                    "module": "ow_report_designer",
                    "name": name,
                    "model": "ir.actions.report",
                    "res_id": action.id,
                    # noupdate: the action is not in any data file, a module
                    # upgrade would let ir.model.data._process_end delete it.
                    "noupdate": True,
                }
            )

    @api.model
    def _load_demo_designs(self):
        """demo/reports.xml entry point: create the shipped demo designs.

        Idempotent (records keep their name) and defensive: designs whose
        model/app is not installed in this database are skipped, so the demo
        data loads on any install of the module.
        """
        Module = self.env["ir.module.module"].sudo()
        for spec in demo_designs.get_demo_specs():
            if spec["model"] not in self.env:
                continue
            if spec.get("requires") and not Module.search_count(
                [("name", "=", spec["requires"]), ("state", "=", "installed")]
            ):
                continue
            if self.sudo().search_count([("name", "=", spec["name"])]):
                continue  # already loaded (demo data runs on every upgrade)
            model = self.env["ir.model"].sudo().search([("model", "=", spec["model"])], limit=1)
            if not model:
                continue
            design = spec["design"]()
            self.sudo().create(
                {
                    "name": spec["name"],
                    "model_id": model.id,
                    "report_type": "pdf",
                    "paper_format": design["settings"].get("paper_format", "a4"),
                    "design": json.dumps(design, ensure_ascii=False),
                    "description": spec["description"],
                    "is_template": spec["is_template"],
                }
            )
        return True

    def _create_or_update_dynamic_template(self, key):
        """Since 19.0 every QWeb template is an ir.ui.view (type='qweb') located
        through its ``key`` field: create/update the per-report wrapper that
        tells the generic document template which report it renders."""
        self.ensure_one()
        arch = (
            "<t>"
            "<t t-set=\"rp_report_id\" t-value=\"'%s'\"/>"
            '<t t-call="ow_report_designer.report_dynamic_document"/>'
            "</t>" % self.id
        )
        View = self.env["ir.ui.view"].sudo()
        view = View.with_context(load_all_views=True).search(
            [("key", "=", key), ("type", "=", "qweb")], limit=1
        )
        if view:
            if view.arch_db != arch or view.name != self.name:
                view.write({"arch": arch, "name": "Report Designer: %s" % self.name})
        else:
            View.create(
                {
                    "name": "Report Designer: %s" % self.name,
                    "key": key,
                    "type": "qweb",
                    "mode": "primary",
                    "priority": 64,
                    "arch": arch,
                }
            )
        return key

    # native report.paperformat "format" keys + orientation per design paper key
    _PAPERFORMAT_KEYS = {
        "a4": ("A4", "Portrait"),
        "a4_landscape": ("A4", "Landscape"),
        "letter": ("Letter", "Portrait"),
        "letter_landscape": ("Letter", "Landscape"),
        "a5": ("A5", "Portrait"),
        "a5_landscape": ("A5", "Landscape"),
    }

    def _get_or_create_paperformat(self, design):
        self.ensure_one()
        # the band margins are what wkhtmltopdf gets anyway (see
        # ir.actions.report._run_wkhtmltopdf): store the same values
        margin_top, margin_bottom = compute_band_margins(design, self.paper_format)
        fmt, orientation = self._PAPERFORMAT_KEYS.get(self.paper_format, ("A4", "Portrait"))
        name = "Dynamic Report %s [%s]" % (self._paper_base_label(), self.id)
        vals = {
            "name": name,
            "format": fmt,
            "orientation": orientation,
            # zero horizontal paper margins: designer elements are positioned from
            # the paper corner and wkhtmltopdf clips content at the page margin box,
            # so the design margins are visual guides only.
            "margin_left": 0.0,
            "margin_right": 0.0,
            "margin_top": margin_top,
            "margin_bottom": margin_bottom,
            "dpi": 96,
            "header_spacing": 0,
            "disable_shrinking": True,
            "css_margins": False,
        }
        paper = self._own_print_action().paperformat_id
        if paper:
            changed = self._changed_vals(paper, vals)
            if changed:
                paper.write(changed)
            return paper
        return self.env["report.paperformat"].sudo().create(vals)

    def _paper_base_label(self):
        self.ensure_one()
        return (PAPER_FORMATS.get(self.paper_format, PAPER_FORMATS["a4"])[0]).replace("Dynamic Report ", "")

    def action_open_designer(self):
        self.ensure_one()
        return {
            "type": "ir.actions.client",
            "tag": "ow_report_designer.designer_action",
            "target": "fullscreen",
            "name": self.name,
            "params": {"report_id": self.id},
        }

    def action_new_designer(self):
        """Header button of the list view: create + open the designer."""
        record = self.create({})
        return record.action_open_designer()

    def action_print_directly(self):
        """Print the report (form button) for the record Preview uses.

        NOTE: the button's ``active_ids`` are ids of *this* model, never of the
        report's target model, so they must not be passed on."""
        self.ensure_one()
        action = self.report_action_id
        if not action:
            self._sync_bound_actions()
            action = self.report_action_id
        if not action:
            raise UserError(_("This report cannot be printed."))
        records = self._sample_record(self.model_id.sudo().model)
        if not records:
            raise UserError(
                _("Nothing to print: there are no records on model %s you can read.", self.model_id.name)
            )
        return action.sudo().report_action(records, data={})

    def get_designer_data(self):
        self.ensure_one()
        self._check_designer_access("read")
        return {
            "id": self.id,
            "name": self.name,
            "model_model": self.model_id.model,
            "model_name": self.model_id.name,
            "report_type": self.report_type,
            "paper_format": self.paper_format,
            "is_template": self.is_template,
            "description": self.description or "",
            "design": self.design or json.dumps(DEFAULT_DESIGN),
            "replaces_report_id": self.replaces_report_id.id or False,
            "can_replace": self.env.user.has_group("ow_report_designer.group_report_designer_manager"),
        }

    def get_replaceable_reports(self, model=None):
        """Standard reports of ``model`` a design can be printed instead of."""
        self.ensure_one()
        self._check_designer_access("read")
        model = self._target_model(model)
        reports = self.env["ir.actions.report"].sudo().search(
            [
                ("model", "=", model),
                ("report_designer_report_id", "=", False),
                ("report_type", "in", ("qweb-pdf", "qweb-html")),
            ],
            order="name",
        )
        return [{"id": r.id, "name": r.name} for r in reports]

    def _store_version(self):
        Version = self.env["report.designer.version"].sudo()
        for rec in self:
            Version.create(
                {
                    "report_id": rec.id,
                    "name": rec.name,
                    "design": rec.design,
                    "model": rec.model_id.sudo().model,
                    "paper_format": rec.paper_format,
                }
            )
            Version._prune(rec)

    def get_versions(self):
        self.ensure_one()
        self._check_designer_access("read")
        versions = self.env["report.designer.version"].sudo().search([("report_id", "=", self.id)])
        return [
            {
                "id": v.id,
                "date": fields.Datetime.to_string(v.create_date),
                "user": v.create_uid.name or "",
                "name": v.name or "",
            }
            for v in versions
        ]

    def get_version(self, version_id):
        self.ensure_one()
        self._check_designer_access("read")
        version = self.env["report.designer.version"].sudo().browse(int(version_id)).exists()
        if not version or version.report_id != self:
            raise UserError(_("This version does not exist anymore."))
        return {"name": version.name, "design": version.design, "model": version.model,
                "paper_format": version.paper_format}

    def save_design(self, name, design, settings):
        self.ensure_one()
        self._check_designer_access("write")
        settings = settings if isinstance(settings, dict) else {}
        vals = {"name": name or self.name, "design": design}
        model = settings.get("model")
        paper = settings.get("paper_format")
        rtype = settings.get("report_type")
        if model and model != self.model_id.model:
            self._target_model(model)  # raises for an unknown / technical model
            vals["model_id"] = self.env["ir.model"].sudo()._get_id(model)
        if paper in PAPER_FORMATS:
            vals["paper_format"] = paper
        if rtype in ("pdf", "html"):
            vals["report_type"] = rtype
        if "replaces_report_id" in settings:
            replaces = settings.get("replaces_report_id")
            vals["replaces_report_id"] = int(replaces) if replaces else False
            if self.replaces_report_id.id == vals["replaces_report_id"]:
                del vals["replaces_report_id"]
        self.write(vals)
        self._store_version()
        return {"id": self.id, "name": self.name}

    def save_as_template(self, design, name, description=None):
        self.ensure_one()
        self._check_designer_access("write")
        self.save_design(self.name, design, self._extract_settings(design))
        template = self.copy(
            {
                "name": name or _("%s (Template)", self.name),
                "description": description or False,
                "is_template": True,
                "user_id": self.env.uid,
            }
        )
        return {"id": template.id, "name": template.name}

    @api.model
    def _extract_settings(self, design):
        try:
            settings = json.loads(design).get("settings", {})
        except (TypeError, ValueError, AttributeError):
            return {}
        return settings if isinstance(settings, dict) else {}

    def _sample_record(self, model_name, res_id=None):
        """The record previews and the canvas render: ``res_id`` (the preview
        record picked in the designer) or else the newest one the current user
        can read (no sudo - record rules apply)."""
        if res_id:
            try:
                record = self.env[model_name].browse(int(res_id)).exists()
                if record:
                    record.check_access("read")
                    return record
            except (AccessError, TypeError, ValueError):
                pass
        try:
            return (
                self.env[model_name]
                .with_context(active_test=False)
                .search([], limit=1, order="id desc")
            )
        except AccessError:
            return self.env[model_name].browse()

    def get_sample_data(self, design):
        """Resolve the (possibly unsaved) ``design``'s data-bound elements against
        one real record so the designer canvas shows live values - exactly the
        record ``action_preview`` renders. Returns ``{}`` when nothing resolves;
        per-element failures are skipped, never fatal."""
        self.ensure_one()
        self._check_designer_access("read")
        try:
            design = json.loads(design or "{}")
        except (TypeError, ValueError):
            return {}
        if not isinstance(design, dict):
            return {}
        settings = design.get("settings") if isinstance(design.get("settings"), dict) else {}
        model = self._target_model(settings.get("model"))
        try:
            doc = self._sample_record(model, settings.get("preview_res_id"))
        except Exception:  # noqa: BLE001 - exotic models with search restrictions
            return {}
        if not doc:
            return {}
        renderer = self.env["report.designer.renderer"]
        out = {
            "fields": {},
            "tables": {},
            "barcodes": {},
            "totals": {},
            "images": {},
            "hidden": [],  # elements this record would not print (conditions)
            "doc": doc.display_name,
            "doc_id": doc.id,
        }
        company = renderer._company_for(doc)
        for el in design.get("elements") or []:
            if not isinstance(el, dict) or not el.get("id"):
                continue
            eid, etype = el["id"], el.get("type")
            try:
                if not renderer._is_visible(el, doc):
                    out["hidden"].append(eid)
                if etype == "field" and el.get("field"):
                    out["fields"][eid] = renderer._field_text(el, doc)
                elif etype == "taxtotals":
                    out["totals"][eid] = renderer._tax_totals_rows(el, doc, company)
                elif etype == "paymentqr":
                    out["images"][eid] = self._payment_qr_preview(renderer, doc)
                elif etype in ("barcode", "qrcode") and el.get("field"):
                    raw = renderer._resolve_raw(doc, el["field"])
                    if raw:
                        out["barcodes"][eid] = str(raw)[:80]
                elif etype == "table" and el.get("source"):
                    rows = renderer._resolve_recordset(doc, el["source"])[:8]
                    cols = [
                        c
                        for c in (el.get("columns") or [])
                        if isinstance(c, dict) and c.get("field")
                    ]
                    has_display_type = "display_type" in rows._fields
                    table = []
                    for row in rows:
                        kind = row.display_type if has_display_type else False
                        if kind in SECTION_LINE_TYPES:
                            table.append({"kind": kind, "text": row.name or ""})
                            continue
                        table.append(
                            [
                                renderer.format_value(
                                    row, c["field"], date_only=bool(c.get("dateOnly")), decimals=c.get("decimals")
                                )
                                for c in cols
                            ]
                        )
                    out["tables"][eid] = table
            except Exception:  # noqa: BLE001 - one bad binding must not kill the canvas
                continue
        return out

    @api.model
    def _payment_qr_preview(self, renderer, doc):
        """The payment QR for the canvas, without side effects: Odoo stores the
        QR method it picked on the invoice, which a canvas refresh must not do."""

        class _Rollback(Exception):
            pass

        uri = ""
        try:
            with self.env.cr.savepoint():
                uri = renderer._payment_qr_uri(doc)
                raise _Rollback()
        except _Rollback:
            pass
        doc.invalidate_recordset()
        return uri

    def action_preview(self, design, lang=None):
        """Render the (possibly unsaved) design for one real record, with the
        rights of the current user - in ``lang`` when given (the designer's
        canvas language), else in the language the report would print in."""
        self.ensure_one()
        self._check_designer_access("write")
        try:
            settings = json.loads(design).get("settings") or {}
        except (TypeError, ValueError, AttributeError) as e:
            raise UserError(_("Invalid design: %s", e)) from e
        if settings.get("model") and settings["model"] != self.model_id.model:
            raise UserError(_("Save the report first: its model changed since the last save."))
        self._sync_bound_actions()
        action = self.report_action_id
        if not action:
            raise UserError(_("This report cannot be printed."))
        model = self.model_id.sudo().model
        records = self._sample_record(model, settings.get("preview_res_id"))
        if not records:
            raise UserError(
                _("Nothing to preview: there are no records on model %s you can read.", self.model_id.name)
            )
        # rendered like a normal print (empty ir.actions.report + report_ref),
        # the unsaved design passed as a scoped override (see _get_design_raw)
        pdf_content, _docformat = (
            self.env["ir.actions.report"]
            .with_context(rp_design=design, rp_design_report_id=self.id, rp_lang=lang or False)
            ._render_qweb_pdf(action.id, res_ids=[records.id])
        )
        return base64.b64encode(pdf_content).decode()

    _FIELD_TYPE_ORDER = {
        "char": 10, "text": 11, "html": 12, "selection": 20, "boolean": 21, "integer": 30,
        "float": 31, "monetary": 32, "date": 40, "datetime": 41, "many2one": 50,
        "one2many": 51, "many2many": 52, "binary": 60,
    }

    def get_model_field_tree(self, path=None, search=None, model=None):
        """Return the fields of the report model - or of ``model`` when the
        designer switched model without saving - or of the field at ``path``."""
        self.ensure_one()
        self._check_designer_access("read")
        root_model = self._target_model(model)
        model_name = root_model
        if path:
            model_name = self._resolve_relation_model(root_model, path)
            if not model_name:
                return {"model": False, "sections": []}
        Field = self.env["ir.model.fields"].sudo()
        domain = [("model", "=", model_name)]
        if search:
            pattern = "%%%s%%" % search
            domain = [
                "|",
                ("name", "=ilike", pattern),
                ("field_description", "=ilike", pattern),
                ("model", "=", model_name),
            ]
        # v19: ir.model.fields has no sequence column; nodes are sorted later
        fields_meta = Field.search(domain, order="name asc", limit=800 if search else 2000)
        # NOTE: env.get() returns the model CLASS (whose _fields is empty);
        # env[...] returns a recordset instance with populated _fields.
        try:
            py_model = self.env[model_name]
        except KeyError:
            py_model = None
        section_of = self._form_field_sections(model_name) if not search else {}
        sections = {}
        section_order = []
        for f in fields_meta:
            py_field = py_model._fields.get(f.name) if py_model is not None else None
            if py_field is None or py_field.type == "reference":
                continue
            ftype = py_field.type
            expandable = ftype in ("many2one", "one2many", "many2many") and bool(py_field.comodel_name)
            node = {
                "name": f.name,
                "string": f.field_description or f.name,
                "type": ftype,
                "relation": py_field.comodel_name or "",
                "expandable": expandable,
                "path": ("%s.%s" % (path, f.name)) if path else f.name,
            }
            section = _("Search results") if search else section_of.get(f.name, _("Other Information"))
            if section not in sections:
                sections[section] = []
                section_order.append(section)
            sections[section].append(node)
        if search:
            order = ["Search results"]
        else:
            # keep the natural form order first, then "Other Information" & rest alphabetically
            known = [s for s in section_order if s != _("Other Information")]
            order = known + [s for s in sorted(section_order) if s not in known]
        return {
            "model": model_name,
            "sections": [
                {"name": s, "fields": sorted(sections[s], key=lambda n: (self._FIELD_TYPE_ORDER.get(n["type"], 99), n["string"].lower()))}
                for s in order
                if sections.get(s)
            ],
        }

    def _form_field_sections(self, model_name):
        """Best-effort mapping field name -> form view group label ("General Information"...)."""
        cache = _FORM_SECTIONS_CACHE
        if model_name in cache:
            return cache[model_name]
        mapping = {}
        try:
            view_obj = self.env["ir.ui.view"].sudo()
            views = view_obj.search(
                [("model", "=", model_name), ("type", "=", "form"), ("mode", "in", ("primary", "extension"))],
                order="inherit_id asc, priority desc",
                limit=8,
            )
            arches = [v.get_combined_arch() for v in views]
            arches = [a for a in arches if a]
            if arches:
                # combine: walk views from base to inherited; first label wins
                root = etree.fromstring(arches[0], parser=etree.HTMLParser())
                current = _("Other Information")
                for node in root.iter():
                    if not isinstance(node.tag, str):
                        continue
                    if node.tag in ("group", "label", "separator", "h1", "h2", "h3", "h4"):
                        label = node.get("string") or (node.text and node.text.strip())
                        if label:
                            current = label
                    elif node.tag == "field":
                        fname = node.get("name")
                        if fname and fname not in mapping:
                            mapping[fname] = current
        except Exception:  # noqa: BLE001 - grouping is cosmetic, never block the panel
            _logger.debug("Report Designer: form section mapping failed for %s", model_name, exc_info=True)
        cache[model_name] = mapping
        return mapping

    def _resolve_relation_model(self, model_name, path):
        parts = path.split(".")
        comodel = model_name
        for part in parts:
            try:
                py_model = self.env[comodel]
            except KeyError:
                return False
            field = py_model._fields.get(part)
            if field is None or not getattr(field, "comodel_name", False):
                return False
            comodel = field.comodel_name
        return comodel

    @api.model
    def get_builtin_templates(self):
        """Built-in starting points for the models installed in this database
        (templates of apps that are not installed are left out)."""
        out = []
        for spec in builtin_templates.get_builtin_specs():
            design = spec["design"]()
            out.append(
                {
                    "id": spec["id"],
                    "name": spec["name"],
                    "description": spec["description"],
                    "model": spec["model"],
                    "paper_format": design["settings"].get("paper_format", "a4"),
                    "design": json.dumps(design, ensure_ascii=False),
                }
            )
        for key in BUILTIN_JSON_TEMPLATES:
            try:
                with file_open("ow_report_designer/static/templates/%s.json" % key, "r") as f:
                    out.append(json.load(f))
            except (FileNotFoundError, ValueError, OSError):
                continue
        Model = self.env["ir.model"].sudo()
        names = {m.model: m.name for m in Model.search([("model", "in", [t.get("model") for t in out])])}
        templates = []
        for tpl in out:
            if tpl.get("model") not in names:
                continue
            tpl["available"] = True
            tpl["model_name"] = names[tpl["model"]]
            templates.append(tpl)
        return templates

    @api.private
    def get_report_values(self, docs, designer_report_id):
        record = self.browse(int(designer_report_id)).exists()
        if not record:
            raise UserError(_("The Report Designer report no longer exists."))
        design_raw = record._get_design_raw()
        try:
            design = json.loads(design_raw)
        except (TypeError, ValueError) as e:
            raise UserError(_("Invalid report design: %s", e)) from e
        if not isinstance(design, dict):
            raise UserError(_("Invalid report design."))
        values = {}
        renderer = self.env["report.designer.renderer"]
        forced_lang = self.env.context.get("rp_lang")
        for doc in docs:
            if forced_lang and forced_lang in renderer._installed_lang_codes():
                lang = forced_lang  # designer Preview in its canvas language
            else:
                lang = renderer._doc_lang(design, doc)
            rendered = renderer.with_context(lang=lang).render_document(
                design, doc.with_context(lang=lang), record
            )
            values[doc.id] = {
                "mt": rendered["mt"],
                "mb": rendered["mb"],
                "body": Markup(rendered["body"] or ""),
                "header": Markup(rendered["header"]) if rendered["header"] else False,
                "footer": Markup(rendered["footer"]) if rendered["footer"] else False,
            }
        return values
