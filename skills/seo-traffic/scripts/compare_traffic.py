"""Compare three XLSX exports of the Metrica search engines report."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from openpyxl import load_workbook


def read_report(path):
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = book.active.values
        period = next(rows)[0]
        if not isinstance(period, str) or not re.fullmatch(
            r"Отчет за период с \d{4}-\d{2}-\d{2} по \d{4}-\d{2}-\d{2}", period
        ):
            raise ValueError(f"{path}: missing report period")
        labels = []
        for row in rows:
            if "Поисковая система" in row and "Визиты" in row and "Посетители" in row:
                columns = {value: index for index, value in enumerate(row) if value}
                break
            if row and isinstance(row[0], str) and row[0].strip():
                labels.append(row[0])
        else:
            raise ValueError(f"{path}: missing metric columns")

        metrics = ("Визиты", "Посетители", "Просмотры", "Отказы", "Глубина просмотра", "Время на сайте")
        engines = Counter()
        totals = None
        for row in rows:
            engine = row[columns["Поисковая система"]]
            if not engine:
                continue
            visits = row[columns["Визиты"]]
            if type(visits) not in (int, float) or visits < 0 or int(visits) != visits:
                raise ValueError(f"{path}: invalid visit count for {engine!r}")
            if engine == "Итого и средние":
                if totals is not None:
                    raise ValueError(f"{path}: repeated totals")
                totals = {metric: row[columns[metric]] for metric in metrics if metric in columns}
            else:
                engines[engine] += int(visits)
        if totals is None or sum(engines.values()) != totals["Визиты"]:
            raise ValueError(f"{path}: engine visit counts do not reconcile with report total")
        return {
            "file": path.name,
            "period": period,
            "settings": labels,
            "totals": totals,
            "visits_by_engine": dict(sorted(engines.items())),
        }
    finally:
        book.close()


def change(before, after):
    return {"delta": after - before, "percent": round((after - before) / before * 100, 2) if before else None}


def compare(before, after):
    engines = before["visits_by_engine"].keys() | after["visits_by_engine"].keys()
    return {
        "totals": {
            metric: change(before["totals"][metric], after["totals"][metric])
            for metric in ("Визиты", "Посетители")
        },
        "visits_by_engine": {
            engine: change(before["visits_by_engine"].get(engine, 0), after["visits_by_engine"].get(engine, 0))
            for engine in sorted(engines)
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for role in ("current", "previous_month", "previous_year"):
        parser.add_argument(role, type=Path)
    args = parser.parse_args()
    reports = {role: read_report(path) for role, path in vars(args).items()}
    if len({report["period"] for report in reports.values()}) != 3:
        parser.error("Provide three distinct periods")
    if any(report["settings"] != reports["current"]["settings"] for report in reports.values()):
        parser.error("Export settings differ. Verify comparability before calculating changes.")
    print(json.dumps({
        "reports": reports,
        "month_over_month": compare(reports["previous_month"], reports["current"]),
        "year_over_year": compare(reports["previous_year"], reports["current"]),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
