"""The Host-header check every request passes first (1.5-F19).

DNS rebinding: a page on a hostile name rebinds that name to 127.0.0.1. Its
requests are then same-origin with the viewer, and their client IP is
loopback, so the same-host gate (``routes_config._require_local``, F10)
passes them. The Host header still carries the hostile name, so the server
answers only to the loopback names and the name it was told to serve as.

NOTE: Starlette's TrustedHostMiddleware does not fit: it strips a port with
``split(":")[0]``, which turns ``[::1]:8377`` into ``[`` and refuses IPv6
loopback.
"""
import ipaddress
import re

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})

# a bracketed IPv6 literal or a name/IPv4 without a colon, then an optional
# port of digits; anything else (an empty port, a bare IPv6) is malformed
_HOST = re.compile(r"(\[[0-9a-f:.]+\]|[^\[\]:]+)(?::[0-9]+)?")

# a wildcard bind is an address no browser names, so it adds nothing
_WILDCARDS = frozenset({"", "0.0.0.0", "::", "::0", "[::]"})


def _bracket_v6(name: str) -> str:
    """Return ``name`` as a bracketed, compressed IPv6 literal when it is one.

    One address has many spellings (``fe80:0::1``, ``FE80::1``); a browser
    sends the compressed form, so both sides are compared in it.

    Parameters
    ----------
    name : str
        A lowercase host name, IPv4 address or IPv6 address, bare or
        bracketed.

    Returns
    -------
    str
        ``[<compressed>]`` for an IPv6 address; ``name`` unchanged otherwise
        (including a bracketed text that does not parse as one).
    """
    try:
        ip = ipaddress.ip_address(name.removeprefix("[").removesuffix("]"))
    except ValueError:
        return name
    if not isinstance(ip, ipaddress.IPv6Address):
        return name
    return f"[{ip.compressed}]"


def allowed_hosts(host: str | None) -> frozenset[str]:
    """Return the host names the server answers to.

    Parameters
    ----------
    host : str | None
        The configured --host (the bind address); None or a wildcard adds
        nothing to the loopback names. An IPv6 address is bracketed and
        compressed, as a Host header carries it.

    Returns
    -------
    frozenset[str]
        Lowercase names, without ports.
    """
    if host is None or host in _WILDCARDS:
        return LOOPBACK_HOSTS
    return LOOPBACK_HOSTS | {_bracket_v6(host.lower())}


def host_allowed(header: str, allowed: frozenset[str]) -> bool:
    """Say whether a Host header names one of ``allowed``.

    Parameters
    ----------
    header : str
        The raw Host header; empty when the request sent none.
    allowed : frozenset[str]
        The names from ``allowed_hosts``.

    Returns
    -------
    bool
        True when the header is well formed and its name, ignoring case,
        port and the spelling of an IPv6 address, is in ``allowed``; False
        otherwise, including a missing header.
    """
    m = _HOST.fullmatch(header.lower())
    if m is None:
        return False
    name = m.group(1)
    return (_bracket_v6(name) if name.startswith("[") else name) in allowed
