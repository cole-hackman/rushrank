"""Downloading PNM photos for exports.

Exports (share cards, slide decks) download each PNM's photo from the backend.
Photos uploaded through the app live in this project's Supabase storage, so
that is the only place fetched from by default. A chapter that imports photo
links from somewhere else can have that host allowed with PHOTO_HOSTS, a
comma-separated list of host names served over https.
"""
from __future__ import annotations

import asyncio
import logging
import os
from urllib.parse import unquote, urlsplit

import httpx

logger = logging.getLogger(__name__)

# Phone photos run to about 12 MB. Anything far beyond that is not a headshot.
MAX_PHOTO_BYTES = 25 * 1024 * 1024

_STORAGE_PATH = "/storage/v1/object/"
_DEFAULT_PORTS = {"http": 80, "https": 443}


class PhotoNotAllowed(ValueError):
    """The link does not point at a place photos are fetched from."""


class PhotoTooLarge(ValueError):
    """The download went past MAX_PHOTO_BYTES."""


def _ascii_host(host: str) -> str | None:
    """A host name in the form it is connected to (lower case, punycode)."""
    try:
        return httpx.URL(f"https://{host}/").raw_host.decode("ascii").lower() or None
    except (ValueError, httpx.InvalidURL, UnicodeError):
        return None


def _target(url: str) -> tuple[str, str, int, str, bool] | None:
    """(scheme, host, port, path, direct) that a request for `url` would go to.

    None unless the link is a plain http(s) URL that reads the same way to the
    standard library and to httpx, which is what sends the request. `direct`
    is False when the path climbs out of a folder, however that is spelled.
    """
    try:
        parts = urlsplit(url)
        port = parts.port
        sent = httpx.URL(url)
        host = sent.raw_host.decode("ascii").lower()
    except (ValueError, httpx.InvalidURL, UnicodeError):
        return None
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not host or not parts.hostname:
        return None
    # No photo link carries a user name or password.
    if parts.username is not None or parts.password is not None or sent.userinfo:
        return None
    if port is None:
        port = _DEFAULT_PORTS[scheme]
    if sent.scheme != scheme or (sent.port or _DEFAULT_PORTS[scheme]) != port:
        return None
    if parts.hostname.lower() not in (host, sent.host.lower()):
        return None

    path = sent.raw_path.split(b"?", 1)[0].decode("ascii", "replace")
    direct = True
    for spelled in (parts.path, path):
        lowered = spelled.lower()
        if "\\" in spelled or "%2f" in lowered or "%5c" in lowered:
            direct = False
        if any(unquote(segment) in (".", "..") for segment in spelled.split("/")):
            direct = False
    return scheme, host, port, path, direct


def _extra_hosts() -> set[str]:
    hosts = (_ascii_host(h.strip()) for h in os.getenv("PHOTO_HOSTS", "").split(",") if h.strip())
    return {h for h in hosts if h}


def photo_url_allowed(url: str | None) -> bool:
    """True when `url` is in this project's storage or on an allowed host."""
    if not url or not isinstance(url, str):
        return False
    target = _target(url.strip())
    if target is None:
        return False
    scheme, host, port, path, direct = target

    storage_url = (os.getenv("SUPABASE_URL") or "").strip()
    storage = _target(storage_url) if storage_url else None
    if storage is not None and (scheme, host, port) == storage[:3]:
        # Only the storage part of that host, named directly.
        if not direct:
            return False
        # SUPABASE_URL is sometimes set with a trailing slash, and links saved
        # under that setting carry a doubled one. Both spellings are the same
        # place.
        base = storage[3].rstrip("/")
        while "//" in path:
            path = path.replace("//", "/")
        return path.startswith(base + _STORAGE_PATH)

    return scheme == "https" and port == 443 and host in _extra_hosts()


def _host_for_log(url: object) -> str:
    try:
        host = urlsplit(url.strip()).hostname if isinstance(url, str) else None
    except ValueError:
        host = None
    return ascii(host)[:100] if host else "unreadable"


async def fetch_photo(url: str, timeout: float = 15.0) -> bytes:
    """Download a photo. Raises if the link is not allowed, fails or is too big."""
    if not photo_url_allowed(url):
        # Say so once per attempt: without this a missing photo on an export
        # has no explanation anywhere. The host is enough to act on.
        logger.warning("Photo link refused (host %s)", _host_for_log(url))
        raise PhotoNotAllowed("photo link refused")

    # `timeout` bounds each read; this bounds the whole download.
    return await asyncio.wait_for(_download(url.strip(), timeout), timeout=timeout * 2)


async def _download(url: str, timeout: float) -> bytes:
    # Redirects are not followed, and the size is counted on the bytes as they
    # arrive, before any decompression.
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        async with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
            if response.status_code != 200:
                raise httpx.HTTPStatusError(
                    f"photo link answered {response.status_code}", request=response.request, response=response
                )
            if response.headers.get("content-encoding", "identity").strip().lower() not in ("", "identity"):
                raise PhotoNotAllowed("photo arrived compressed")
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_raw():
                size += len(chunk)
                if size > MAX_PHOTO_BYTES:
                    raise PhotoTooLarge("photo is larger than the download limit")
                chunks.append(chunk)
            return b"".join(chunks)
