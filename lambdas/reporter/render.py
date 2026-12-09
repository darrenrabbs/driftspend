"""The weekly email: subject, preheader, HTML and plain text from a Report. Pure."""
import datetime as dt
import html
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import List, Optional

from report import MOVER_THRESHOLD, Line, Report, cents

SHORT_NAMES = {
    "Amazon Elastic Compute Cloud - Compute": "EC2 compute",
    "EC2 - Other": "EC2 other",
    "Amazon Relational Database Service": "RDS",
    "AmazonCloudWatch": "CloudWatch",
    "Amazon Simple Storage Service": "S3",
    "AWS Lambda": "Lambda",
    "Amazon DynamoDB": "DynamoDB",
    "Amazon Virtual Private Cloud": "VPC",
    "Amazon Elastic Load Balancing": "Load balancing",
    "Amazon Route 53": "Route 53",
    "Amazon CloudFront": "CloudFront",
    "Amazon API Gateway": "API Gateway",
    "Amazon Simple Email Service": "SES",
    "Amazon Simple Notification Service": "SNS",
    "Amazon Simple Queue Service": "SQS",
    "AWS Key Management Service": "KMS",
    "AWS Secrets Manager": "Secrets Manager",
    "Amazon EC2 Container Registry (ECR)": "ECR",
    "Amazon Elastic Container Service": "ECS",
    "Amazon Elastic Container Service for Kubernetes": "EKS",
    "AWS Cost Explorer": "Cost Explorer",
}

INK, MUTED, LINE, BG = "#0f172a", "#64748b", "#e2e8f0", "#eef2f6"
DARK, LIGHT = "#334155", "#cbd5e1"
UP, DOWN = "#b42318", "#067647"
UP_BG, DOWN_BG = "#fef3f2", "#ecfdf3"
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
MONO = "ui-monospace,Menlo,Consolas,monospace"
BAR_HEIGHT = 64
TABLE = 'role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'
EMPTY = "font-size:0;line-height:0"


@dataclass(frozen=True)
class Email:
    subject: str
    preheader: str
    html: str
    text: str


def e(value) -> str:
    return html.escape(str(value), quote=True)


def short_name(service: str) -> str:
    return SHORT_NAMES.get(service, service)


def region_name(region: str) -> str:
    return "no region" if region == "NoRegion" else region


def money(amount: Decimal) -> str:
    rounded = cents(amount)
    return f"{'−' if rounded < 0 else ''}${abs(rounded):,.2f}"


def whole_dollars(amount: Decimal) -> str:
    dollars = amount.quantize(Decimal("1"), ROUND_HALF_UP)
    return f"{'−' if dollars < 0 else ''}${abs(dollars):,}"


def signed(amount: Decimal) -> str:
    return money(amount) if amount < 0 else f"+{money(amount)}"


def percent(change: Decimal, base: Decimal) -> Optional[str]:
    if not base:
        return None
    value = int((change / base * 100).quantize(Decimal("1"), ROUND_HALF_UP))
    return f"{'−' if value < 0 else '+'}{abs(value)}%"


def dates(start: dt.date, end: dt.date) -> str:
    return f"{start.day} {start:%b} – {end.day} {end:%b}"


def direction(change: Decimal, base: Decimal) -> str:
    if not cents(change):
        return "unchanged"
    pct = percent(change, base)
    size = pct.lstrip("+−") if pct and pct.lstrip("+−") != "0%" else money(abs(change))
    return f"{'up' if change > 0 else 'down'} {size}"


def change_span(change: Decimal, base: Optional[Decimal] = None, size: int = 12) -> str:
    if not cents(change):
        return f'<span style="color:{MUTED};font-size:{size}px;white-space:nowrap">no change</span>'
    pct = percent(change, base) if base is not None else None
    arrow, color = ("▲", UP) if change > 0 else ("▼", DOWN)
    label = f"{arrow} {signed(change)}" + (f" ({pct})" if pct else "")
    return f'<span style="color:{color};font-size:{size}px;white-space:nowrap">{e(label)}</span>'


def share_bar(amount: Decimal, total: Decimal) -> str:
    width = min(100, max(3, round(amount / total * 100))) if total > 0 and amount > 0 else 0
    return (f'<table {TABLE}><tr><td width="{width}%" height="6" '
            f'style="background:{DARK};border-radius:3px;{EMPTY}">'
            f'&nbsp;</td><td width="{100 - width}%" height="6" style="{EMPTY}">&nbsp;</td></tr></table>')


def card(title: str, body: str, padding: str = "20px 24px") -> str:
    heading = f'<div style="font-size:14px;font-weight:600;color:{INK};margin:0 0 12px">{title}</div>' if title else ""
    return (f'<tr><td style="padding:0 0 12px"><table {TABLE} style="background:#ffffff;border:1px solid {LINE};'
            f'border-radius:12px"><tr><td style="padding:{padding}">{heading}{body}</td></tr></table></td></tr>')


def chart(report: Report) -> str:
    peak = max((amount for _, amount in report.daily), default=Decimal("0"))
    bars, labels = [], []
    for i, (day, amount) in enumerate(report.daily):
        this_week = i >= 7
        gap = ' style="padding-left:10px"' if i == 7 else ""
        height = max(1, round(amount / peak * BAR_HEIGHT)) if peak > 0 and amount > 0 else 1
        color = DARK if this_week else LIGHT
        bars.append(
            f'<td valign="bottom" align="center" width="7%"{gap}><table role="presentation" cellpadding="0" '
            f'cellspacing="0" border="0" width="70%"><tr><td height="{height}" '
            f'style="background:{color};border-radius:2px 2px 0 0;{EMPTY}">&nbsp;</td>'
            f'</tr></table></td>')
        labels.append(f'<td align="center" style="font-size:10px;color:{MUTED};padding-top:4px'
                      f'{";padding-left:10px" if i == 7 else ""}">{e(f"{day:%a}"[0])}</td>')
    return (f'<table {TABLE}><tr style="height:{BAR_HEIGHT + 4}px">{"".join(bars)}</tr>'
            f'<tr>{"".join(labels)}</tr></table>'
            f'<table {TABLE} style="margin-top:6px"><tr><td style="font-size:11px;color:{MUTED}"><span style="color:'
            f'{LIGHT}">■</span> previous week &nbsp; <span style="color:{DARK}">■</span> this week</td></tr>'
            f'</table>')


def headline(report: Report) -> str:
    month = f"{report.end:%B}"
    return card("", (
        f'<div style="font-size:13px;color:{MUTED}">AWS spend, {e(dates(report.start, report.end))} '
        f'{report.end.year}</div>'
        f'<div style="font-size:34px;font-weight:700;color:{INK};letter-spacing:-0.5px;margin:4px 0 2px">'
        f'{e(money(report.total))}</div>'
        f'<div style="margin-bottom:16px">{change_span(report.change, report.previous_total, 14)} '
        f'<span style="color:{MUTED};font-size:13px">vs previous week ({e(money(report.previous_total))})</span></div>'
        f'{chart(report)}'
        f'<table {TABLE} style="margin-top:18px;border-top:1px solid {LINE}"><tr>'
        f'<td width="50%" style="padding-top:14px"><div style="font-size:12px;color:{MUTED}">{e(month)} to date</div>'
        f'<div style="font-size:18px;font-weight:600;color:{INK}">{e(money(report.month_to_date))}</div></td>'
        f'<td width="50%" style="padding-top:14px"><div style="font-size:12px;color:{MUTED}">{e(month)} if this week '
        f'continues</div><div style="font-size:18px;font-weight:600;color:{INK}">'
        f'≈ {e(whole_dollars(report.month_if_week_continues))}</div></td>'
        f'</tr></table>'), padding="24px 24px 20px")


def what_changed(movers: List[Line]) -> str:
    title = (f'What changed<span style="color:{MUTED};font-weight:400"> · services that moved by '
             f'{e(money(MOVER_THRESHOLD))} or more</span>')
    if not movers:
        return card(title, f'<div style="font-size:13px;color:{MUTED}">No service moved by '
                           f'{e(money(MOVER_THRESHOLD))} or more.</div>')
    rows = "".join(
        f'<tr><td style="padding:10px 12px;background:{UP_BG if m.change > 0 else DOWN_BG};'
        f'border-radius:8px"><span style="font-size:14px;font-weight:600;color:{INK}">{e(short_name(m.name))}</span> '
        f'&nbsp;{change_span(m.change, m.last_week, 13)}<div style="font-size:12px;color:{MUTED};margin-top:2px">'
        f'{e(money(m.last_week))} → {e(money(m.this_week))} this week</div></td></tr>'
        f'<tr><td height="8" style="{EMPTY}">&nbsp;</td></tr>'
        for m in movers)
    return card(title, f'<table {TABLE}>{rows}</table>')


def services(report: Report) -> str:
    cell = f"padding:9px 0 9px 12px;border-top:1px solid {LINE}"
    rows = "".join(
        f'<tr><td style="padding:9px 0;border-top:1px solid {LINE}">'
        f'<div style="font-size:14px;color:{INK}">'
        f'{e(short_name(s.name))}</div><div style="padding-top:5px;width:100%">{share_bar(s.this_week, report.total)}'
        f'</div></td><td align="right" valign="top" style="{cell};font-size:14px;color:{INK};'
        f'white-space:nowrap">{e(money(s.this_week))}</td><td align="right" valign="top" style="{cell};'
        f'white-space:nowrap">{change_span(s.change)}</td></tr>'
        for s in report.services)
    if report.other:
        rows += (f'<tr><td style="padding:9px 0;border-top:1px solid {LINE};font-size:14px;'
                 f'color:{MUTED}">{e(other_label(report))}</td><td align="right" style="{cell};'
                 f'font-size:14px;color:{MUTED}">{e(money(report.other.this_week))}</td><td align="right" '
                 f'style="{cell}">{change_span(report.other.change)}</td></tr>')
    title = (f'Top services<span style="color:{MUTED};font-weight:400"> · {e(report.services_with_spend)} with '
             f'spend</span>')
    return card(title, f'<table {TABLE}>{rows}</table>')


def regions(report: Report) -> str:
    rows = "".join(
        f'<tr><td width="34%" style="padding:7px 0;font-size:13px;color:{INK};font-family:{MONO}">'
        f'{e(region_name(name))}</td><td style="padding:7px 12px">{share_bar(amount, report.total)}</td>'
        f'<td align="right" width="22%" style="padding:7px 0;font-size:13px;color:{INK};'
        f'white-space:nowrap">{e(money(amount))}</td></tr>'
        for name, amount in report.regions)
    return card("By region", f'<table {TABLE}>{rows}</table>')


def other_label(report: Report) -> str:
    if report.other_count == 0:
        return "Other services"
    return f"{report.other_count} other service{'' if report.other_count == 1 else 's'}"


def text_change(change: Decimal) -> str:
    return signed(change) if cents(change) else "no change"


def footer_lines(report: Report) -> List[str]:
    lines = [f"{report.days_collected} of 7 days collected. Unblended cost in {report.currency}, before credits "
             "and refunds."
             + (" Cost Explorer may still revise the last few days." if report.estimated else "")]
    if report.driftspend_cost is not None:
        lines.append(f"DriftSpend itself cost {money(report.driftspend_cost)} in Cost Explorer calls this week.")
    return lines


def text(report: Report, subject: str) -> str:
    pct = percent(report.change, report.previous_total)
    out = [
        subject,
        "",
        f"Total: {money(report.total)} ({signed(report.change)}{f', {pct}' if pct else ''} vs previous week, "
        f"{money(report.previous_total)})",
        f"{report.end:%B} to date: {money(report.month_to_date)}",
        f"{report.end:%B} if this week continues: about {whole_dollars(report.month_if_week_continues)} (estimate)",
        "",
        f"What changed (services that moved by {money(MOVER_THRESHOLD)} or more):",
    ]
    out += [f"- {short_name(m.name)}: {money(m.last_week)} -> {money(m.this_week)} ({text_change(m.change)})"
            for m in report.movers] or [f"- No service moved by {money(MOVER_THRESHOLD)} or more."]
    out += ["", f"Top services ({report.services_with_spend} with spend):"]
    out += [f"- {short_name(s.name)}: {money(s.this_week)} ({text_change(s.change)})" for s in report.services]
    if report.other:
        out.append(f"- {other_label(report)}: {money(report.other.this_week)} ({text_change(report.other.change)})")
    out += ["", "By region:"] + [f"- {region_name(name)}: {money(amount)}" for name, amount in report.regions]
    return "\n".join(out + [""] + footer_lines(report)) + "\n"


def render(report: Report) -> Email:
    period = dates(report.start, report.end)
    subject = f"AWS spend {period}: {money(report.total)}, {direction(report.change, report.previous_total)}"
    preheader = f"{money(report.total)} this week, {direction(report.change, report.previous_total)}"
    if report.movers:
        top = report.movers[0]
        preheader += f" · {short_name(top.name)} {signed(top.change)}"
    footer = "<br>".join(e(line) for line in footer_lines(report))
    body = (
        f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">'
        f'<title>DriftSpend: {e(period)} {report.end.year}</title></head>'
        f'<body style="margin:0;padding:0;background:{BG}">'
        f'<div style="display:none;max-height:0;overflow:hidden;opacity:0">{e(preheader)}{"&zwnj;&nbsp;" * 40}</div>'
        f'<table {TABLE} style="background:{BG}"><tr><td align="center" style="padding:24px 12px;font-family:{FONT}">'
        f'<table {TABLE} style="max-width:560px">'
        f'<tr><td style="padding:0 4px 14px"><span style="font-size:15px;font-weight:700;color:{INK}">DriftSpend</span>'
        f'<span style="font-size:13px;color:{MUTED}"> · weekly AWS cost</span></td></tr>'
        f'{headline(report)}{what_changed(report.movers)}{services(report)}{regions(report)}'
        f'<tr><td><div style="font-size:12px;line-height:18px;color:{MUTED};padding:4px 24px 0">'
        f'{footer}</div></td></tr>'
        f'</table></td></tr></table></body></html>\n'
    )
    return Email(subject=subject, preheader=preheader, html=body, text=text(report, subject))
