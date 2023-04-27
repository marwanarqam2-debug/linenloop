"""Theme document preview: header/footer in document conventions.

Split from :mod:`linenloop.tenancy_themes` at the rendering seam:
the registry validates and assigns themes; this module renders what
a customer would see, in the plain-text and escaped-HTML shapes the
existing document renderers use.
"""

from __future__ import annotations

import html
from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.tenancy_themes import contrast_ratio, get_theme, tenant_theme


def render_theme_preview(
    db: Database,
    theme_code: str | None = None,
    tenant_code: str | None = None,
    title: str = "Invoice INV-1",
) -> dict[str, Any]:
    """Header/footer preview in text and HTML document conventions.

    Exactly one of ``theme_code``/``tenant_code`` names the theme; a
    tenant without an assigned theme previews the default branding so
    the fallback is visible before it reaches a customer.
    """
    if bool(theme_code) == bool(tenant_code):
        raise ValidationError("name exactly one of a theme or a tenant to preview")
    if tenant_code:
        theme = tenant_theme(db, tenant_code)
    else:
        theme = {**dict(get_theme(db, str(theme_code))), "source": "assigned"}
    title = v.require_text(title, "title", 120)
    logo = str(theme["logo_text"]) or str(theme["name"])
    header = str(theme["header_text"])
    footer = str(theme["footer_text"])
    text_lines = [logo]
    if header:
        text_lines.append(header)
    text_lines.extend(["", title, "=" * len(title), "", "Lines:", "  Sample line  1 x 1.85"])
    if footer:
        text_lines.extend(["", footer])
    style = (
        f"font-family:{theme['font_family']};background:{theme['background_colour']};"
        f"color:{theme['text_colour']}"
    )
    html_parts = [
        f'<div style="{html.escape(style, quote=True)}">',
        f'<p style="color:{theme["primary_colour"]}"><strong>{html.escape(logo)}</strong></p>',
    ]
    if header:
        html_parts.append(f"<p>{html.escape(header)}</p>")
    html_parts.append(f"<h1>{html.escape(title)}</h1>")
    if footer:
        html_parts.append(f'<p style="color:{theme["accent_colour"]}">{html.escape(footer)}</p>')
    html_parts.append("</div>")
    return {
        "theme_code": theme["code"],
        "theme_name": theme["name"],
        "source": theme["source"],
        "tenant_code": tenant_code or "",
        "title": title,
        "logo_text": logo,
        "header_text": header,
        "footer_text": footer,
        "text_contrast": contrast_ratio(str(theme["text_colour"]), str(theme["background_colour"])),
        "primary_contrast": contrast_ratio(
            str(theme["primary_colour"]), str(theme["background_colour"])
        ),
        "text_preview": "\n".join(text_lines) + "\n",
        "html_preview": "\n".join(html_parts) + "\n",
    }
