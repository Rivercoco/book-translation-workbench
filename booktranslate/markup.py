from __future__ import annotations

import re
from xml.sax.saxutils import escape, unescape


_PLACEHOLDER = re.compile(r"(</?x[0-9]+/?>)")


def placeholders(text: str) -> list[str]:
    return _PLACEHOLDER.findall(text)


def _structure(text: str) -> dict[str, tuple[str, bool]]:
    """Capture each unique tag's parent and shape, while validating balanced nesting."""
    stack: list[str] = []
    structure: dict[str, tuple[str, bool]] = {}
    for marker in placeholders(text):
        if marker.startswith("</"):
            if marker.endswith("/>") or not stack or stack.pop() != marker[2:-1]:
                raise ValueError("crossed or unexpected inline closing tag")
            continue
        closed = marker.endswith("/>")
        name = marker[1:-2] if closed else marker[1:-1]
        if name in structure:
            raise ValueError("duplicate inline tag")
        structure[name] = (stack[-1] if stack else "", closed)
        if not closed:
            stack.append(name)
    if stack:
        raise ValueError("unclosed inline tag")
    return structure


def placeholder_ok(source: str, target: str) -> bool:
    try:
        return _structure(source) == _structure(target)
    except ValueError:
        return False


def xml_fragment(text: str) -> str:
    """Pass through only placeholder tokens, and treat all other model output as text."""
    _structure(text)
    pieces = _PLACEHOLDER.split(text)
    # Source fragments already contain XML escapes. Normalize those escapes once,
    # then escape free-form model text such as a bare ampersand or comparison sign.
    return "".join(part if index % 2 else escape(unescape(part)) for index, part in enumerate(pieces))


def visible_text(text: str) -> str:
    return unescape(_PLACEHOLDER.sub("", text))


def insert_visible_suffix(text: str, anchor: str, suffix: str) -> str:
    """Add a suffix after a visible term, even if placeholders split that term."""
    start = visible_text(text).find(anchor)
    if start < 0:
        # Quality checks report a missing anchor with the paragraph ID.
        return text
    end = start + len(anchor)
    # Preserve both the raw text and the placeholder tree. XML escapes count
    # as one visible character, while tags have no visible width.
    tokens = re.finditer(r"</?x[0-9]+/?>|&(?:amp|lt|gt);|[\s\S]", text)
    visible = 0
    for token in tokens:
        if not _PLACEHOLDER.fullmatch(token.group()):
            visible += 1
        if visible == end:
            offset = token.end()
            # Keep the suffix outside any tags closed immediately after the name.
            closing = re.match(r"(?:</x[0-9]+>)*", text[offset:])
            offset += closing.end()
            return text[:offset] + suffix + text[offset:]
    return text
