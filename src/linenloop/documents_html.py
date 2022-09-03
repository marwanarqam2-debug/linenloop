"""HTML rendering of customer documents.

Every interpolated value passes through :func:`html.escape`: customer
names, addresses and line descriptions are operator-entered text, and
a document that renders them raw is a stored-XSS gift to whoever opens
it in a browser or mail client. The markup is deliberately plain --
one table, no scripts, no external assets -- so it survives email
clients and print stylesheets alike.
"""

from __future__ import annotations

import html
from typing import Any

from linenloop.money import format_cents

_STYLE = (
    "body{font-family:sans-serif;margin:2em;color:#222}"
    "table{border-collapse:collapse;margin:1em 0}"
    "th,td{border:1px solid #999;padding:0.3em 0.8em;text-align:left}"
    "td.amount,th.amount{text-align:right}"
    ".totals{font-weight:bold}"
)


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _money(cents: int) -> str:
    return _esc(format_cents(cents))


def render_html(document: dict[str, Any]) -> str:
    customer = document["customer"]
    parts: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{_esc(document['title'])}</title>",
        f"<style>{_STYLE}</style>",
        "</head>",
        "<body>",
        f"<h1>{_esc(document['title'])}</h1>",
        f"<p>Customer: {_esc(customer['name'])} ({_esc(customer['code'])})</p>",
    ]
    if customer.get("address"):
        parts.append(f"<p>Address: {_esc(customer['address'])}</p>")
    if customer.get("email"):
        parts.append(f"<p>Email: {_esc(customer['email'])}</p>")
    parts.append("<dl>")
    for key, value in document["meta"].items():
        if value != "":
            label = key.replace("_", " ").title()
            parts.append(f"<dt>{_esc(label)}</dt><dd>{_esc(value)}</dd>")
    parts.append("</dl>")
    parts.append(_lines_table(document))
    parts.append('<table class="totals">')
    for key, value in document["totals"].items():
        label = key.removesuffix("_cents").replace("_", " ").title()
        shown = _money(int(value)) if key.endswith("_cents") else _esc(value)
        parts.append(f'<tr><td>{_esc(label)}</td><td class="amount">{shown}</td></tr>')
    parts.append("</table>")
    parts.append("</body>")
    parts.append("</html>")
    return "\n".join(parts) + "\n"


def _lines_table(document: dict[str, Any]) -> str:
    kind = document["kind"]
    if kind == "invoice":
        header = (
            '<tr><th>Item</th><th>Description</th><th class="amount">Quantity</th>'
            '<th class="amount">Unit</th><th class="amount">Amount</th></tr>'
        )
        rows = [
            "<tr>"
            f"<td>{_esc(line['item_code'])}</td>"
            f"<td>{_esc(line['description'])}</td>"
            f'<td class="amount">{_esc(line["quantity"])}</td>'
            f'<td class="amount">{_money(line["unit_cents"])}</td>'
            f'<td class="amount">{_money(line["amount_cents"])}</td>'
            "</tr>"
            for line in document["lines"]
        ]
    elif kind == "statement":
        header = '<tr><th>Description</th><th class="amount">Amount</th></tr>'
        rows = [
            "<tr>"
            f"<td>{_esc(line['description'])}</td>"
            f'<td class="amount">{_money(line["amount_cents"])}</td>'
            "</tr>"
            for line in document["lines"]
        ]
    else:
        header = (
            '<tr><th>Kind</th><th>Item</th><th class="amount">Planned</th>'
            '<th class="amount">Actual</th><th class="amount">Damaged</th></tr>'
        )
        rows = []
        for line in document["lines"]:
            actual = "-" if line["quantity_actual"] is None else line["quantity_actual"]
            rows.append(
                "<tr>"
                f"<td>{_esc(line['kind'])}</td>"
                f"<td>{_esc(line['item_code'])}</td>"
                f'<td class="amount">{_esc(line["quantity_planned"])}</td>'
                f'<td class="amount">{_esc(actual)}</td>'
                f'<td class="amount">{_esc(line["quantity_damaged"])}</td>'
                "</tr>"
            )
    return "\n".join(["<table>", header, *rows, "</table>"])
