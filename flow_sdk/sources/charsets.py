"""Text decoding for mail: a declared charset label to the text it names, the way a browser reads it.

Python's codecs cover almost every encoding mail uses; what fails is the LABEL. Senders write names
Python does not know (Hebrew's ``iso-8859-8-i``, ``x-mac-cyrillic``, ``windows-949``) and the email
package then swaps every byte for U+FFFD. So labels resolve through the WHATWG Encoding Standard
(https://encoding.spec.whatwg.org/#names-and-labels): the labels Python lacks, and the cases where
the web decodes with a superset (``iso-8859-1`` → ``windows-1252``, ``gb2312`` → ``gbk``), so a
message reads here as it reads in a browser. A label still unknown, or one the bytes contradict,
falls back to detecting the charset from the bytes; ``U+FFFD`` is left only for bytes that no
encoding explains.
"""
from __future__ import annotations

import codecs
import re
from email.header import decode_header
from email.message import Message
from typing import Optional

# WHATWG label → Python codec, for every label Python lacks or decodes differently from the web.
_WHATWG: dict[str, str] = {
    **dict.fromkeys(("iso-8859-8-i", "iso-8859-8-e", "csiso88598i", "csiso88598e", "logical", "visual"), "iso8859_8"),
    **dict.fromkeys(("iso-8859-6-i", "iso-8859-6-e", "csiso88596i", "csiso88596e"), "iso8859_6"),
    **dict.fromkeys(("x-mac-cyrillic", "x-mac-ukrainian"), "mac_cyrillic"),
    **dict.fromkeys(("x-mac-roman", "mac", "csmacintosh"), "mac_roman"),
    **dict.fromkeys(("unicode-1-1-utf-8", "unicode11utf8", "unicode20utf8", "x-unicode20utf8"), "utf_8"),
    **dict.fromkeys(("us-ascii", "ascii", "ansi_x3.4-1968", "iso-8859-1", "iso8859-1", "latin1", "l1", "cp819", "x-cp1252"), "cp1252"),
    **dict.fromkeys(("iso-8859-9", "iso8859-9", "latin5", "l5", "x-cp1254"), "cp1254"),
    **dict.fromkeys(("tis-620", "iso-8859-11", "windows-874", "dos-874"), "cp874"),
    **dict.fromkeys(("gb2312", "gb_2312", "gb_2312-80", "chinese", "csgb2312", "csiso58gb231280", "iso-ir-58", "x-gbk"), "gbk"),
    **dict.fromkeys(
        ("euc-kr", "cseuckr", "csksc56011987", "iso-ir-149", "korean", "ks_c_5601-1987", "ks_c_5601-1989", "ksc5601", "ksc_5601", "windows-949"),
        "cp949",
    ),
    **dict.fromkeys(("shift_jis", "shift-jis", "sjis", "x-sjis", "ms_kanji", "ms932", "csshiftjis", "windows-31j"), "cp932"),
    **dict.fromkeys(("x-euc-jp", "cseucpkdfmtjapanese"), "euc_jp"),
    **{f"x-cp125{n}": f"cp125{n}" for n in range(9)},
}


def codec_for(label: Optional[str]) -> Optional[str]:
    """The Python codec a charset label names, or None when nothing knows the label."""
    name = (label or "").strip().strip("\"'").lower()
    if not name:
        return None
    try:
        return codecs.lookup(_WHATWG.get(name, name)).name
    except LookupError:
        return None


def decode_text(data: bytes, label: Optional[str] = None) -> str:
    """``data`` as text: its declared charset when that decodes it cleanly, else what the bytes are."""
    codec = codec_for(label)
    for candidate in dict.fromkeys(filter(None, (codec, "utf-8"))):
        try:
            return data.decode(candidate)
        except UnicodeDecodeError:
            continue
    from charset_normalizer import from_bytes

    best = from_bytes(data).best()
    if best is not None:
        return str(best)
    return data.decode(codec or "utf-8", errors="replace")


def header_text(message: Message, name: str) -> str:
    """Header ``name`` decoded: each RFC 2047 encoded word by its own charset, raw 8-bit by detection."""
    name = name.lower()
    raw = next((value for key, value in message.raw_items() if key.lower() == name), None)
    if raw is None:
        return ""
    raw = re.sub(r"\r?\n(?=[ \t])", "", str(raw))
    parts = []
    for chunk, label in decode_header(raw):
        if isinstance(chunk, str):  # no encoded word: plain ASCII, or 8-bit bytes the parser kept as surrogates
            chunk = chunk.encode("ascii", "surrogateescape")
        parts.append(decode_text(chunk, label))
    return "".join(parts).strip()


def body_text(part: Message) -> str:
    """A text part's content, decoded by ``decode_text``."""
    payload = part.get_payload(decode=True)
    return decode_text(payload, part.get_content_charset()) if isinstance(payload, bytes) else ""
