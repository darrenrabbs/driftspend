"""Collector: stores each day's AWS cost per service and region in DynamoDB.

Cost Explorer is account-wide, so one query grouped by SERVICE and REGION covers every region. Cost Explorer revises
recent days, so each run re-collects the last few and replaces what was stored for them.
"""
import calendar
import datetime as dt
import json
import os
import time
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

import boto3

RECOLLECT_DAYS = 3
RETENTION_DAYS = 400
EXCLUDED_RECORD_TYPES = ["Credit", "Refund"]

Item = Dict[str, Any]


def collection_window(event: Optional[dict], today: dt.date) -> Tuple[dt.date, dt.date]:
    """Inclusive (first, last) day to collect.

    Default: the RECOLLECT_DAYS complete days before today. A backfill passes {"start": .., "end": ..}
    (inclusive), or {"date": ..} for a single day.
    """
    event = event or {}
    if "date" in event:
        day = dt.date.fromisoformat(event["date"])
        return day, day
    if "start" in event or "end" in event:
        if not ("start" in event and "end" in event):
            raise ValueError('a backfill needs both "start" and "end"')
        first, last = dt.date.fromisoformat(event["start"]), dt.date.fromisoformat(event["end"])
        if last < first:
            raise ValueError(f"end {last} is before start {first}")
        return first, last
    return today - dt.timedelta(days=RECOLLECT_DAYS), today - dt.timedelta(days=1)


def query_costs(ce, first: dt.date, last: dt.date) -> List[dict]:
    """All Cost Explorer results for the window, every page."""
    request = {
        "TimePeriod": {"Start": first.isoformat(), "End": (last + dt.timedelta(days=1)).isoformat()},
        "Granularity": "DAILY",
        "Metrics": ["UnblendedCost"],
        "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}, {"Type": "DIMENSION", "Key": "REGION"}],
        "Filter": {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": EXCLUDED_RECORD_TYPES}}},
    }
    results: List[dict] = []
    while True:
        response = ce.get_cost_and_usage(**request)
        results.extend(response["ResultsByTime"])
        if not response.get("NextPageToken"):
            return results
        request["NextPageToken"] = response["NextPageToken"]


def rows_by_day(results: Iterable[dict], collected_at: int) -> Dict[str, List[Item]]:
    """One row per day, service and region with a non-zero cost.

    A day can be split across pages, so rows accumulate per day. Every day in the results gets an entry, even with
    no costs, so that rows stored for it earlier are cleared.
    """
    days: Dict[str, List[Item]] = {}
    for result in results:
        day = result["TimePeriod"]["Start"]
        rows = days.setdefault(day, [])
        expires_at = calendar.timegm(dt.date.fromisoformat(day).timetuple()) + RETENTION_DAYS * 86400
        for group in result.get("Groups", []):
            service, region = group["Keys"]
            cost = group["Metrics"]["UnblendedCost"]
            amount = Decimal(cost["Amount"])
            if amount == 0:
                continue
            rows.append({
                "pk": f"DAY#{day}",
                "sk": f"SERVICE#{region}#{service}",
                "service": service,
                "region": region,
                "amount": amount,
                "currency": cost["Unit"],
                "estimated": bool(result.get("Estimated")),
                "collectedAt": collected_at,
                "expiresAt": expires_at,
            })
    return days


def stale_keys(stored: Iterable[str], rows: List[Item]) -> List[str]:
    """Sort keys stored for a day that the new rows don't replace."""
    current = {row["sk"] for row in rows}
    return sorted(set(stored) - current)


def _stored_keys(table, pk: str) -> List[str]:
    keys: List[str] = []
    request = {
        "KeyConditionExpression": "pk = :pk",
        "ExpressionAttributeValues": {":pk": pk},
        "ProjectionExpression": "sk",
    }
    while True:
        response = table.query(**request)
        keys.extend(item["sk"] for item in response["Items"])
        if "LastEvaluatedKey" not in response:
            return keys
        request["ExclusiveStartKey"] = response["LastEvaluatedKey"]


def collect(ce, table, first: dt.date, last: dt.date) -> dict:
    """Store first..last from Cost Explorer, replacing whatever was stored for those days."""
    days = rows_by_day(query_costs(ce, first, last), collected_at=int(time.time()))
    written = deleted = 0
    total = Decimal("0")
    for day, rows in days.items():
        stale = stale_keys(_stored_keys(table, f"DAY#{day}"), rows)
        with table.batch_writer() as batch:
            for row in rows:
                batch.put_item(Item=row)
            for sk in stale:
                batch.delete_item(Key={"pk": f"DAY#{day}", "sk": sk})
        written += len(rows)
        deleted += len(stale)
        total += sum((row["amount"] for row in rows), Decimal("0"))

    return {
        "ok": True,
        "start": first.isoformat(),
        "end": last.isoformat(),
        "days": len(days),
        "rows_written": written,
        "rows_deleted": deleted,
        "total": str(total),
    }


def handler(event, context):
    first, last = collection_window(event, dt.datetime.now(dt.timezone.utc).date())
    ce = boto3.client("ce", region_name="us-east-1")  # Cost Explorer's only endpoint
    table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    summary = collect(ce, table, first, last)
    print(json.dumps({"message": "collector_completed", **summary}))
    return summary
