"""The country database OW Shield downloads itself: one file per Odoo database
in the data directory of the server.

Workers find out about a new version by looking at the file, so nothing of it
is stored in PostgreSQL. A database configured in odoo.conf (geoip_country_db)
is the fallback, see middleware._geo_reader.
"""
import contextlib
import gzip
import io
import os
import tarfile
import tempfile
import time
import zlib

import requests

from odoo.tools import config

DBIP_URL = ("https://download.db-ip.com/free/"
            "dbip-country-lite-%04d-%02d.mmdb.gz")
MAXMIND_URL = ("https://download.maxmind.com/geoip/databases/"
               "GeoLite2-Country/download?suffix=tar.gz")

LOOK_EVERY = 5                      # seconds between two looks at the file
TIMEOUT = 10                        # seconds without any data
DOWNLOAD_MAX_SECONDS = 60           # for the whole file
DOWNLOAD_MAX_BYTES = 32 * 1024 * 1024
FILE_MAX_BYTES = 64 * 1024 * 1024
KNOWN_ADDRESS = "8.8.8.8"           # every usable database knows this one

_open = {}          # dbname -> (look again at, file signature, reader)


class CountryDbError(Exception):
    """No new version; the message is safe to show."""


class NotPublished(CountryDbError):
    """The publisher has no file for this month (yet)."""


def path(dbname):
    return os.path.join(config["data_dir"], "ow_shield", dbname,
                        "country.mmdb")


def exists(dbname):
    return os.path.isfile(path(dbname))


def reader(dbname):
    """Reader of the downloaded file, None when there is none."""
    now = time.monotonic()
    known = _open.get(dbname)
    if known and known[0] > now:
        return known[2]
    found = signature = None
    try:
        stat = os.stat(path(dbname))
        signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        if known and known[1] == signature:
            found = known[2]
        else:
            from geoip2.database import Reader  # optional in Odoo as well
            # memory mapped: the workers share the 8 MB
            found = Reader(path(dbname))
    except Exception:
        # no file, or one that cannot be read: the same as no database
        found = None
    _open[dbname] = (now + LOOK_EVERY, signature, found)
    return found


def forget():
    _open.clear()


def remove(dbname):
    with contextlib.suppress(OSError):
        os.unlink(path(dbname))
    with contextlib.suppress(OSError):
        os.rmdir(os.path.dirname(path(dbname)))
    _open.pop(dbname, None)


def save(dbname, content):
    """Check a new version and put it in place in one step: a worker never
    sees half a file, and one that still uses the old version can go on doing
    so. Returns the name and the date of the database."""
    target = path(dbname)
    temporary = None
    try:
        os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=os.path.dirname(target))
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
        found = check(temporary)
        os.replace(temporary, target)
        temporary = None
    except OSError as error:
        raise CountryDbError("The server cannot write the file (%s)"
                             % type(error).__name__) from None
    finally:
        if temporary:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
    _open.pop(dbname, None)
    return found


def check(filename):
    """Name and date of a database, after trying it out."""
    try:
        from geoip2.database import Reader
    except ImportError:
        raise CountryDbError(
            "The Python library geoip2 is not installed") from None
    try:
        with Reader(filename) as found:
            metadata = found.metadata()
            if not found.country(KNOWN_ADDRESS).country.iso_code:
                raise ValueError("no country")
            return metadata.database_type, metadata.build_epoch
    except Exception:
        raise CountryDbError("The file is not a country database") from None


def _get(url, auth=None, redirect=False):
    deadline = time.monotonic() + DOWNLOAD_MAX_SECONDS
    content = bytearray()
    try:
        with requests.get(url, auth=auth, timeout=TIMEOUT, stream=True,
                          allow_redirects=False) as response:
            status = response.status_code
            if redirect and status in (301, 302, 303, 307, 308):
                target = response.headers.get("Location") or ""
                if not target.startswith("https://"):
                    raise CountryDbError("The server forwards to an address "
                                         "that is not secure")
                # without the login: the address itself is signed
                return _get(target)
            if status == 404:
                raise NotPublished("The file is not there (HTTP 404)")
            if status in (401, 403):
                raise CountryDbError("The account ID or license key is "
                                     "refused (HTTP %d)" % status
                                     if auth else
                                     "The server answered HTTP %d" % status)
            if status == 429:
                raise CountryDbError("The daily limit on downloads is "
                                     "reached (HTTP 429)")
            if status != 200:
                raise CountryDbError("The server answered HTTP %d" % status)
            for chunk in response.iter_content(65536):
                content += chunk
                if len(content) > DOWNLOAD_MAX_BYTES:
                    raise CountryDbError("The file is too large")
                if time.monotonic() > deadline:
                    raise CountryDbError("The download takes too long")
    except requests.RequestException as error:
        # the text of a requests exception can hold a signed address
        raise CountryDbError(
            "No connection (%s)" % type(error).__name__) from None
    return bytes(content)


def _unpacked(stream):
    content = stream.read(FILE_MAX_BYTES + 1)
    if len(content) > FILE_MAX_BYTES:
        raise CountryDbError("The file is too large")
    return content


def download_dbip(year, month):
    packed = _get(DBIP_URL % (year, month))
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:
            return _unpacked(stream)
    except (OSError, EOFError, zlib.error):
        raise CountryDbError("The file is damaged") from None


def download_maxmind(account, key):
    packed = _get(MAXMIND_URL, auth=(account, key), redirect=True)
    try:
        with tarfile.open(fileobj=io.BytesIO(packed), mode="r:gz") as archive:
            # read in memory, nothing is extracted to disk
            for member in archive:
                if member.isfile() and member.name.endswith(".mmdb"):
                    return _unpacked(archive.extractfile(member))
    except (OSError, EOFError, zlib.error, tarfile.TarError):
        raise CountryDbError("The file is damaged") from None
    raise CountryDbError("The archive holds no country database")
