import logging

from odoo import SUPERUSER_ID, api
from odoo.tools import email_normalize_all

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """The alert e-mail address of the settings becomes an alert channel."""
    # SQL: the field is gone from the model, its column is not yet
    cr.execute("SELECT alert_email FROM waf_config "
               "WHERE alert_email IS NOT NULL ORDER BY id LIMIT 1")
    row = cr.fetchone()
    if not row or not row[0].strip():
        return
    emails = email_normalize_all(row[0])
    if not emails:
        _logger.warning("OW Shield: the alert e-mail address in the settings "
                        "is not valid; alerts go to all administrators")
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["waf.alert.channel"].create({
        "name": "E-mail", "kind": "email", "email": ", ".join(emails)})
