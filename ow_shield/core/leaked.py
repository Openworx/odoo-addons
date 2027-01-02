"""Is a password in a public data leak? Asked at Have I Been Pwned.

Only the first five characters of the SHA-1 of the password leave the server.
The service answers with every leaked hash that starts with them, hundreds at
a time, and the comparison happens here. It never learns the password, nor
whether it was found. Nothing about the password is stored.
"""
import hashlib
import logging
import threading
import time

import requests

import odoo
from odoo.sql_db import db_connect

_logger = logging.getLogger(__name__)

API_URL = "https://api.pwnedpasswords.com/range/"
TIMEOUT = 5                 # seconds
CHECK_EVERY = 24 * 3600     # seconds, per password and worker process
RETRY_AFTER = 3600          # seconds, after a failed check
MAX_KEYS = 4096

_next_check = {}            # (dbname, uid, hash prefix) -> monotonic ts


def sha1(password):
    # the service is indexed by SHA-1; this hash protects nothing
    return hashlib.sha1(
        password.encode(), usedforsecurity=False).hexdigest().upper()


def count(digest):
    """How often the password with this SHA-1 occurs in known leaks."""
    response = requests.get(
        API_URL + digest[:5], timeout=TIMEOUT, allow_redirects=False,
        # padding hides the size of the answer from who watches the line
        headers={"Add-Padding": "true", "User-Agent": "ow_shield"})
    if response.status_code != 200:
        raise requests.HTTPError("HTTP %d" % response.status_code)
    for line in response.text.splitlines():
        suffix, _sep, times = line.partition(":")
        if suffix.strip().upper() == digest[5:]:
            return int(times)       # 0 for a padding line
    return 0


def start(dbname, uid, digest, ip):
    """Check in the background: a login must not wait for another server."""
    key = (dbname, uid, digest[:5])
    now = time.monotonic()
    if now < _next_check.get(key, 0.0):
        return
    if len(_next_check) >= MAX_KEYS:
        _next_check.clear()
    _next_check[key] = now + CHECK_EVERY
    threading.Thread(target=check, args=(dbname, uid, digest, ip),
                     name="ow_shield.leaked", daemon=True).start()


def check(dbname, uid, digest, ip):
    try:
        times = count(digest)
        if not times:
            return
        with db_connect(dbname).cursor() as cr:
            cr.rollback()  # fresh transaction (see middleware)
            env = odoo.api.Environment(cr, uid, {"ip": ip})
            env["res.users"]._waf_report_leaked_password(times)
            cr.commit()
    except Exception as error:
        _next_check[(dbname, uid, digest[:5])] = (
            time.monotonic() + RETRY_AFTER)
        # the type only: a message could hold the address with the prefix
        _logger.warning("OW Shield: leaked password check failed (%s)",
                        type(error).__name__)
