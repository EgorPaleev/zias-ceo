"""Summarize dated SEO measurements and work history from a local project database."""
import argparse
from datetime import date
import json
from pathlib import Path
import sqlite3
import sys

skills = Path(__file__).resolve().parents[2]
sys.path.append(str(skills / "seo-positions/scripts"))
sys.path.append(str(skills / "seo-traffic/scripts"))
from compare import read_book
from compare_traffic import read_report


MEASUREMENTS = ("positions_general", "positions_priority", "metrica_search", "webmaster_snapshot")


def parse_month(value):
    month = date.fromisoformat(value + "-01")
    if month.strftime("%Y-%m") != value:
        raise ValueError(f"Expected YYYY-MM: {value}")
    return month


def month_range(first, last):
    if first > last:
        raise ValueError("First month must precede last month")
    while first <= last:
        yield first.strftime("%Y-%m")
        first = date(first.year + (first.month == 12), first.month % 12 + 1, 1)


def positions(path, month, sheets=()):
    return {
        label: {
            "date": captured,
            "queries": len(ranks),
            "top3": sum(rank is not None and rank <= 3 for rank in ranks.values()),
            "top10": sum(rank is not None and rank <= 10 for rank in ranks.values()),
            "unknown": sum(rank is None for rank in ranks.values()),
        }
        for label, (captured, ranks) in read_book(path, month, sheets).items()
    }


def collect(db, project, months, priority_sheets):
    report = {month: {"measurements": {}, "gaps": [], "events": []} for month in months}
    for month, section in report.items():
        for kind in MEASUREMENTS:
            sources = db.execute("""
                SELECT id,period,original_path,digest FROM sources
                WHERE kind=? AND (period=? OR substr(period,1,7)=?) ORDER BY period,id
            """, (kind, month, month))
            seen = set()
            entries = []
            for source, period, relative, digest in sources:
                if digest in seen:
                    continue
                seen.add(digest)
                original = project / relative
                try:
                    if kind.startswith("positions_"):
                        sheets = priority_sheets if kind == "positions_priority" else ()
                        data = positions(original, month, sheets)
                    elif kind == "metrica_search":
                        data = read_report(original)
                    else:
                        snapshot = json.loads(original.read_text())
                        data = {key: snapshot[key] for key in ("host", "snapshot_date", "counts", "searchable_unique")}
                except (OSError, ValueError, KeyError) as error:
                    section["gaps"].append({"kind": kind, "source": source, "reason": str(error)})
                    continue
                if data:
                    entries.append({"source": source, "period": period, "data": data})
            section["measurements"][kind] = entries
            if not entries:
                section["gaps"].append({"kind": kind, "reason": "Нет пригодного источника за месяц"})
            elif len(entries) > 1 and kind != "webmaster_snapshot":
                section["gaps"].append({"kind": kind, "reason": "Несколько источников. Уточнить основной срез."})

    events = db.execute("""
        SELECT e.change_id,c.title,e.kind,e.event_date,e.source_id,e.locator,e.note,e.metrics,s.period
        FROM events e JOIN changes c ON c.id=e.change_id JOIN sources s ON s.id=e.source_id
        ORDER BY e.event_date,e.id
    """)
    undated = []
    for identifier, title, kind, event_date, source, locator, note, metrics, period in events:
        item = {"id": identifier, "title": title, "kind": kind, "date": event_date,
                "source": source, "locator": locator, "note": note, "metrics": json.loads(metrics),
                "source_period": period}
        if event_date and event_date[:7] in report:
            report[event_date[:7]]["events"].append(item)
        elif not event_date:
            bounds = period.split("/")
            if any(bounds[0] <= month <= bounds[-1] for month in months) or period == "undated":
                undated.append(item)
    return {"months": report, "undated_events": undated}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("first_month", type=parse_month)
    parser.add_argument("last_month", type=parse_month)
    parser.add_argument("--priority-sheet", action="append", default=[])
    args = parser.parse_args()
    months = list(month_range(args.first_month, args.last_month))
    uri = (args.project / "seo.sqlite3").resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    try:
        result = collect(db, args.project, months, args.priority_sheet)
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
