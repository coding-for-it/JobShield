"""
Safe outbound HTTP for URLs typed by users (guards against SSRF).

Problem: the job-URL and company-website checks make the SERVER fetch whatever address a user
types. Without a guard, a user could make it request http://127.0.0.1:..., a private network
host, or a cloud metadata address (http://169.254.169.254/), and learn from the result
(reachable / status code / words found) what exists inside the server's network.

What this module does:
  * only http and https are allowed
  * the host name is resolved and EVERY address must be public (no loopback, private,
    link-local, carrier-grade NAT, multicast or reserved addresses; IPv4-in-IPv6 is unwrapped)
  * redirects are followed by hand (max 5), and every hop is checked again, so a public page
    cannot bounce the request to an internal address
  * at most 1 MB of the response is read (no memory exhaustion by a huge page)

Known limit: the address is checked just before connecting, not pinned to the connection, so a
very determined attacker running their own DNS could still try "DNS rebinding". Closing that
needs a custom transport that connects to the checked IP.
"""
import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from typing import Callable, Dict, Optional
from urllib.parse import urljoin, urlparse

import httpx

MAX_REDIRECTS = 5
MAX_BYTES = 1_000_000
ALLOWED_SCHEMES = ("http", "https")


class FetchError(Exception):
    """Base class: the page could not be fetched for a reason we want to report calmly."""


class UnsafeURLError(FetchError):
    """The URL points somewhere that must never be requested (private/internal/not http(s))."""


class HostNotFoundError(FetchError):
    """The host name does not resolve."""


class TooManyRedirectsError(FetchError):
    """The page redirected more than MAX_REDIRECTS times."""


@dataclass
class FetchResult:
    status_code: int
    text: str
    final_url: str
    truncated: bool = False


def is_public_address(address: str) -> bool:
    """True only for normal public internet addresses."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])     # drop an IPv6 zone id such as fe80::1%eth0
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped                                    # ::ffff:127.0.0.1 is really 127.0.0.1
    return ip.is_global and not ip.is_multicast


async def assert_public_url(url: str, resolver: Optional[Callable] = None) -> None:
    """Raise UnsafeURLError / HostNotFoundError unless `url` is an http(s) URL on public addresses.
    `resolver(host, port)` may be injected (tests); it must return getaddrinfo-style tuples."""
    parsed = urlparse(url)
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError("Only http and https addresses can be checked.")
    host = parsed.hostname
    if not host:
        raise UnsafeURLError("The URL has no host name.")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        raise UnsafeURLError("The URL has an invalid port.")

    try:
        if resolver is not None:
            infos = resolver(host, port)
        else:
            infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise HostNotFoundError("The host name could not be resolved.")

    addresses = {info[4][0] for info in infos}
    if not addresses:
        raise HostNotFoundError("The host name could not be resolved.")
    if not all(is_public_address(a) for a in addresses):
        raise UnsafeURLError("The address is private, local or internal, so it was not requested.")


async def safe_get(
    url: str,
    *,
    timeout: float,
    headers: Optional[Dict[str, str]] = None,
    resolver: Optional[Callable] = None,
    max_redirects: int = MAX_REDIRECTS,
    max_bytes: int = MAX_BYTES,
) -> FetchResult:
    """GET `url` with the protections described at the top of this file."""
    current = url
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers=headers) as client:
        for _hop in range(max_redirects + 1):
            await assert_public_url(current, resolver)
            async with client.stream("GET", current) as response:
                location = response.headers.get("location")
                if 300 <= response.status_code < 400 and location:
                    current = urljoin(current, location)
                    continue

                chunks, size, truncated = [], 0, False
                async for chunk in response.aiter_bytes():
                    chunks.append(chunk)
                    size += len(chunk)
                    if size >= max_bytes:
                        truncated = True
                        break
                body = b"".join(chunks)[:max_bytes]
                try:
                    text = body.decode(response.encoding or "utf-8", errors="replace")
                except LookupError:                              # unknown charset name in the headers
                    text = body.decode("utf-8", errors="replace")
                return FetchResult(response.status_code, text, current, truncated)
    raise TooManyRedirectsError(f"The page redirected more than {max_redirects} times.")
