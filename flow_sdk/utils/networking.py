_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_loopback(host: str | None) -> bool:
    """Whether ``host`` is this machine."""
    return (host or "").strip("[]") in _LOOPBACK_HOSTS
