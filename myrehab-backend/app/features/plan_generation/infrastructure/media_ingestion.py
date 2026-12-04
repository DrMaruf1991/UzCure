"""Bounded direct-video ingestion with DNS pinning and verified HTTPS.

Webpage scraping is intentionally unsupported. Every redirect is revalidated;
the connection uses only a previously checked public address while TLS still
verifies the original hostname. Environment HTTP proxies are not consulted.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

MAX_MEDIA_BYTES = 20 * 1024 * 1024
MAX_SECONDS = 30.0
_DNS_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="media-dns")
_DNS_SLOTS = threading.BoundedSemaphore(4)


class MediaImportError(ValueError):
    pass


@dataclass(frozen=True)
class ImportedMedia:
    content: bytes
    content_type: str


def validate_remote_url(value: str) -> tuple[str, str]:
    if len(value) > 8192 or any(ord(char) < 32 for char in value):
        raise MediaImportError("Use a valid direct HTTPS video address.")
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
            "Use a public HTTPS video address without credentials or a custom port."
        ) from exc


def public_addresses(host: str) -> list[str]:
    try:
        addresses = sorted(
            {row[4][0] for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
        )
    except OSError as exc:
        raise MediaImportError("The video host could not be reached. Check its address.") from exc
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise MediaImportError("Private or local network video addresses are not supported.")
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


def _connection(host: str, address: str, timeout: float) -> http.client.HTTPSConnection:
    connection = http.client.HTTPSConnection(
        host, timeout=timeout, context=ssl.create_default_context()
    )
    # HTTPSConnection.connect wraps this socket with server_hostname=self.host,
    # preserving certificate/hostname verification while preventing DNS rebinding.
    connection._create_connection = lambda _address, timeout=None, source_address=None: (
        socket.create_connection((address, 443), timeout, source_address)
    )
    return connection


def _verify_container(content: bytes, declared: str) -> str:
    if declared == "video/mp4" and len(content) >= 12 and content[4:8] == b"ftyp":
        return "video/mp4"
    if declared == "video/webm" and content.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    raise MediaImportError(
        "Use a direct MP4 or WebM video file. Webpage links and other file types cannot be imported."
    )


def import_video(source: str) -> ImportedMedia:
    started = time.monotonic()
    current = source
    for _ in range(4):
        current, host = validate_remote_url(current)
        addresses = _resolve_before_deadline(host, MAX_SECONDS - (time.monotonic() - started))
        remaining = MAX_SECONDS - (time.monotonic() - started)
        if remaining <= 0:
            raise MediaImportError("The video import timed out. Try a smaller direct video file.")
        connection = _connection(host, addresses[0], min(5.0, remaining))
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
            connection.request(
                "GET",
                target,
                headers={
                    "Accept": "video/mp4, video/webm",
                    "Accept-Encoding": "identity",
                    "User-Agent": "UzCure-Media/1.0",
                },
            )
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise MediaImportError("The video host returned an invalid redirect.")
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
                raise MediaImportError("Choose a demonstration no larger than 20 MiB.")
            chunks, size = [], 0
            while True:
                if time.monotonic() - started >= MAX_SECONDS:
                    raise MediaImportError(
                        "The video import timed out. Try a smaller direct video file."
                    )
                # read1 returns after one buffered/raw read, so a slow stream
                # cannot keep filling a large read while hiding elapsed time.
                chunk = response.read1(min(65536, MAX_MEDIA_BYTES - size + 1))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_MEDIA_BYTES:
                    raise MediaImportError("Choose a demonstration no larger than 20 MiB.")
                chunks.append(chunk)
            if expired.is_set() or time.monotonic() - started >= MAX_SECONDS:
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
        "The video address redirects too many times. Use the direct file address."
    )
