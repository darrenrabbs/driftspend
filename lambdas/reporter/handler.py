"""Reporter: reads the rows, builds the weekly report, and emails it (or, with {"dryRun": true}, logs it)."""
import datetime as dt
import json
import os
from typing import Dict, List

import boto3

import render
import report


def read_rows(table, days: List[dt.date]) -> Dict[dt.date, List[dict]]:
    rows: Dict[dt.date, List[dict]] = {}
    for day in days:
        request = {"KeyConditionExpression": "pk = :pk", "ExpressionAttributeValues": {":pk": f"DAY#{day}"}}
        items: List[dict] = []
        while True:
            response = table.query(**request)
            items.extend(response["Items"])
            if "LastEvaluatedKey" not in response:
                break
            request["ExclusiveStartKey"] = response["LastEvaluatedKey"]
        rows[day] = items
    return rows


def send(email: render.Email) -> None:
    recipients = [r.strip() for r in os.environ["SES_RECIPIENTS"].split(",") if r.strip()]
    boto3.client("ses", region_name=os.environ.get("SES_REGION")).send_email(
        Source=os.environ["SES_SENDER"],
        Destination={"ToAddresses": recipients},
        Message={
            "Subject": {"Data": email.subject, "Charset": "UTF-8"},
            "Body": {
                "Text": {"Data": email.text, "Charset": "UTF-8"},
                "Html": {"Data": email.html, "Charset": "UTF-8"},
            },
        },
    )


def handler(event, context):
    event = event if isinstance(event, dict) else {}
    if not isinstance(event.get("dryRun", False), bool):
        raise ValueError(f'dryRun must be true or false, not {event["dryRun"]!r}')
    start, end = report.week(dt.datetime.now(dt.timezone.utc).date(), event.get("weekEnding"))
    table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    rows = read_rows(table, report.days_to_read(start, end))
    email = render.render(report.build(rows, start, end, int(os.environ.get("TOP_N", "5"))))

    result = {"ok": True, "start": start.isoformat(), "end": end.isoformat(), "subject": email.subject}
    if event.get("dryRun"):
        print(json.dumps({"message": "dry_run_html", "html": email.html}))
        return {**result, "dryRun": True, "text": email.text, "htmlBytes": len(email.html.encode("utf-8"))}
    send(email)
    print(json.dumps({"message": "report_sent", **result}))
    return {**result, "emailed": True}
