import datetime as dt
import re
from decimal import ROUND_HALF_UP, Decimal
from html.parser import HTMLParser

import pytest

import handler
import render
import report

START, END = dt.date(2026, 11, 30), dt.date(2026, 12, 6)
THIS = [START + dt.timedelta(days=i) for i in range(7)]
LAST = [d - dt.timedelta(days=7) for d in THIS]
# service: (region, previous week, this week). Each week is spread over 7 days, so the rows are unrounded.
WEEKS = {
    "Amazon Elastic Compute Cloud - Compute": ("eu-west-1", "21.20", "23.95"),
    "Amazon Relational Database Service": ("eu-west-1", "13.55", "14.36"),
    "AmazonCloudWatch": ("us-east-1", "2.88", "4.49"),
    "Amazon Simple Storage Service": ("us-east-1", "4.02", "4.20"),
    "AWS Lambda": ("eu-west-1", "1.83", "1.69"),
    "Amazon DynamoDB": ("eu-west-1", "0.91", "1.05"),
    "AWS Cost Explorer": ("global", "0.14", "0.20"),
    "Tax": ("NoRegion", "0.50", "0.56"),
    "Amazon Route 53": ("global", "0.30", "0"),
}


def rows(weeks=WEEKS, empty=()):
    out = {d: [] for d in LAST + THIS}
    for service, (region, *amounts) in weeks.items():
        for days, weekly in zip((LAST, THIS), amounts):
            for d in days:
                if d not in empty and Decimal(weekly):
                    out[d].append({"service": service, "region": region, "amount": Decimal(weekly) / 7,
                                   "currency": "USD", "estimated": d > END - dt.timedelta(days=2)})
    return out


def total(r, days):
    return sum((x["amount"] for d in days for x in r[d]), Decimal("0"))


def usd(amount):
    return f"${amount.quantize(Decimal('0.01'), ROUND_HALF_UP):,}"


def email(r=None, top_n=5):
    return render.render(report.build(rows() if r is None else r, START, END, top_n))


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent, self.kids = tag, dict(attrs), parent, []
        if parent:
            parent.kids.append(self)

    def text(self):
        return "".join(k if isinstance(k, str) else k.text() for k in self.kids)

    def find(self, tag):
        return [k for k in self.kids if isinstance(k, Node) and k.tag == tag]

    def walk(self):
        for k in self.kids:
            if isinstance(k, Node):
                yield k
                yield from k.walk()


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.root = self.at = Node("root", {}, None)
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.at)
        if tag not in ("meta", "br"):
            self.at = node

    def handle_endtag(self, tag):
        self.at = self.at.parent

    def handle_data(self, data):
        self.at.kids.append(data)

    def section(self, heading):
        """The card whose first line starts with heading."""
        return next(n for n in self.root.walk()
                    if n.tag == "td" and n.find("div") and n.find("div")[0].text().startswith(heading))

    def rows(self, heading):
        table = self.section(heading).find("table")[0]
        return [[" ".join(c.text().split()) for c in tr.find("td")] for tr in table.find("tr")]


def dollars(text):
    sign, amount = re.search(r"(−?)\$([\d,]+\.\d\d)", text).groups()
    return Decimal(amount.replace(",", "")) * (-1 if sign else 1)


def test_the_headline_is_the_sum_of_the_rows():
    page = Page(email().html)
    assert page.section("AWS spend,").find("div")[1].text() == usd(total(rows(), THIS))


def test_top_services_plus_other_services_and_the_regions_each_add_up_to_the_headline():
    page = Page(email().html)
    services, regions = page.rows("Top services"), page.rows("By region")
    assert [r[0] for r in services] == ["EC2 compute", "RDS", "CloudWatch", "S3", "Lambda", "3 other services"]
    assert [r[0] for r in regions] == ["eu-west-1", "us-east-1", "no region", "global"]
    tiny = Page(email(rows({s: (s, "0", "0.028") for s in "ABC"})).html)  # each $0.028 alone rounds up to $0.03
    for page in (page, tiny):
        headline = dollars(page.section("AWS spend,").text())
        assert sum(dollars(r[1]) for r in page.rows("Top services")) == headline
        assert sum(dollars(r[2]) for r in page.rows("By region")) == headline


def test_movers_are_the_largest_changes_of_50_cents_or_more():
    weeks = {"Exactly": ("r", "1.00", "1.50"), "Almost": ("r", "1.00", "1.49"), "Falls": ("r", "2.00", "1.25"),
             "Most": ("r", "0", "9"), "Gone": ("r", "3", "0")}
    movers = [r[0] for r in Page(email(rows(weeks)).html).rows("What changed") if r[0]]
    assert [re.split(" [▲▼]", m)[0] for m in movers] == ["Most", "Gone", "Falls"]
    assert "▲ +$9.00" in movers[0] and "▼ −$3.00 (−100%)" in movers[1]
    del weeks["Most"], weeks["Gone"]
    movers = [r[0] for r in Page(email(rows(weeks)).html).rows("What changed") if r[0]]
    assert [re.split(" [▲▼]", m)[0] for m in movers] == ["Falls", "Exactly"]
    assert "▼ −$0.75 (−38%)$2.00 → $1.25 this week" in movers[0]


def test_a_week_without_movers_says_so():
    still = {s: (region, this, this) for s, (region, _, this) in WEEKS.items()}
    assert "No service moved by $0.50 or more." in Page(email(rows(still)).html).section("What changed").text()


def test_a_week_with_two_days_missing_says_5_of_7_and_averages_the_days_collected():
    r = rows(empty=(THIS[2], THIS[4]))
    message = email(r)
    assert "5 of 7 days collected." in Page(message.html).root.text() and "5 of 7 days collected." in message.text
    month_to_date = total(r, THIS[1:]).quantize(Decimal("0.01"), ROUND_HALF_UP)
    assert report.build(r, START, END, 5).month_if_week_continues == month_to_date + total(r, THIS) / 5 * 25


def test_month_to_date_and_the_estimate():
    r = rows()
    month_to_date = total(r, THIS[1:])
    estimate = month_to_date.quantize(Decimal("0.01"), ROUND_HALF_UP) + total(r, THIS) / 7 * 25
    figures = Page(email(r).html).section("AWS spend,").find("table")[-1].text()
    assert f"December to date{usd(month_to_date)}" in figures
    assert f"December if this week continues≈ ${estimate.quantize(Decimal('1'), ROUND_HALF_UP)}" in figures


@pytest.mark.parametrize("today, week_ending, week", [
    ("2026-12-14", None, ("2026-12-07", "2026-12-13", "2026-11-30")),
    ("2026-12-10", None, ("2026-11-30", "2026-12-06", "2026-11-23")),
    ("2026-12-13", None, ("2026-11-30", "2026-12-06", "2026-11-23")),
    ("2026-12-28", "2026-12-27", ("2026-12-21", "2026-12-27", "2026-12-01")),
    ("2026-12-14", "2026-12-07", "not a Sunday"),
    ("2026-12-08", "2026-12-13", "isn't over yet"),
])
def test_the_week(today, week_ending, week):
    if isinstance(week, str):
        with pytest.raises(ValueError, match=week):
            report.week(dt.date.fromisoformat(today), week_ending)
    else:
        start, end = report.week(dt.date.fromisoformat(today), week_ending)
        read = report.days_to_read(start, end)
        assert (start.isoformat(), end.isoformat(), read[0].isoformat()) == week and read[-1] == end


def test_values_are_escaped_and_no_placeholder_is_left():
    evil = "<b>Evil & Co</b>"
    message = email(rows({**WEEKS, evil: ("<i>x</i>", "1", "99")}))
    assert "<b>" not in message.html and "<i>" not in message.html
    page = Page(message.html)
    assert page.rows("Top services")[0][0] == evil and page.rows("By region")[0][0] == "<i>x</i>"
    for part in (message.subject, message.preheader, message.html, message.text):
        assert "{{" not in part
    assert not re.search(r"<(img|script|link|style)|https?:|url\(|@import", message.html, re.I)


def test_fourteen_bars_last_week_light_this_week_dark():
    bars = Page(email().html).section("AWS spend,").find("table")[0].find("tr")[0].find("td")
    cells = [b.find("table")[0].find("tr")[0].find("td")[0] for b in bars]
    colours = [c.attrs["style"].split(";")[0] for c in cells]
    assert len(bars) == 14 and len(set(colours[:7])) == len(set(colours[7:])) == 1 and colours[0] != colours[7]
    previous = round(64 * total(rows(), LAST) / total(rows(), THIS))
    assert [int(c.attrs["height"]) for c in cells] == [previous] * 7 + [64] * 7


def test_subject_and_text_carry_the_total_and_the_change():
    r = rows()
    now, before = total(r, THIS), total(r, LAST)
    change = (now - before).quantize(Decimal("0.01"), ROUND_HALF_UP)
    pct = ((now - before) / before * 100).quantize(Decimal("1"), ROUND_HALF_UP)
    message = email(r)
    assert message.subject == f"AWS spend 30 Nov – 6 Dec: {usd(now)}, up {pct}%"
    assert f"Total: {usd(now)} (+${change}, +{pct}% vs previous week, {usd(before)})" in message.text


@pytest.fixture
def run(monkeypatch):
    sent = []
    table = type("Table", (), {"query": lambda self, **q: {"Items": rows().get(
        dt.date.fromisoformat(q["ExpressionAttributeValues"][":pk"][4:]), [])}})()
    monkeypatch.setattr(handler.boto3, "resource", lambda *a: type("D", (), {"Table": lambda self, n: table})())
    monkeypatch.setattr(handler.boto3, "client", lambda *a, **k: type("S", (), {"send_email": lambda self, **m:
                                                                                  sent.append(m)})())
    monkeypatch.setenv("TABLE_NAME", "costs")
    monkeypatch.setenv("SES_SENDER", "reports@example.com")
    monkeypatch.setenv("SES_RECIPIENTS", "one@example.com, two@example.com")
    monkeypatch.setenv("TOP_N", "3")
    return lambda event: (handler.handler({"weekEnding": "2026-11-29", **event}, None), sent)


def test_a_dry_run_sends_nothing_and_a_run_sends_the_configured_report(run):
    result, sent = run({"dryRun": True})
    assert sent == [] and result["text"].startswith(result["subject"])
    for flag in ("true", "false", 1, None):
        with pytest.raises(ValueError):
            run({"dryRun": flag})
    result, sent = run({})
    (message,) = sent
    assert (message["Source"], message["Destination"]["ToAddresses"], message["Message"]["Subject"]["Data"]) == (
        "reports@example.com", ["one@example.com", "two@example.com"], result["subject"])
    page = Page(message["Message"]["Body"]["Html"]["Data"])
    assert "23 Nov – 29 Nov" in result["subject"] and len(page.rows("Top services")) == 3 + 1
