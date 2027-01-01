from __future__ import annotations

import tiktoken


def sync_count_tokens(texts: str | list[str]) -> int:
    """Total tokens across one string or many, using the cl100k_base encoding.

    A single string takes ``encode`` rather than ``encode_batch``. ``encode_batch`` dispatches
    to a thread pool, which costs ~86 µs against ~22 µs for a hundred-token string — worth
    nothing on one call and most of the runtime for a caller measuring a document paragraph by
    paragraph. ``get_encoding`` memoizes, so the lookup itself is a dict hit.
    """
    encoder = tiktoken.get_encoding("cl100k_base")
    if isinstance(texts, str):
        return len(encoder.encode(texts))
    return sum(len(enc) for enc in encoder.encode_batch(texts))


def strip_lone_surrogates(text: str) -> str:
    """``text`` with each lone UTF-16 surrogate (half an emoji, e.g. ``"\\ud83d"`` from text cut in a
    JavaScript payload) replaced by U+FFFD, so it can be encoded as UTF-8. A whole emoji is kept, and so is
    a surrogate PAIR that arrived as two code points (it is joined back into one)."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
