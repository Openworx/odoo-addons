"""Permission gate for MCP calls.

Layers (all must pass):
  1. Hard blocklist — models that are NEVER exposed, even in YOLO full.
  2. MCP access config (ow.mcp.model.access) — unless YOLO bypasses it.
  3. Odoo native ACL (check_access) — always enforced.
"""
import logging
import os
import re

from odoo.exceptions import AccessError
from odoo.tools import config as odoo_config


_logger = logging.getLogger(__name__)


BLOCKLIST_RE = re.compile(
    r'^('
    # The whole ir.* namespace: RCE, config, secrets, views, scheduling, ACL
    # (ir.model.fields computes code, ir.asset injects JS into the backend,
    # ir.default, ir.actions.*, ir.ui.menu, ir.profile...). Nothing an MCP
    # client needs.
    r'ir\..*'
    # Users, groups, API keys, auth helpers, automation.
    r'|res\.users(\..*)?'
    r'|res\.groups(\..*)?'
    r'|auth[._].*'
    r'|base_automation.*'
    r'|base_import\..*'
    # Settings: creating a res.config.settings reads every config_parameter
    # (API keys of third-party integrations).
    r'|res\.config(\..*)?'
    # Mail transport / templates (QWeb/inline rendering) / credentials.
    r'|fetchmail\..*'
    r'|mail\.(mail|template.*|alias.*|ice\.server)'
    r'|google\..*|microsoft\..*|calendar\.provider\.config'
    # Payment / banking / certificates / IAP credentials.
    r'|payment\.(provider|token)'
    r'|online\.bank\.statement\.provider.*'
    r'|certificate\..*|l10n\.es\.aeat\.certificate.*'
    r'|iap\..*'
    # Integrations holding tokens/secrets.
    r'|whatsapp\.account'
    r'|ow\.mail\..*'
    # The MCP server's own config: model rows, audit, OAuth keys/tokens. A
    # row exposing these would let an MCP admin widen their own access.
    r'|ow\.mcp\..*'
    # Odoo internal registry / bus.
    r'|bus\..*'
    r')$'
)

_OP_FIELD = {
    'read': 'allow_read',
    'write': 'allow_write',
    'create': 'allow_create',
    'unlink': 'allow_delete',
}
_OP_ALIASES = {'delete': 'unlink'}


def is_mcp_user(user):
    """True if `user` may use MCP at all: active, internal (not portal /
    public) and member of "MCP User" (implied by "MCP Administrator").

    the old code only defined the group; any user with
    a valid API key or OAuth token (portal users included) could call /mcp.
    """
    user = user.sudo()
    return bool(
        user.exists() and user.active and not user.share
        and user.has_group('ow_mcp_server.group_mcp_user')
    )


def check_model_access(env, model_name, op):
    """Raise AccessError unless all layers allow `op` on `model_name` for env.user."""
    op = _OP_ALIASES.get(op, op)
    if op not in _OP_FIELD:
        raise AccessError(f'Unknown MCP op: {op!r}')

    if BLOCKLIST_RE.match(model_name):
        raise AccessError(
            f'Model {model_name!r} is permanently blocked by the MCP server.'
        )

    if model_name not in env:
        raise AccessError(f'Model {model_name!r} does not exist.')

    cfg = env['ow.mcp.config'].sudo().get_singleton()
    yolo = _effective_yolo_mode(cfg)
    skip_mcp_layer = (yolo == 'full') or (yolo == 'read' and op == 'read')

    if not skip_mcp_layer:
        ma = env['ow.mcp.model.access'].sudo().search([
            ('model_name', '=', model_name),
            ('active', '=', True),
        ], limit=1)
        if not ma:
            raise AccessError(f'Model {model_name!r} is not exposed via MCP.')
        if not ma[_OP_FIELD[op]]:
            raise AccessError(f'Op {op!r} not allowed on {model_name!r} via MCP.')
        if ma.group_ids and not (env.user.all_group_ids & ma.group_ids):
            raise AccessError(
                f'User lacks group membership for MCP access to {model_name!r}.'
            )

    # Odoo-native enforcement, always. Empty recordset → model-level ACL
    # check (Odoo 19 replacement for the deprecated check_access_rights).
    env[model_name].check_access(op)
    return True


def is_blocked_field(env, model_name, fname):
    """True if `fname` really is a field of a blocked model, handed out by
    `model_name` through `_inherits`.

    `website.page` delegates to `ir.ui.view` that way: without this check its
    `arch` lets a client write QWeb, which can read anything. Blocked like the
    model itself: no field allow-list or YOLO mode opens it.
    """
    if model_name not in env:
        return False
    Model = env[model_name]
    field = Model._fields.get(fname)
    if field is None or not field.related:
        return False
    # Follow the link rather than `field.inherited`: website.page declares
    # `arch` itself again, as a related field through `view_id`.
    link, _, rest = field.related.partition('.')
    if link not in Model._inherits.values():
        return False
    parent = Model._fields[link].comodel_name
    return bool(BLOCKLIST_RE.match(parent)) or \
        is_blocked_field(env, parent, rest.split('.')[0])


def _writes_to_blocked_model(env, model_name, fname):
    """True if writing `fname` changes a record of a blocked model, or makes
    this record stand for another one: an `_inherits` field, its link field
    (`view_id`), or a writable related field that ends on or passes through a
    blocked model (`website.page.properties.visibility`).
    """
    if is_blocked_field(env, model_name, fname):
        return True
    if model_name not in env:
        return False
    Model = env[model_name]
    if any(link == fname and BLOCKLIST_RE.match(parent)
           for parent, link in Model._inherits.items()):
        return True
    field = Model._fields.get(fname)
    if field is None or not field.related:
        return False
    current = model_name
    for hop in field.related.split('.'):
        if BLOCKLIST_RE.match(current) or \
                _writes_to_blocked_model(env, current, hop):
            return True
        hop_field = env[current]._fields[hop]
        if not hop_field.relational:
            return False
        current = hop_field.comodel_name
    return False


def _dev_or_test_mode():
    """True when the server runs with --dev=* or --test-enable.

    dev_mode is read from CLI only (Odoo ignores it in odoo.conf); test_enable
    is set by the test runner. Production never sets either, so this gates
    YOLO tightly to dev/test environments.
    """
    return bool(odoo_config.get('dev_mode')) or bool(
        odoo_config.get('test_enable'),
    )


def _effective_yolo_mode(cfg):
    """Return the yolo_mode that is actually honored at runtime.

    The config field may be set to 'read'/'full' but those modes are only
    active when BOTH conditions hold:
      - the server runs with --dev=* or --test-enable
      - the env var OW_MCP_ALLOW_YOLO is '1'

    Otherwise we silently downgrade to 'off' so that an accidentally-flipped
    field in production cannot open up access.
    """
    mode = cfg.yolo_mode if cfg else 'off'
    if mode == 'off':
        return 'off'
    if not _dev_or_test_mode():
        _logger.warning(
            'MCP: yolo_mode=%r ignored — server is not in --dev or '
            '--test-enable mode.', mode,
        )
        return 'off'
    if os.environ.get('OW_MCP_ALLOW_YOLO') != '1':
        _logger.warning(
            'MCP: yolo_mode=%r ignored — set OW_MCP_ALLOW_YOLO=1 in the '
            'environment to confirm.', mode,
        )
        return 'off'
    return mode


def get_model_allowlist(env, model_name):
    """Return the configured allow-list or None if no allow-list is set.

    Callers must distinguish None (unrestricted) from [] (deny-all).
    """
    ma = env['ow.mcp.model.access'].sudo().search(
        [('model_name', '=', model_name)], limit=1,
    )
    allowed = ma.allowed_fields() if ma else None
    if allowed is None:
        return None  # not set; [] = explicit deny-all, [...] = fields
    return [f for f in allowed if not is_blocked_field(env, model_name, f)]


def filter_fields(env, model_name, requested_fields):
    """Return the subset of requested_fields permitted by ow.mcp.model.access.

    If the model has no allow-list (allowed_fields_json empty/missing), the
    caller's list is returned unchanged. If the allow-list is empty list [],
    nothing is allowed. Fields of a blocked model are dropped either way.
    """
    allowed = get_model_allowlist(env, model_name)
    if allowed is None:
        return [f for f in requested_fields
                if not is_blocked_field(env, model_name, f)]
    if not requested_fields:
        return allowed
    return [f for f in requested_fields if f in allowed]


def per_model_limit(env, model_name, global_cap):
    """Return the narrower of (ow.mcp.model.access.max_records, global_cap).

    max_records=0 means "inherit the global cap", consistent with the field's
    help text.
    """
    ma = env['ow.mcp.model.access'].sudo().search(
        [('model_name', '=', model_name)], limit=1,
    )
    per = (ma.max_records or 0) if ma else 0
    if per <= 0:
        return global_cap
    return min(per, global_cap)


# Leaf operators + domain connectors we tolerate. Everything else (custom
# operators, malformed entries) is rejected.
_DOMAIN_CONNECTORS = frozenset(('&', '|', '!'))


# operators whose right-hand side is a sub-domain
# evaluated on the comodel (Odoo 17+).
_SUBDOMAIN_OPERATORS = frozenset(('any', 'not any', 'any!', 'not any!'))


def assert_domain_fields_allowed(env, model_name, domain, _nested=False):
    """Reject search domains that reference forbidden columns.

    Applied to `search_records`, `search_count`, and `read_group` so a
    caller cannot probe forbidden columns — e.g. a count oracle on
    `password ilike '$2b$%'` — by hiding them inside a domain.

    Dotted paths are walked hop-by-hop (H2). Each hop is rejected when:
      - the current model matches BLOCKLIST_RE, or
      - a non-root hop traverses into a model with no ow.mcp.model.access
        row (i.e. not exposed via MCP), or
      - the field at that hop is outside the per-model allow-list.

    Walking stops at the first non-relational field (the leaf) or at an
    unknown field name (deferred to the ORM).

    when the path ends on a relational field,
    `any` / `not any` sub-domains are validated recursively on the comodel
    (they were not inspected at all), and a string value — which the ORM
    resolves with a name search on the comodel — requires the comodel to
    be exposed too.
    """
    if not domain:
        return
    bad = []
    for atom in domain:
        if isinstance(atom, str):
            if atom in _DOMAIN_CONNECTORS:
                continue
            bad.append(atom)
            continue
        if not isinstance(atom, (list, tuple)) or len(atom) != 3:
            bad.append(repr(atom))
            continue
        field_expr = atom[0]
        if not isinstance(field_expr, str):
            bad.append(repr(atom))
            continue
        comodel = _walk_domain_path(
            env, model_name, field_expr, strict_root=_nested,
        )
        if not comodel:
            continue
        operator, value = atom[1], atom[2]
        if isinstance(operator, str) and \
                operator.lower() in _SUBDOMAIN_OPERATORS:
            if not isinstance(value, (list, tuple)):
                bad.append(repr(atom))
                continue
            assert_domain_fields_allowed(env, comodel, value, _nested=True)
        elif _is_name_search_value(value):
            _assert_model_exposed(env, comodel, field_expr)
    if bad:
        raise AccessError(
            f'Malformed domain on {model_name}: {bad}'
        )


def _is_name_search_value(value):
    if isinstance(value, str):
        return True
    return isinstance(value, (list, tuple)) and any(
        isinstance(v, str) for v in value
    )


def _assert_model_exposed(env, model_name, dotted):
    if BLOCKLIST_RE.match(model_name):
        raise AccessError(
            f'Domain traversal reaches blocked model {model_name!r} '
            f'via {dotted!r}.'
        )
    # A filter answers questions about the model as well as a read does, so
    # its read permission, required groups and Odoo ACL apply too.
    check_model_access(env, model_name, 'read')
    if not env['ow.mcp.model.access'].sudo().search_count(
        [('model_name', '=', model_name)], limit=1,
    ):
        raise AccessError(
            f'Domain traverses into {model_name!r} which is not '
            f'exposed via MCP (path: {dotted!r}).'
        )


def _walk_domain_path(env, model_name, dotted, strict_root=False):
    """Validate every hop of a (possibly dotted) field path.

    Returns the comodel name when the path ends on a relational field,
    else None. With `strict_root` the first model must be exposed too (it
    is a comodel reached through `any`).
    """
    parts = dotted.split('.')
    current = model_name
    for i, hop in enumerate(parts):
        if BLOCKLIST_RE.match(current):
            raise AccessError(
                f'Domain traversal reaches blocked model {current!r} '
                f'via {dotted!r}.'
            )
        if current not in env:
            raise AccessError(
                f'Unknown model {current!r} in domain path {dotted!r}.'
            )
        Model = env[current]
        if is_blocked_field(env, current, hop):
            raise AccessError(
                f'Field {current}.{hop!r} belongs to a model that is '
                f'permanently blocked by the MCP server (path: {dotted!r}).'
            )
        ma = env['ow.mcp.model.access'].sudo().search(
            [('model_name', '=', current)], limit=1,
        )
        if i == 0 and not strict_root:
            # Root model: preserve the original noop semantics — when no
            # MA row exists, leave gating to check_model_access elsewhere.
            if not ma:
                return None
        else:
            # Non-root hop: traversal into another model. Require that this
            # user may read it through MCP; otherwise the dotted path could
            # reach data whose MCP allow-list was never consulted.
            _assert_model_exposed(env, current, dotted)
        allow = ma.allowed_fields() if ma else None
        if allow is not None and hop not in allow:
            raise AccessError(
                f'Domain references field {current}.{hop!r} not allowed '
                f'via MCP (path: {dotted!r}).'
            )
        f = Model._fields.get(hop)
        if f is None:
            # Unknown field at this hop — defer to the ORM's own error.
            return None
        if not f.relational:
            return None  # leaf reached
        current = f.comodel_name
    return current


_ORDER_TERM_RE = re.compile(
    r'^\s*([A-Za-z_][\w.]*)(?:\s+(?:asc|desc))?'
    r'(?:\s+nulls\s+(?:first|last))?\s*$',
    re.IGNORECASE,
)


def assert_order_allowed(env, model_name, order):
    """`order` may only sort on fields (and
    dotted paths) the caller could also filter on; sorting by a hidden
    column is an ordering oracle on it.
    """
    if not order:
        return
    if not isinstance(order, str):
        raise AccessError(f'Invalid order clause {order!r}.')
    for term in order.split(','):
        m = _ORDER_TERM_RE.match(term)
        if not m:
            raise AccessError(f'Invalid order clause {order!r}.')
        if m.group(1) != 'id':  # ids are returned anyway
            _walk_domain_path(env, model_name, m.group(1))


def assert_fields_allowed(env, model_name, fields):
    """Raise AccessError if any field belongs to a blocked model or is
    outside the model's allow-list (when set).
    """
    _refuse_blocked_fields(
        model_name, [f for f in fields if is_blocked_field(env, model_name, f)])
    ma = env['ow.mcp.model.access'].sudo().search(
        [('model_name', '=', model_name)], limit=1,
    )
    if not ma:
        return
    allowed = ma.allowed_fields()
    if allowed is None:
        return
    extra = [f for f in fields if f not in allowed]
    if extra:
        raise AccessError(f'Fields not allowed via MCP on {model_name}: {extra}')


def assert_no_blocked_writes(env, model_name, values):
    """Raise AccessError if writing `values` would change a record of a
    blocked model through `model_name`.
    """
    _refuse_blocked_fields(
        model_name,
        [f for f in values if _writes_to_blocked_model(env, model_name, f)])


def _refuse_blocked_fields(model_name, blocked):
    if blocked:
        raise AccessError(
            f'Fields of a model that is permanently blocked by the MCP '
            f'server, on {model_name}: {blocked}'
        )


# x2many command opcodes that mutate data beyond a simple link/unlink.
# 0 = create, 1 = update, 2 = unlink-and-delete. We block these because they
# write to a *different* model whose MCP allow-list would otherwise be
# bypassed via the parent's allow-list. Opcodes 3 (forget), 4 (link), 5
# (clear), 6 (replace) only touch relation rows on a many2many — but NOT on
# a one2many, see _one2many_command_ops.
_FORBIDDEN_X2M_OPS = frozenset({0, 1, 2})


def _one2many_command_ops(env, field, op):
    """MCP ops that link-only command `op` really performs on the comodel
    of one2many `field` (Odoo 19 `One2many.write_real`):
      3 UNLINK, 5 CLEAR: remove lines → DELETE them when the inverse
        many2one is ondelete='cascade', else write the inverse to False;
      4 LINK: write the inverse of the line (moves it from its document);
      6 SET: both of the above.
    """
    inverse = env[field.comodel_name]._fields.get(field.inverse_name)
    remove = 'unlink' if getattr(inverse, 'ondelete', None) == 'cascade' \
        else 'write'
    return {3: {remove}, 4: {'write'}, 5: {remove}, 6: {remove, 'write'}}.get(
        op, set(),
    )


def assert_no_nested_writes(env, model_name, values):
    """Reject x2many create/update/unlink commands in a write values dict.

    Protects the MCP field allow-list: without this, a caller with write
    access to model A can inject `child_ids=[(0, 0, {...})]` and create or
    mutate records on a related model B whose MCP allow-list was never
    consulted. Only the link-only opcodes (3, 4, 5, 6) are permitted, and
    on a one2many only if the comodel's MCP row allows their real effect.
    """
    if not isinstance(values, dict):
        return
    model = env[model_name] if model_name in env else None
    model_fields = getattr(model, '_fields', {}) if model is not None else {}
    for fname, val in values.items():
        field = model_fields.get(fname)
        if field is None or field.type not in ('one2many', 'many2many'):
            continue
        if not isinstance(val, (list, tuple)):
            continue
        for cmd in val:
            if not isinstance(cmd, (list, tuple)) or not cmd:
                raise AccessError(
                    f'Invalid x2many command on {model_name}.{fname!r}; '
                    f'only opcodes 3/4/5/6 (link-only) are allowed via MCP.'
                )
            op = cmd[0]
            if op in _FORBIDDEN_X2M_OPS:
                raise AccessError(
                    f'Nested write on {model_name}.{fname!r} is not '
                    f'permitted via MCP (opcode {op}). Use separate '
                    f'create_record / update_record / delete_record calls '
                    f'against the related model so its allow-list applies.'
                )
            if field.type == 'one2many':
                # The comodel's MCP row must allow what the command does.
                for mcp_op in _one2many_command_ops(env, field, op):
                    check_model_access(env, field.comodel_name, mcp_op)
                    if mcp_op == 'write':
                        assert_fields_allowed(
                            env, field.comodel_name, [field.inverse_name],
                        )
