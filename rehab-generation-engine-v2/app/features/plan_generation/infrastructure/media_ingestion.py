"""Bounded direct-video ingestion with DNS pinning and verified HTTPS.

Webpage scraping is intentionally unsupported. Every redirect is revalidated;
the connection uses only a previously checked public address while TLS still
verifies the original hostname. Environment HTTP proxies are not consulted.
"""

from __future__ import annotations

import http.client
import hashlib
import ipaddress
import socket
import ssl
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from app.features.plan_generation.domain.source_permissions import is_owner_blocked_host

MAX_MEDIA_BYTES = 20 * 1024 * 1024
MAX_SECONDS = 30.0
_DNS_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="media-dns")
_DNS_SLOTS = threading.BoundedSemaphore(4)


class MediaImportError(ValueError):
    """Why a video address could not be imported.

    `reason` is the media_lifecycle.QUARANTINE_REASONS code a doctor-provided
    address is quarantined with (V3): `source_not_permitted` for an address or
    redirect the source checks refuse, `too_large` for the size bound, and
    `not_playable` (the default) for everything that leaves no playable video.
    """

    def __init__(self, message: str = "", *, reason: str = "not_playable"):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class ImportedMedia:
    content: bytes
    content_type: str


def validate_remote_url(value: str) -> tuple[str, str]:
    if len(value) > 8192 or any(ord(char) < 32 for char in value):
        raise MediaImportError("Use a valid direct HTTPS video address.", reason="source_not_permitted")
    try:
        url = urlsplit(value.strip())
        host = (url.hostname or "").encode("idna").decode("ascii").rstrip(".").lower()
        if (
            url.scheme != "https"
            or not host
            or url.username
            or url.password
            or url.port not in (None, 443)
            or url.fragment
        ):
            raise ValueError()
        if (
            "%" in host
            or host == "localhost"
            or host.endswith((".localhost", ".local", ".internal"))
        ):
            raise ValueError()
        if is_owner_blocked_host(host):
            raise MediaImportError("This source is not approved for automated use.", reason="source_not_permitted")
        normalized = urlunsplit(
            (
                "https",
                f"[{host}]" if ":" in host else host,
                quote(url.path or "/", safe="/%:@!$&'()*+,;=-._~"),
                quote(url.query, safe="/%?:@!$&'()*+,;=-._~"),
                "",
            )
        )
        return normalized, host
    except (ValueError, UnicodeError) as exc:
        raise MediaImportError(
            "Use a public HTTPS video address without credentials or a custom port.",
            reason="source_not_permitted",
        ) from exc


_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


def is_public_destination(value: str) -> bool:
    """True only when the destination actually reached is a public address.

    `ipaddress.is_global` judges an IPv6 wrapper, not the IPv4 host it carries:
    on CPython 3.12 the deprecated IPv4-compatible form (`::127.0.0.1`) and the
    NAT64 prefix (`64:ff9b::a9fe:a9fe` -> 169.254.169.254) both report global.
    The embedded IPv4 address is what a translator dials, so it is judged.
    """
    address = ipaddress.ip_address(value)
    if not address.is_global:
        return False
    if address.version == 6:
        if address in _IPV4_COMPATIBLE:
            return False  # deprecated (RFC 4291 2.5.5.1); never a legitimate answer
        if address.ipv4_mapped is not None:
            return address.ipv4_mapped.is_global
        if address in _NAT64_WELL_KNOWN:
            return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF).is_global
        if address.sixtofour is not None and not address.sixtofour.is_global:
            return False
        if address.teredo is not None and not address.teredo[1].is_global:
            return False
    return True


def public_addresses(host: str) -> list[str]:
    """Every checked public address of `host`, IPv4 first (C5-10).

    The list used to be sorted as text and only its first entry was dialled,
    so a host whose IPv6 address sorted first ("2a00:..." < "34....") was
    reached over IPv6 alone: on a server without an IPv6 route every import
    from it failed as "could not be downloaded". IPv4 addresses come first in
    resolver order, then IPv6; the connection tries each in turn.
    """
    try:
        resolved = [row[4][0] for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
        unique = list(dict.fromkeys(resolved))
        addresses = sorted(unique, key=lambda value: ipaddress.ip_address(value).version != 4)
    except OSError as exc:
        raise MediaImportError("The video host could not be reached. Check its address.") from exc
    if not addresses or any(not is_public_destination(address) for address in addresses):
        raise MediaImportError("Private or local network video addresses are not supported.", reason="source_not_permitted")
    return addresses


def _resolve_before_deadline(host: str, remaining: float) -> list[str]:
    # OS getaddrinfo cannot be cancelled safely. Keep at most four outstanding
    # resolver calls per process, with no unbounded executor submission queue.
    # A timed-out call retains its slot until the OS resolver actually returns.
    # Completion may occur after timeout or after the pool is replaced. The
    # callback must release exactly the semaphore acquired by this dispatch.
    slots = _DNS_SLOTS
    if remaining <= 0 or not slots.acquire(blocking=False):
        raise MediaImportError("The video resolver is busy. Try again later.")
    try:
        future = _DNS_POOL.submit(public_addresses, host)
    except BaseException:
        slots.release()
        raise
    future.add_done_callback(lambda _future: slots.release())
    try:
        return future.result(timeout=remaining)
    except TimeoutError as exc:
        future.cancel()
        raise MediaImportError("The video host lookup timed out. Check its address.") from exc


def _connection(host: str, address, timeout: float) -> http.client.HTTPSConnection:
    """An HTTPS connection to `host` dialled only at checked addresses.

    `address` is one checked address or the ordered list of them; each is
    tried until one connects (C5-10), and the last connect error is raised.
    One connect budget covers them all (A6, 2026-10-13: each address was given
    the whole timeout, so N unreachable addresses held the import N times its
    budget, and the download timer cannot interrupt a dial that has no socket).
    """
    connection = http.client.HTTPSConnection(
        host, timeout=timeout, context=ssl.create_default_context()
    )
    candidates = [address] if isinstance(address, str) else list(address)

    def dial(_address, timeout=None, source_address=None):
        failure: OSError | None = None
        ends = None if timeout is None else time.monotonic() + timeout
        for candidate in candidates:
            left = None if ends is None else ends - time.monotonic()
            if left is not None and left <= 0:
                raise socket.timeout("the connect budget is spent across the checked addresses") from failure
            try:
                return socket.create_connection((candidate, 443), left, source_address)
            except OSError as exc:
                failure = exc
        raise failure or OSError("no checked address to connect to")

    # HTTPSConnection.connect wraps this socket with server_hostname=self.host,
    # preserving certificate/hostname verification while preventing DNS rebinding.
    connection._create_connection = dial
    return connection


def _verify_container(content: bytes, declared: str) -> str:
    if declared == "video/mp4" and len(content) >= 12 and content[4:8] == b"ftyp":
        return "video/mp4"
    if declared == "video/webm" and content.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    raise MediaImportError(
        "Use a direct MP4 or WebM video file. Webpage links and other file types cannot be imported."
    )


def import_video(
    source: str,
    *,
    permitted_source_sha256: str | None = None,
    permission_expires_at: datetime | None = None,
) -> ImportedMedia:
    """Fetch bounded bytes, optionally fenced to an admitted canonical URL.

    The digest is supplied by the server permission adapter, never proof of
    rights by itself. A redirected address needs its own prior admission; this
    bounded importer refuses it before DNS or another request. Existing plain
    transport callers retain SSRF validation but do not gain permission checks.
    The server's earliest authority recheck bounds the original monotonic
    transport budget, including active socket work; it cannot extend that cap.
    """
    started = time.monotonic()
    transport_budget = MAX_SECONDS
    if permission_expires_at is not None:
        if permission_expires_at.tzinfo is None or permission_expires_at.utcoffset() is None:
            raise MediaImportError("A timezone-aware server permission deadline is required.")
        transport_budget = min(
            transport_budget,
            (permission_expires_at - datetime.now(timezone.utc)).total_seconds(),
        )

    def remaining_time() -> float:
        remaining = transport_budget - (time.monotonic() - started)
        if permission_expires_at is not None:
            permission_remaining = (
                permission_expires_at - datetime.now(timezone.utc)
            ).total_seconds()
            if permission_remaining <= 0:
                raise MediaImportError("The source permission expired during this import.")
            remaining = min(remaining, permission_remaining)
        if remaining <= 0:
            raise MediaImportError("The video import timed out. Try a smaller direct video file.")
        return remaining

    current = source
    for _ in range(4):
        current, host = validate_remote_url(current)
        if (
            permitted_source_sha256 is not None
            and hashlib.sha256(current.encode()).hexdigest() != permitted_source_sha256
        ):
            raise MediaImportError("This video address has no matching source permission.", reason="source_not_permitted")
        addresses = _resolve_before_deadline(host, remaining_time())
        remaining = remaining_time()
        connection = _connection(host, tuple(addresses), min(5.0, remaining))
        response = None
        expired = threading.Event()

        def interrupt_download():
            # wait_for(to_thread(...)) alone cannot stop a blocked read. Shut
            # down the actual transport at the global deadline, including a
            # response-owned socket after HTTPConnection has released it.
            expired.set()
            transport = getattr(connection, "sock", None)
            if transport is None and response is not None:
                transport = getattr(
                    getattr(getattr(response, "fp", None), "raw", None), "_sock", None
                )
            if transport is not None:
                try:
                    transport.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            connection.close()

        deadline = threading.Timer(remaining, interrupt_download)
        deadline.daemon = True
        deadline.start()
        try:
            url = urlsplit(current)
            target = url.path + (f"?{url.query}" if url.query else "")
            remaining_time()
            connection.request(
                "GET",
                target,
                headers={
                    "Accept": "video/mp4, video/webm",
                    "Accept-Encoding": "identity",
                    "User-Agent": "UzCure-Media/1.0",
                },
            )
            remaining_time()
            response = connection.getresponse()
            remaining_time()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise MediaImportError("The video host returned an invalid redirect.", reason="source_not_permitted")
                current = urljoin(current, location)
                continue
            if response.status != 200:
                raise MediaImportError("The video file is unavailable at this address.")
            content_type = (
                (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
            )
            if content_type not in ("video/mp4", "video/webm"):
                raise MediaImportError(
                    "Use a direct MP4 or WebM video file; webpage links cannot be imported."
                )
            length = response.getheader("Content-Length")
            if length and (
                not length.isdigit() or len(length) > 8 or int(length) > MAX_MEDIA_BYTES
            ):
                raise MediaImportError("Choose a demonstration no larger than 20 MiB.", reason="too_large")
            chunks, size = [], 0
            while True:
                remaining_time()
                # read1 returns after one buffered/raw read, so a slow stream
                # cannot keep filling a large read while hiding elapsed time.
                chunk = response.read1(min(65536, MAX_MEDIA_BYTES - size + 1))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_MEDIA_BYTES:
                    raise MediaImportError("Choose a demonstration no larger than 20 MiB.", reason="too_large")
                chunks.append(chunk)
            remaining_time()
            if expired.is_set():
                raise MediaImportError(
                    "The video import timed out. Try a smaller direct video file."
                )
            if length and size != int(length):
                raise MediaImportError("The video download ended before the complete file arrived.")
            content = b"".join(chunks)
            return ImportedMedia(content, _verify_container(content, content_type))
        except (OSError, UnicodeError, http.client.HTTPException) as exc:
            raise MediaImportError(
                "The video could not be downloaded. Check the address and try again."
            ) from exc
        finally:
            deadline.cancel()
            deadline.join()
            connection.close()
    raise MediaImportError(
        "The video address redirects too many times. Use the direct file address.",
        reason="source_not_permitted",
    )
