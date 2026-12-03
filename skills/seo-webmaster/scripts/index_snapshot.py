"""Summarize Yandex Webmaster indexing exports and compare two dated snapshots."""
import argparse
from collections import Counter
import csv
from datetime import date
import io
import json
from pathlib import Path
from urllib.parse import urlsplit

from openpyxl import load_workbook


REQUIRED = {
    "searchable": {"url", "lastAccess", "title"},
    "excluded": {"url", "status", "httpCode", "target"},
    "changes": {"url", "status", "event", "updateDate"},
}


def read_rows(path):
    if path.suffix.lower() == ".xlsx":
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = book.active
            sheet.reset_dimensions()
            yield from sheet.values
        finally:
            book.close()
    elif path.suffix.lower() == ".csv":
        data = path.read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1251")
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;\t")
        yield from csv.reader(io.StringIO(text), dialect)
    else:
        raise ValueError(f"{path}: use CSV or XLSX")


def read_export(path, host, kind):
    rows = read_rows(path)
    headers = [str(value or "").strip() for value in next(rows, ())]
    if not REQUIRED[kind] <= set(headers):
        raise ValueError(f"{path}: missing columns for {kind}")
    if ("event" in headers) != (kind == "changes") or ("status" in headers) != (kind != "searchable"):
        raise ValueError(f"{path}: wrong export for {kind}")
    result = []
    for number, row in enumerate(rows, 2):
        values = {key: value for key, value in zip(headers, row) if key}
        if not any(value is not None and value != "" for value in values.values()):
            continue
        url = str(values.get("url") or "").strip()
        address = urlsplit(url)
        if address.hostname != host or address.scheme not in {"https", "http"}:
            raise ValueError(f"{path}:{number}: expected an absolute URL on {host}")
        values["url"] = url
        result.append({"row": number, **values})
    return result


def compare(before, after):
    return {
        "newly_listed": sorted(after - before),
        "no_longer_listed": sorted(before - after),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    for kind in REQUIRED:
        parser.add_argument(f"--{kind}", type=Path, required=kind != "changes")
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    exports = {
        kind: {"file": path.name, "rows": read_export(path, args.host, kind)}
        for kind in REQUIRED if (path := getattr(args, kind))
    }
    searchable = Counter(row["url"] for row in exports["searchable"]["rows"])
    excluded = {row["url"] for row in exports["excluded"]["rows"]}
    output = {
        "host": args.host,
        "snapshot_date": args.date.isoformat(),
        "counts": {kind: len(item["rows"]) for kind, item in exports.items()},
        "searchable_unique": len(searchable),
        "searchable_duplicates": sorted(url for url, count in searchable.items() if count > 1),
        "searchable_and_excluded": sorted(searchable.keys() & excluded),
        "excluded_statuses": Counter(row.get("status") for row in exports["excluded"]["rows"]),
        "recent_events": Counter(row.get("event") for row in exports.get("changes", {}).get("rows", [])),
        "exports": exports,
    }
    if args.previous:
        previous = json.loads(args.previous.read_text())
        if previous["host"] != args.host or date.fromisoformat(previous["snapshot_date"]) >= args.date:
            parser.error("Previous snapshot must be older and for the same host")
        output["searchable_diff"] = compare(
            {row["url"] for row in previous["exports"]["searchable"]["rows"]},
            set(searchable),
        )
    print(json.dumps(output, ensure_ascii=False, default=str, indent=2))


if __name__ == "__main__":
    main()
