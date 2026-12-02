"""Join near-top-10 losses from a positions run to the ZIAS semantic workbook."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from openpyxl import load_workbook


FIELDS = ("Категория", "Страница", "ЧПУ", "Яндекс, позиция", "Яндекс, URL")


def normalize(value):
    return " ".join(value.casefold().split())


def read_semantics(path):
    book = load_workbook(path, read_only=True, data_only=True)
    records = defaultdict(list)
    try:
        rows = book["разбивка"].values
        headers = next(rows)
        columns = {field: headers.index(field) for field in ("Запрос", *FIELDS)}
        for number, row in enumerate(rows, start=2):
            cells = dict(zip(headers, row))
            query = cells.get("Запрос")
            if isinstance(query, str) and query.strip():
                records[normalize(query)].append({
                    "row": number,
                    **{field: row[index] if index < len(row) else None
                       for field, index in columns.items() if field != "Запрос"},
                })
        return records
    finally:
        book.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("comparison", type=Path)
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--sheet", required=True, help="Positions slice name")
    args = parser.parse_args()
    comparison = json.loads(args.comparison.read_text(encoding="utf-8"))
    slice_data = comparison.get(args.sheet, {})
    if "left_top10" not in slice_data:
        parser.error(f"No comparable positions for {args.sheet!r}")
    records = read_semantics(args.workbook)
    matches = [
        {**entry, "semantic_rows": records.get(normalize(entry["query"]), [])}
        for entry in slice_data["left_top10"] if 11 <= entry["current"] <= 20
    ]
    print(json.dumps({
        "positions_sheet": args.sheet,
        "previous_date": slice_data["previous_date"],
        "current_date": slice_data["current_date"],
        "semantic_sheet": "разбивка",
        "semantic_observation_date": None,
        "matched_queries": sum(bool(entry["semantic_rows"]) for entry in matches),
        "queries": matches,
    }, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
