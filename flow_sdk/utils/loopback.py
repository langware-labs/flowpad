"""Whether a host is this machine. Standard library only: the hook path and every ``flow`` start import it."""

#: ``::ffff:127.0.0.1`` is how a dual-stack socket reports an IPv4 loopback peer.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "::ffff:127.0.0.1"})
#: A page served on this machine, on any port, as its browser names it; a regex for the whole ``Origin`` header.
LOOPBACK_ORIGIN = r"https?://(localhost|127\.0\.0\.1)(:\d{1,5})?"


def is_loopback(host: str | None) -> bool:
    """Whether ``host`` is this machine."""
    return (host or "").strip("[]") in _LOOPBACK_HOSTS
