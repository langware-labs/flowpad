"""How many times something a read could show may have changed, in this process.

The database counts every write transaction that ends (``drivers/sqlite/connection.py``), the server everything it
tells a page (``server/middleware/shared_read_middleware.py``). The number means nothing by itself: a reader keeps
it and compares it later -- the same number, nothing changed in between.
"""

_count = 0


def note_change() -> None:
    global _count
    _count += 1


def change_count() -> int:
    return _count


__all__ = ["change_count", "note_change"]
