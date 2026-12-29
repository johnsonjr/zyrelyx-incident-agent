"""HTML builder that escapes by default: only its own output is trusted."""
from __future__ import annotations

import html

_VOID = {"input", "link", "meta", "br"}


class Safe(str):
    """Markup already built by this module."""


def join(*children) -> Safe:
    parts = []
    for child in children:
        if child is None:
            continue
        if isinstance(child, (list, tuple)):
            parts.append(join(*child))
        else:
            parts.append(child if isinstance(child, Safe) else html.escape(str(child), quote=True))
    return Safe("".join(parts))


def el(tag: str, *children, **attrs) -> Safe:
    """el("a", "text", class_="x", href="/") -> <a class="x" href="/">text</a>.
    True gives a bare attribute; None and False leave it out."""
    rendered = []
    for name, value in attrs.items():
        if value is None or value is False:
            continue
        name = name.rstrip("_").replace("_", "-")
        rendered.append(f" {name}" if value is True
                        else f' {name}="{html.escape(str(value), quote=True)}"')
    opening = f"<{tag}{''.join(rendered)}>"
    return Safe(opening if tag in _VOID else f"{opening}{join(*children)}</{tag}>")
