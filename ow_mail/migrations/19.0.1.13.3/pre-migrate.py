"""Merge duplicate rows, so the unique constraints can be created.

Odoo 19 ignores ``_sql_constraints``, so up to 19.0.1.13.2 none of these tables
had its constraint. When existing rows violate a new constraint, Odoo only logs
a warning and carries on without it.

Nothing the user entered is thrown away: references move to the row that stays,
empty contact fields are filled from the duplicates, and a tag with the same
name but another IMAP keyword is renamed, since messages may carry that keyword.
"""
import logging

from psycopg2.extensions import quote_ident

_logger = logging.getLogger(__name__)


def _duplicates(cr, table, columns, order="id"):
    """Yield lists of ids that share ``columns``; the first one is to stay."""
    cr.execute(f"""
        SELECT array_agg(id ORDER BY {order})
          FROM {table}
         GROUP BY {columns}
        HAVING count(*) > 1
    """)
    return [row[0] for row in cr.fetchall()]


def _merge(cr, table, keep, drop):
    """Point every foreign key at ``keep`` and delete ``drop``."""
    cr.execute("""
        SELECT c.conrelid::regclass::text, a.attname
          FROM pg_constraint c
          JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
         WHERE c.contype = 'f' AND c.confrelid = %s::regclass
           AND array_length(c.conkey, 1) = 1
    """, (table,))
    for ref_table, column in cr.fetchall():
        column = quote_ident(column, cr._cnx)
        cr.execute(f"UPDATE {ref_table} SET {column} = %s WHERE {column} = ANY(%s)",
                   (keep, drop))
    cr.execute(f"DELETE FROM {table} WHERE id = ANY(%s)", (drop,))
    _logger.info("ow_mail: merged %s rows %s into %s", table, drop, keep)


def migrate(cr, version):
    if not version:
        return

    for keep, *drop in _duplicates(cr, "ow_mail_folder", "account_id, full_path"):
        # The highest marks, or mail that was already handled would be
        # announced and filed again.
        cr.execute("""
            UPDATE ow_mail_folder
               SET last_seen_uid = m.seen, auto_link_uid = m.linked
              FROM (SELECT max(last_seen_uid) AS seen, max(auto_link_uid) AS linked
                      FROM ow_mail_folder WHERE id = ANY(%s)) m
             WHERE id = %s
        """, ([keep, *drop], keep))
        _merge(cr, "ow_mail_folder", keep, drop)

    # Most recently used first
    for keep, *drop in _duplicates(cr, "ow_mail_contact", "user_id, email",
                                   "last_used DESC NULLS LAST, id"):
        for other in drop:
            cr.execute("""
                UPDATE ow_mail_contact k
                   SET company = COALESCE(NULLIF(k.company, ''), o.company),
                       phone = COALESCE(NULLIF(k.phone, ''), o.phone),
                       note = COALESCE(NULLIF(k.note, ''), o.note),
                       partner_id = COALESCE(k.partner_id, o.partner_id)
                  FROM ow_mail_contact o
                 WHERE k.id = %s AND o.id = %s
            """, (keep, other))
        _merge(cr, "ow_mail_contact", keep, drop)

    # The lowest id is the row the client has been using
    for keep, *drop in _duplicates(cr, "ow_mail_preferences", "user_id"):
        _merge(cr, "ow_mail_preferences", keep, drop)

    for keep, *drop in _duplicates(cr, "ow_mail_trusted_sender", "user_id, email"):
        _merge(cr, "ow_mail_trusted_sender", keep, drop)

    for keep, *drop in _duplicates(cr, "ow_mail_tag",
                                   "user_id, name, COALESCE(imap_keyword, '')"):
        _merge(cr, "ow_mail_tag", keep, drop)
    for _keep, *others in _duplicates(cr, "ow_mail_tag", "user_id, name"):
        for tag_id in others:
            # The id makes the new name unique
            cr.execute("UPDATE ow_mail_tag SET name = name || ' (' || id || ')' "
                       "WHERE id = %s", (tag_id,))
            _logger.info("ow_mail: renamed duplicate tag %s", tag_id)
