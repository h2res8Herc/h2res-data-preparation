"""Verified HTTPS downloads with bounded retries for public input sources."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import IncompleteRead
import os
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


class SourceDownloadError(RuntimeError):
    def __init__(self, message, *, temporary=False):
        super().__init__(message)
        self.temporary = temporary


def verified_tls_context():
    context = ssl.create_default_context()
    bundle = os.environ.get("H2RES_CA_BUNDLE")
    if bundle:
        try:
            context.load_verify_locations(cafile=bundle)
        except OSError:
            raise SourceDownloadError(
                f"Cannot load H2RES_CA_BUNDLE from {bundle}. Select a readable PEM CA bundle."
            ) from None
    return context


def retry_delay(headers, attempt):
    value = headers.get("Retry-After") if headers else None
    if value:
        if value.isascii() and value.isdecimal() and len(value) < 10:
            return int(value)
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
    return 2 ** (attempt - 1)


def read_source(request, label, consume, *, timeout, attempts):
    """Fetch and consume a response. Keep credentials in request URLs out of error logs."""
    context = verified_tls_context()
    for attempt in range(1, attempts + 1):
        headers = None
        try:
            with urlopen(request, timeout=timeout, context=context) as response:
                return consume(response)
        except HTTPError as error:
            detail = f"HTTP {error.code}"
            temporary = error.code in {408, 429, 500, 502, 503, 504}
            headers = error.headers
            error.close()
        except (URLError, ssl.SSLError, IncompleteRead, ConnectionError, TimeoutError) as error:
            reason = error.reason if isinstance(error, URLError) else error
            if isinstance(reason, ssl.SSLCertVerificationError):
                message = getattr(reason, "verify_message", "untrusted certificate")
                raise SourceDownloadError(
                    f"{label}: TLS certificate verification failed ({message}). "
                    "Check the Windows trust store for the approved network CA, or set H2RES_CA_BUNDLE "
                    "to the PEM CA bundle supplied by your IT administrator."
                ) from None
            detail = f"connection failed ({type(reason).__name__})"
            temporary = not isinstance(reason, ssl.SSLError)
        delay = retry_delay(headers, attempt)
        if not temporary or attempt == attempts or delay > 30:
            raise SourceDownloadError(
                f"{label}: {detail} after {attempt} attempt(s).", temporary=temporary
            ) from None
        print(f"WARNING: {label}: {detail}. Retrying in {delay:.1f} s ({attempt + 1}/{attempts}).", flush=True)
        time.sleep(delay)
