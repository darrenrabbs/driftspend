"""The weekly report, computed from the table's rows and nothing else."""
import calendar
import datetime as dt
from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, List, Optional, Tuple

MOVER_THRESHOLD = Decimal("0.50")
MAX_MOVERS = 3
DRIFTSPEND_SERVICE = "AWS Cost Explorer"
CENT = Decimal("0.01")

Rows = Dict[dt.date, List[dict]]


@dataclass(frozen=True)
class Line:
    name: str
    this_week: Decimal
    last_week: Decimal

    @property
    def change(self) -> Decimal:
        return self.this_week - self.last_week


@dataclass(frozen=True)
class Report:
    start: dt.date
    end: dt.date
    total: Decimal
    previous_total: Decimal
    daily: List[Tuple[dt.date, Decimal]]
    services: List[Line]
    other: Optional[Line]
    other_count: int
    services_with_spend: int
    movers: List[Line]
    regions: List[Tuple[str, Decimal]]
    days_collected: int
    currency: str
    estimated: bool
    month_to_date: Decimal
    month_if_week_continues: Decimal
    driftspend_cost: Optional[Decimal]

    @property
    def change(self) -> Decimal:
        return self.total - self.previous_total


def week(today: dt.date, week_ending: Optional[str] = None) -> Tuple[dt.date, dt.date]:
    """Monday..Sunday: the week ending on week_ending, or the last complete week before today."""
    if week_ending is None:
        end = today - dt.timedelta(days=today.weekday() + 1)
    else:
        end = dt.date.fromisoformat(week_ending)
        if end.weekday() != 6:
            raise ValueError(f"weekEnding {end} is a {end:%A}, not a Sunday")
        if end >= today:
            raise ValueError(f"the week ending {end} isn't over yet")
    return end - dt.timedelta(days=6), end


def days_to_read(start: dt.date, end: dt.date) -> List[dt.date]:
    """The previous week, this week, and the month to date when it starts earlier."""
    first = min(start - dt.timedelta(days=7), end.replace(day=1))
    return [first + dt.timedelta(days=i) for i in range((end - first).days + 1)]


def _total(rows: Iterable[dict]) -> Decimal:
    return sum((Decimal(r["amount"]) for r in rows), Decimal("0"))


def cents(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, ROUND_HALF_UP)


def _by(key: str, rows: Iterable[dict]) -> Dict[str, Decimal]:
    """Each key's amount in whole cents, apportioned so that together they make the rounded total."""
    exact: Dict[str, Decimal] = defaultdict(Decimal)
    for r in rows:
        exact[r[key]] += Decimal(r["amount"])
    shares = {k: (v / CENT).to_integral_value(ROUND_FLOOR) * CENT for k, v in exact.items()}
    spare = int((cents(sum(exact.values(), Decimal("0"))) - sum(shares.values(), Decimal("0"))) / CENT)
    for k in sorted(exact, key=lambda k: (shares[k] - exact[k], k))[:spare]:
        shares[k] += CENT
    return shares


def build(rows: Rows, start: dt.date, end: dt.date, top_n: int) -> Report:
    this_days = [start + dt.timedelta(days=i) for i in range(7)]
    last_days = [d - dt.timedelta(days=7) for d in this_days]
    this_rows = [r for d in this_days for r in rows.get(d, [])]
    last_rows = [r for d in last_days for r in rows.get(d, [])]
    total, previous_total = cents(_total(this_rows)), cents(_total(last_rows))

    this_services, last_services = _by("service", this_rows), _by("service", last_rows)
    lines = [Line(s, this_services.get(s, Decimal("0")), last_services.get(s, Decimal("0")))
             for s in set(this_services) | set(last_services)]
    lines.sort(key=lambda line: (-line.this_week, line.name))
    services = [line for line in lines[:top_n] if line.this_week]
    chosen = {line.name for line in services}
    rest = [line for line in lines if line.name not in chosen]
    other = Line("other services", sum((line.this_week for line in rest), Decimal("0")),
                 sum((line.last_week for line in rest), Decimal("0"))) if rest else None

    movers = sorted((line for line in lines if abs(line.change) >= MOVER_THRESHOLD),
                    key=lambda line: (-abs(line.change), line.name))[:MAX_MOVERS]

    regions = sorted(((name, amount) for name, amount in _by("region", this_rows).items() if amount),
                     key=lambda item: (-item[1], item[0]))

    collected = sum(1 for d in this_days if rows.get(d))
    month_start = end.replace(day=1)
    month_to_date = cents(_total(r for d, day_rows in rows.items() if month_start <= d <= end for r in day_rows))
    days_left = calendar.monthrange(end.year, end.month)[1] - end.day
    daily_average = _total(this_rows) / collected if collected else Decimal("0")

    return Report(
        start=start,
        end=end,
        total=total,
        previous_total=previous_total,
        daily=[(d, _total(rows.get(d, []))) for d in last_days + this_days],
        services=services,
        other=other,
        other_count=sum(1 for line in rest if line.this_week),
        services_with_spend=sum(1 for line in lines if line.this_week),
        movers=movers,
        regions=regions,
        days_collected=collected,
        currency=next((r["currency"] for r in this_rows if r.get("currency")), "USD"),
        estimated=any(r.get("estimated") for r in this_rows),
        month_to_date=month_to_date,
        month_if_week_continues=month_to_date + daily_average * days_left,
        driftspend_cost=this_services.get(DRIFTSPEND_SERVICE),
    )
