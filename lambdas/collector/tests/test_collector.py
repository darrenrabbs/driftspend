import datetime as dt
from decimal import Decimal

import pytest

from lambdas.collector import handler as h

D1, D3 = dt.date(2026, 12, 1), dt.date(2026, 12, 3)


def cost(service, region, amount):
    return {"Keys": [service, region], "Metrics": {"UnblendedCost": {"Amount": amount, "Unit": "USD"}}}


def day(date, *groups):
    return {"TimePeriod": {"Start": date}, "Groups": list(groups)}


# 1 Dec is split across the two pages, with Lambda in two regions; 3 Dec has no costs.
PAGES = {
    None: {"ResultsByTime": [day("2026-12-01", cost("AWS Lambda", "eu-west-1", "0.2210"))], "NextPageToken": "p2"},
    "p2": {"ResultsByTime": [day("2026-12-01", cost("AWS Lambda", "us-east-1", "0.1100"), cost("Tax", "NoRegion", "0")),
                             day("2026-12-02", cost("AWS Lambda", "global", "1.5")), day("2026-12-03")]},
}
EXPECTED = {"2026-12-01": Decimal("0.3310"), "2026-12-02": Decimal("1.5"), "2026-12-03": Decimal("0")}
NO_CREDITS = {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}


class CostExplorer:
    """Serves PAGES by token for days in [Start, End), with a credit on every day unless credits are filtered out."""

    def get_cost_and_usage(self, TimePeriod, Filter=None, NextPageToken=None, **_):
        page = PAGES[NextPageToken]
        credit = [] if Filter == NO_CREDITS else [cost("Credits", "global", "-5")]
        days = [dict(r, Groups=r["Groups"] + credit) for r in page["ResultsByTime"]
                if TimePeriod["Start"] <= r["TimePeriod"]["Start"] < TimePeriod["End"]]
        return {**page, "ResultsByTime": days}


class MemoryTable:
    def __init__(self, rows=()):
        self.rows = {(r["pk"], r["sk"]): r for r in rows}

    def query(self, ExpressionAttributeValues, **_):
        return {"Items": [{"sk": sk} for (pk, sk) in self.rows if pk == ExpressionAttributeValues[":pk"]]}

    def batch_writer(self):
        table = self

        class Batch:
            __enter__ = lambda self: self
            __exit__ = lambda self, *exc: False
            put_item = lambda self, Item: table.rows.__setitem__((Item["pk"], Item["sk"]), Item)
            delete_item = lambda self, Key: table.rows.pop((Key["pk"], Key["sk"]))

        return Batch()

    def total(self, date):
        return sum((r["amount"] for (pk, _), r in self.rows.items() if pk == f"DAY#{date}"), Decimal("0"))


OLD = [{"pk": "DAY#2026-12-01", "sk": "SERVICE#us-west-2#AWS Lambda", "amount": Decimal("0.2210")},
       {"pk": "DAY#2026-12-03", "sk": "SERVICE#AWS Lambda", "amount": Decimal("0.1")},
       {"pk": "DAY#2026-11-30", "sk": "SERVICE#eu-west-1#AWS Lambda", "amount": Decimal("0.2")}]


def test_every_page_is_read_and_a_split_day_is_counted_once_and_kept_400_days():
    table = MemoryTable()
    h.collect(CostExplorer(), table, D1, D3)
    assert table.total("2026-12-01") == EXPECTED["2026-12-01"]
    assert {r["expiresAt"] for (pk, _), r in table.rows.items() if pk == "DAY#2026-12-01"} == {1830643200}  # 5 Jan 2028


def test_credits_and_refunds_are_left_out():
    table = MemoryTable()
    h.collect(CostExplorer(), table, D1, D3)
    assert {date: table.total(date) for date in EXPECTED} == EXPECTED


def test_stale_rows_are_replaced_and_a_rerun_deletes_nothing():
    table = MemoryTable(OLD)
    first = h.collect(CostExplorer(), table, D1, D3)
    assert {date: table.total(date) for date in EXPECTED} == EXPECTED
    assert table.total("2026-11-30") == Decimal("0.2"), "a day outside the window is left alone"
    assert first["rows_deleted"] == 2
    rows = dict(table.rows)
    assert h.collect(CostExplorer(), table, D1, D3)["rows_deleted"] == 0
    assert table.rows.keys() == rows.keys()


def test_a_cost_explorer_failure_fails_the_run_and_writes_nothing():
    class Denied:
        def get_cost_and_usage(self, **_):
            raise RuntimeError("AccessDeniedException")

    table = MemoryTable(OLD)
    with pytest.raises(RuntimeError):
        h.collect(Denied(), table, D1, D3)
    assert list(table.rows.values()) == OLD


@pytest.mark.parametrize("event, expected", [
    (None, ("2026-12-05", "2026-12-07")),
    ({"date": "2026-11-30"}, ("2026-11-30", "2026-11-30")),
    ({"start": "2026-09-01", "end": "2026-11-30"}, ("2026-09-01", "2026-11-30")),
    ({"start": "2026-12-02", "end": "2026-12-01"}, ValueError),
    ({"start": "2026-12-01"}, ValueError),
])
def test_collection_window(event, expected):
    if expected is ValueError:
        with pytest.raises(ValueError):
            h.collection_window(event, dt.date(2026, 12, 8))
    else:
        first, last = h.collection_window(event, dt.date(2026, 12, 8))
        assert (first.isoformat(), last.isoformat()) == expected
