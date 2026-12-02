"""Compare ZIAS monthly position workbooks. Requires openpyxl."""
import argparse
import json
from datetime import datetime

from openpyxl import load_workbook


def read_book(path, month, selected_sheets=()):
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        slices = {}
        for sheet in book:
            if selected_sheets and sheet.title not in selected_sheets:
                continue
            rows = sheet.values
            header = next(rows, ())
            dates = [
                (value, column) for column, value in enumerate(header)
                if isinstance(value, datetime) and value.strftime("%Y-%m") == month
            ]
            if not dates:
                continue
            date, column = max(dates)
            positions = {}
            for row in rows:
                if not row or not isinstance(row[0], str) or not row[0].strip():
                    continue
                query = row[0].strip()
                if query in positions:
                    raise ValueError(f"{sheet.title}: duplicate query {query!r}")
                value = row[column] if len(row) > column else None
                if isinstance(value, (int, float)) and int(value) == value and value >= 1:
                    positions[query] = int(value)
                else:
                    positions[query] = None
            slices[sheet.title] = (date.date().isoformat(), positions)
        return slices
    finally:
        book.close()


def compare(before, after):
    result = {}
    for name in sorted(before.keys() | after.keys()):
        if name not in before or name not in after:
            result[name] = {"missing_month": "previous" if name not in before else "current"}
            continue
        before_date, old = before[name]
        after_date, new = after[name]
        changes = {"entered_top10": [], "left_top10": [], "unknown_position": []}
        for query in sorted(old.keys() & new.keys()):
            first, last = old[query], new[query]
            entry = {"query": query, "previous": first, "current": last}
            if first is None or last is None:
                changes["unknown_position"].append(entry)
            elif first <= 10 < last:
                changes["left_top10"].append(entry)
            elif last <= 10 < first:
                changes["entered_top10"].append(entry)
        result[name] = {
            "previous_date": before_date,
            "current_date": after_date,
            "previous_top3": sum(p is not None and p <= 3 for p in old.values()),
            "current_top3": sum(p is not None and p <= 3 for p in new.values()),
            "previous_top10": sum(p is not None and p <= 10 for p in old.values()),
            "current_top10": sum(p is not None and p <= 10 for p in new.values()),
            "added_queries": sorted(new.keys() - old.keys()),
            "removed_queries": sorted(old.keys() - new.keys()),
            **changes,
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous_xlsx")
    parser.add_argument("previous_month", help="YYYY-MM")
    parser.add_argument("current_xlsx")
    parser.add_argument("current_month", help="YYYY-MM")
    parser.add_argument("--sheet", action="append", default=[], help="Limit to this sheet name; repeat as needed")
    args = parser.parse_args()
    for month in (args.previous_month, args.current_month):
        if datetime.strptime(month, "%Y-%m").strftime("%Y-%m") != month:
            parser.error("Use YYYY-MM for months")
    previous = read_book(args.previous_xlsx, args.previous_month, args.sheet)
    current = read_book(args.current_xlsx, args.current_month, args.sheet)
    if not previous or not current:
        parser.error("Each workbook must contain a dated slice for its requested month")
    comparison = compare(previous, current)
    for name in set(args.sheet) - comparison.keys():
        comparison[name] = {"missing_month": "both"}
    print(json.dumps(comparison, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
