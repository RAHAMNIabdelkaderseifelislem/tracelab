"""Server-side request forgery defence for outbound target calls.

TraceLab calls URLs that a user types in. That is the textbook SSRF shape: the
attacker is not the network, it is the *tenant*, and the prize is whatever the
API process can reach and they cannot — ``169.254.169.254`` (cloud instance
metadata), ``127.0.0.1`` (the API itself, the database's admin socket), a Redis
on the private subnet, a controller in ``10.0.0.0/8``.

Four separate tricks have to be defeated, and this module treats them as four
separate problems because they fail in different ways:

**1. Address literals.** ``http://127.0.0.1/`` is obvious; ``http://2130706433/``,
``http://0x7f000001/``, ``http://017700000001/`` and ``http://127.1/`` are the
same address written to slip past a string check. :func:`classify_ip` parses the
legacy integer forms rather than trusting ``ipaddress`` to reject them.

**2. DNS.** A hostname is resolved once. *Every* returned address must be public:
a record set of ``[93.184.216.34, 127.0.0.1]`` is an attack, not a mistake.

**3. DNS rebinding.** Validating a name and then letting the HTTP client resolve
it again is a time-of-check/time-of-use hole: the second answer can differ from
the first. So :func:`resolve_and_check` returns the address it validated, and the
connector connects to *that address*, sending the original name in ``Host`` and,
for TLS, in SNI. There is no second lookup to win.

**4. Redirects.** A public URL that answers ``302 → http://169.254.169.254/``
launders the check. Redirects are not followed by the client; each ``Location``
goes back through :func:`resolve_and_check`, up to a small hop limit.

Local development is the one exception, and it is explicit: ``allow_private`` (env
``TRACELAB_ALLOW_PRIVATE_TARGETS``) or an entry in ``TRACELAB_TARGET_ALLOWLIST``
of the form ``host`` or ``host:port``. The allowlist is checked *before* address
classification and never relaxes the scheme rule.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

#: Only these schemes are ever called. ``file://``, ``gopher://`` and friends are
#: classic SSRF vectors and TraceLab has no reason to speak them.
ALLOWED_SCHEMES = frozenset({"http", "https"})

DEFAULT_PORTS = {"http": 80, "https": 443}

#: Hostnames that name cloud metadata services directly. Resolution usually
#: catches these anyway; the denylist means a hostile DNS server cannot use them.
METADATA_HOSTNAMES = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
        "metadata.azure.com",
        "metadata.tencentyun.com",
    }
)

#: Ranges that are not "the public internet". ``ipaddress`` knows most of these;
#: the extras are ranges its properties do not call private but which are still
#: internal or non-routable enough to be someone's control plane.
_EXTRA_BLOCKED = (
    ipaddress.ip_network("100.64.0.0/10"),  # carrier-grade NAT, incl. Aliyun metadata
    ipaddress.ip_network("192.0.0.0/24"),  # IETF protocol assignments
    ipaddress.ip_network("198.18.0.0/15"),  # benchmarking
    ipaddress.ip_network("240.0.0.0/4"),  # reserved, incl. broadcast
    ipaddress.ip_network("64:ff9b::/96"),  # NAT64: embeds an IPv4 address
    ipaddress.ip_network("2001:db8::/32"),  # documentation
    ipaddress.ip_network("2002::/16"),  # 6to4: embeds an IPv4 address
)

#: 6to4 and NAT64 hide an IPv4 address in a v6 one; these are the bit offsets it
#: sits at. Unwrapping means ``2002:7f00:0001::`` cannot be loopback-by-proxy.
_EMBEDDED_V4_NETWORKS = (
    (ipaddress.ip_network("64:ff9b::/96"), 96),
    (ipaddress.ip_network("2002::/16"), 16),
)


class SsrfError(Exception):
    """An outbound URL was refused.

    ``reason`` is a stable, non-secret classification safe to return to the
    caller (``private_address``, ``scheme_not_allowed`` …); ``detail`` carries the
    host and address for the operator's log. The message never contains a
    credential: the URL is the user's, the secret is not in it.
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}" if detail else reason)


@dataclass(frozen=True)
class ResolvedTarget:
    """A validated URL: the address to connect to and the name to present."""

    url: str
    scheme: str
    host: str
    port: int
    ip: str
    path: str
    query: str

    @property
    def connect_url(self) -> str:
        """The URL to dial: host replaced by the validated address.

        TLS is unaffected because the certificate is still checked against the
        original name, which the connector passes as ``sni_hostname``.
        """
        address = f"[{self.ip}]" if ":" in self.ip else self.ip
        default = DEFAULT_PORTS[self.scheme]
        netloc = address if self.port == default else f"{address}:{self.port}"
        return urlunsplit((self.scheme, netloc, self.path or "/", self.query, ""))

    @property
    def host_header(self) -> str:
        """``Host`` for the pinned connection: the name the target expects."""
        default = DEFAULT_PORTS[self.scheme]
        return self.host if self.port == default else f"{self.host}:{self.port}"


def _parse_legacy_ipv4(value: str) -> ipaddress.IPv4Address | None:
    """Parse ``2130706433``, ``0x7f000001``, ``017700000001`` and ``127.1``.

    ``inet_aton`` accepts all of them and so does a browser, a proxy and most
    HTTP clients. ``ipaddress.ip_address`` accepts none of them, which is exactly
    the gap an attacker uses, so the forms are parsed here explicitly.
    """
    parts = value.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    numbers: list[int] = []
    for part in parts:
        if not part:
            return None
        try:
            if part.lower().startswith("0x"):
                numbers.append(int(part, 16))
            elif len(part) > 1 and part.startswith("0"):
                numbers.append(int(part, 8))
            else:
                numbers.append(int(part, 10))
        except ValueError:
            return None
    if any(number < 0 for number in numbers):
        return None
    if len(numbers) == 1:
        if numbers[0] > 0xFFFFFFFF:
            return None
        return ipaddress.IPv4Address(numbers[0])
    # 32 bits split over the given parts: the last part takes the remainder.
    head, last = numbers[:-1], numbers[-1]
    if any(number > 255 for number in head):
        return None
    width = 8 * (4 - len(numbers) + 1)
    if last >= 1 << width:
        return None
    combined = 0
    for index, number in enumerate(head):
        combined |= number << (8 * (3 - index))
    combined |= last
    return ipaddress.IPv4Address(combined)


def _embedded_ipv4(address: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address inside an IPv4-mapped, NAT64 or 6to4 address."""
    mapped = address.ipv4_mapped
    if mapped is not None:
        return mapped
    raw = address.packed
    for network, offset in _EMBEDDED_V4_NETWORKS:
        if address in network:
            bits = offset // 8
            return ipaddress.IPv4Address(raw[bits : bits + 4])
    return None


def classify_ip(value: str) -> str | None:
    """Return a refusal reason for ``value``, or ``None`` if it is public.

    Public means: a globally routable unicast address. Everything a cloud
    network hides behind the API — loopback, private, link-local, shared,
    multicast, unspecified, reserved, and any IPv6 form that embeds one of those —
    is a reason string.
    """
    text = value.strip().strip("[]")
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        legacy = _parse_legacy_ipv4(text)
        if legacy is None:
            return "not_an_address"
        address = legacy

    if isinstance(address, ipaddress.IPv6Address) and address.scope_id:
        return "scoped_address"
    embedded = _embedded_ipv4(address) if isinstance(address, ipaddress.IPv6Address) else None
    if embedded is not None:
        # Classify the address it stands for: ::ffff:127.0.0.1 is loopback.
        inner = classify_ip(str(embedded))
        if inner is not None:
            return inner

    # Order matters for the reported reason, not for safety: every branch below
    # refuses. ``is_private`` in current Python releases already answers True for
    # 0.0.0.0, 255.255.255.255 and the benchmarking ranges, so the more specific
    # classifications are asked first - otherwise the operator's log says
    # "private_address" about a broadcast address and sends them looking in the
    # wrong place.
    if address.is_unspecified:
        return "unspecified_address"
    if address.is_loopback:
        return "loopback_address"
    if address.is_link_local:
        # Covers 169.254.0.0/16 and fe80::/10 - where instance metadata lives.
        return "link_local_address"
    if address.is_multicast:
        return "multicast_address"
    for network in _EXTRA_BLOCKED:
        if address.version == network.version and address in network:
            return "reserved_address"
    if address.is_reserved:
        return "reserved_address"
    if address.is_private:
        return "private_address"
    if not address.is_global:
        # Belt and braces: anything ipaddress refuses to call global is refused
        # here too, so a future Python release that reclassifies a range cannot
        # silently widen what this service will dial.
        return "non_global_address"
    return None


def system_resolver(host: str, port: int) -> list[str]:
    """Every address ``host`` resolves to, or an empty list."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        return []
    addresses: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0] not in addresses:
            addresses.append(str(sockaddr[0]))
    return addresses


Resolver = Callable[[str, int], "list[str]"]


def _allowlisted(host: str, port: int, entries: Iterable[str]) -> bool:
    for entry in entries:
        candidate = entry.strip().lower()
        if not candidate:
            continue
        if candidate == host.lower() or candidate == f"{host.lower()}:{port}":
            return True
    return False


def _split(url: str) -> tuple[str, str, int, str, str]:
    """``(scheme, host, port, path, query)`` or a refusal."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise SsrfError("scheme_not_allowed", scheme or "(none)")
    if parts.username or parts.password:
        raise SsrfError("credentials_in_url", "user:pass@ is not accepted in a target URL")
    host = (parts.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise SsrfError("missing_host", url)
    try:
        port = parts.port or DEFAULT_PORTS[scheme]
    except ValueError as exc:
        raise SsrfError("invalid_port", url) from exc
    return scheme, host, port, parts.path, parts.query


def resolve_all(
    url: str,
    *,
    allow_private: bool = False,
    allowlist: Iterable[str] = (),
    resolver: Resolver | None = None,
) -> list[ResolvedTarget]:
    """Validate ``url`` and return **every** address it may be dialled at.

    More than one address is normal — ``localhost`` is ``::1`` and ``127.0.0.1``,
    and plenty of hosts publish an AAAA and an A record. Returning all of them lets
    the caller fall back when one family is unreachable, which is the difference
    between "this target works" and "this target works on my machine".

    The list is only ever addresses that passed the guard: a refused address is an
    exception, never a candidate that was quietly dropped.
    """
    scheme, host, port, path, query = _split(url)

    if _allowlisted(host, port, allowlist):
        address = _first_address(host, port, resolver) or host
        return [ResolvedTarget(url, scheme, host, port, address, path, query)]

    if host in METADATA_HOSTNAMES:
        raise SsrfError("metadata_endpoint", host)

    candidates: list[ResolvedTarget] = []
    for address in _addresses_for(host, port, resolver):
        reason = classify_ip(address)
        if reason is not None:
            # Development escape hatch for loopback and RFC1918 only. Link-local
            # is where instance metadata lives, so it stays refused even here -
            # "allow private targets" must never mean "allow the metadata API".
            if allow_private and reason in {"loopback_address", "private_address"}:
                candidates.append(ResolvedTarget(url, scheme, host, port, address, path, query))
                continue
            raise SsrfError(reason, f"{host} -> {address}")
        candidates.append(ResolvedTarget(url, scheme, host, port, address, path, query))
    return candidates


def resolve_and_check(
    url: str,
    *,
    allow_private: bool = False,
    allowlist: Iterable[str] = (),
    resolver: Resolver | None = None,
) -> ResolvedTarget:
    """Validate ``url`` and pin the first address it may be dialled at."""
    return resolve_all(url, allow_private=allow_private, allowlist=allowlist, resolver=resolver)[0]


def _addresses_for(host: str, port: int, resolver: Resolver | None) -> list[str]:
    literal = classify_ip(host)
    if literal != "not_an_address":
        return [host]
    addresses = (resolver or system_resolver)(host, port)
    if not addresses:
        raise SsrfError("unresolvable_host", host)
    return addresses


def _first_address(host: str, port: int, resolver: Resolver | None) -> str | None:
    if classify_ip(host) != "not_an_address":
        return host
    addresses = (resolver or system_resolver)(host, port)
    return addresses[0] if addresses else None


def check_redirect(
    location: str,
    *,
    base_url: str,
    allow_private: bool = False,
    allowlist: Iterable[str] = (),
    resolver: Resolver | None = None,
) -> ResolvedTarget:
    """Validate a ``Location`` header against the same rules as the first hop.

    Relative locations are resolved against ``base_url``. There is no "trusted
    host" short-circuit: a redirect to the same public host is re-checked too,
    because the cheap version of this check is the one that gets bypassed.
    """
    from urllib.parse import urljoin

    absolute = urljoin(base_url, location)
    return resolve_and_check(
        absolute, allow_private=allow_private, allowlist=allowlist, resolver=resolver
    )


def allowlist_from(value: str | Iterable[str]) -> list[str]:
    """Parse ``TRACELAB_TARGET_ALLOWLIST`` (comma-separated ``host[:port]``)."""
    if isinstance(value, str):
        return [entry.strip() for entry in value.split(",") if entry.strip()]
    return [entry.strip() for entry in value if entry and entry.strip()]
