"""Maintain a local SEO project and its source and change histories."""
import argparse
import csv
from datetime import date, datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from xml.etree import ElementTree
from zipfile import ZipFile
from urllib.parse import urlsplit

from openpyxl import load_workbook


SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY, digest TEXT NOT NULL, original_path TEXT NOT NULL,
    kind TEXT NOT NULL, period TEXT NOT NULL, origin TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS records (
    source_id TEXT NOT NULL REFERENCES sources(id),
    locator TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (source_id, locator)
);
CREATE TABLE IF NOT EXISTS changes (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL,
    urls TEXT NOT NULL, acceptance TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY, change_id TEXT NOT NULL REFERENCES changes(id),
    kind TEXT NOT NULL, event_date TEXT, source_id TEXT NOT NULL REFERENCES sources(id),
    locator TEXT NOT NULL, note TEXT NOT NULL, metrics TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
"""
EVENT_KINDS = {
    "proposed", "reported_published", "approved", "assigned", "deployed",
    "observed", "accepted", "blocked", "reopened", "effect_reviewed",
    "editorial_approved", "engineering_approved", "publication_verified",
}


def office_records(data, suffix):
    if suffix == ".xlsx":
        book = load_workbook(BytesIO(data), read_only=True, data_only=True)
        try:
            for sheet in book:
                sheet.reset_dimensions()
                for number, row in enumerate(sheet.values, 1):
                    if any(value is not None and value != "" for value in row):
                        yield f"{sheet.title}!{number}", list(row)
        finally:
            book.close()
        return
    with ZipFile(BytesIO(data)) as book:
        if suffix == ".docx":
            document = ElementTree.fromstring(book.read("word/document.xml"))
            for number, paragraph in enumerate(document.findall(".//{*}p"), 1):
                content = "".join(node.text or "" for node in paragraph.findall(".//{*}t"))
                if content.strip():
                    yield f"paragraph:{number}", content
        elif suffix == ".pptx":
            slides = [
                (int(match[1]), name) for name in book.namelist()
                if (match := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name))
            ]
            for number, name in sorted(slides):
                slide = ElementTree.fromstring(book.read(name))
                yield f"slide:{number}", [
                    "".join(node.text or "" for node in p.findall(".//{*}t"))
                    for p in slide.findall(".//{*}p")
                ]


def dump(value):
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


def import_source(db, root, entry):
    path = Path(entry["path"]).expanduser()
    member = entry.get("member")
    if member:
        with ZipFile(path) as archive:
            data = archive.read(member)
    else:
        data = path.read_bytes()
    name = Path(member or path.name).name
    if not name or name in {".", ".."}:
        raise ValueError(f"Invalid source filename: {member or path}")
    checksum = sha256(data).hexdigest()
    relative = Path("originals") / checksum / name
    row = (entry["id"], checksum, str(relative), entry["kind"], entry["period"], str(path) + (f"!{member}" if member else ""))
    existing = db.execute("SELECT id,digest,original_path,kind,period,origin FROM sources WHERE id=?", (entry["id"],)).fetchone()
    if existing is not None:
        if tuple(existing)[1:5] != row[1:5]:
            raise ValueError(f"Source ID already represents another input: {entry['id']}")
        return
    suffix = Path(name).suffix.lower()
    original = root / relative
    original.parent.mkdir(parents=True, exist_ok=True)
    if not original.exists():
        with tempfile.NamedTemporaryFile(dir=original.parent, delete=False) as stage:
            stage.write(data)
        Path(stage.name).replace(original)
    db.execute("INSERT INTO sources VALUES (?,?,?,?,?,?)", row)
    if suffix in (".xlsx", ".docx", ".pptx"):
        db.executemany("INSERT INTO records VALUES (?,?,?)", (
            (entry["id"], locator, dump(payload)) for locator, payload in office_records(data, suffix)
        ))


def import_change(db, item):
    values = (item["id"], item["title"], item["category"], dump(item.get("urls", [])), item["acceptance"])
    existing = db.execute("SELECT * FROM changes WHERE id=?", (item["id"],)).fetchone()
    if existing is None:
        db.execute("INSERT INTO changes VALUES (?,?,?,?,?)", values)
    elif tuple(existing) != values:
        raise ValueError(f"Change definition conflicts with existing ID: {item['id']}")


def import_event(db, item):
    kind = item["kind"]
    if kind not in EVENT_KINDS:
        raise ValueError(f"Unknown event kind: {kind}")
    event_date = item.get("event_date")
    if event_date:
        event_date = date.fromisoformat(event_date).isoformat()
    if kind in {"deployed", "observed", "accepted", "effect_reviewed",
                "editorial_approved", "engineering_approved", "publication_verified"} and not event_date:
        raise ValueError(f"Event {item['id']} needs a confirmed date")
    metrics = item.get("metrics", {})
    if kind in {"editorial_approved", "engineering_approved", "publication_verified"}:
        draft = metrics.get("draft_source")
        linked = db.execute("""
            SELECT 1 FROM events e JOIN sources s ON s.id=e.source_id
            WHERE e.change_id=? AND s.id=? AND s.kind='content_text'
        """, (item["change_id"], draft)).fetchone()
        if not linked:
            raise ValueError(f"{item['id']}: draft_source must reference a text linked to this work")
        if kind == "publication_verified":
            address = urlsplit(metrics.get("published_url", ""))
            if address.scheme not in {"http", "https"} or not address.hostname:
                raise ValueError(f"{item['id']}: publication requires an absolute published_url")
    if kind == "effect_reviewed" and not all(metrics.get(key) for key in ("baseline_source", "followup_source", "assessment")):
        raise ValueError("Effect review requires baseline and follow-up sources and an assessment")
    for key in ("baseline_source", "followup_source"):
        if key in metrics and not db.execute("SELECT 1 FROM sources WHERE id=?", (metrics[key],)).fetchone():
            raise ValueError(f"Unknown measurement source: {metrics[key]}")
    values = (
        item["id"], item["change_id"], kind, event_date, item["source_id"],
        item["locator"], item["note"], dump(metrics),
    )
    existing = db.execute("SELECT * FROM events WHERE id=?", (item["id"],)).fetchone()
    if existing is None:
        db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)", (*values, datetime.now(timezone.utc).isoformat()))
    elif tuple(existing)[:-1] != values:
        raise ValueError(f"Event conflicts with existing ID: {item['id']}")


def export_content(db, destination):
    rows = db.execute("""
        SELECT c.id,c.title,e.kind,e.event_date,e.source_id,e.metrics,s.kind
        FROM changes c LEFT JOIN events e ON e.change_id=c.id
        LEFT JOIN sources s ON s.id=e.source_id
        WHERE c.category='Контент' ORDER BY c.id,e.rowid
    """)
    articles = {}
    for identifier, title, kind, event_date, source, metrics, source_kind in rows:
        item = articles.setdefault(identifier, {
            "title": title, "briefs": {}, "drafts": {}, "checks": {},
            "reported": set(),
        })
        if source_kind == "content_brief":
            item["briefs"][source] = None
        if source_kind == "content_text" and source not in item["drafts"]:
            item["drafts"][source] = None
        if kind == "reported_published":
            item["reported"].add(source if source_kind == "content_text" else "")
        if kind in {"editorial_approved", "engineering_approved", "publication_verified"}:
            values = json.loads(metrics)
            item["checks"][values["draft_source"], kind] = (event_date, source, values)

    with (destination / "content.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("ID", "Материал", "Источники ТЗ", "Версия текста",
                         "Редакторская приёмка", "Инженерная приёмка",
                         "Публикация", "Дата проверки", "Опубликованный URL", "Доказательство"))
        for identifier, item in articles.items():
            for draft in list(item["drafts"]) or [""]:
                checks = item["checks"]
                date_verified, evidence, data = checks.get((draft, "publication_verified"), ("", "", {}))
                status = "проверена" if date_verified else "заявлена" if draft in item["reported"] else "требует проверки"
                writer.writerow((
                    identifier, item["title"], ", ".join(item["briefs"]), draft,
                    checks.get((draft, "editorial_approved"), ("",))[0],
                    checks.get((draft, "engineering_approved"), ("",))[0],
                    status, date_verified, data.get("published_url", ""), evidence,
                ))


def export(db, root):
    destination = root / "views"
    destination.mkdir(exist_ok=True)
    for name in ("sources", "changes", "events"):
        query = db.execute(f"SELECT * FROM {name} ORDER BY id")
        with (destination / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(column[0] for column in query.description)
            writer.writerows(query)
    queue = db.execute("""
        SELECT c.id,c.title,c.category,
          (SELECT kind FROM events e WHERE e.change_id=c.id AND kind <> 'effect_reviewed'
           ORDER BY rowid DESC LIMIT 1),c.acceptance
        FROM changes c ORDER BY c.category,c.id
    """)
    summary = ["# Реестр работ", "", "| ID | Работа | Категория | Последнее событие | Приёмка |", "|---|---|---|---|---|"]
    for row in queue:
        summary.append("| " + " | ".join(str(value or "").replace("|", "｜").replace("\n", " ") for value in row) + " |")
    (destination / "backlog.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    export_content(db, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import")
    importer.add_argument("manifest", type=Path)
    commands.add_parser("export")
    commands.add_parser("status")
    history = commands.add_parser("history")
    history.add_argument("change_id")
    args = parser.parse_args()
    args.project.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(args.project / "seo.sqlite3")
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA)
        if args.command == "import":
            manifest = json.loads(args.manifest.read_text())
            with db:
                for source in manifest.get("sources", []):
                    import_source(db, args.project, source)
                for change in manifest.get("changes", []):
                    import_change(db, change)
                for event in manifest.get("events", []):
                    import_event(db, event)
        if args.command == "history":
            db.row_factory = sqlite3.Row
            change = db.execute("SELECT * FROM changes WHERE id=?", (args.change_id,)).fetchone()
            if change is None:
                parser.error(f"Unknown change: {args.change_id}")
            events = db.execute("""
                SELECT e.*, s.original_path, s.period
                FROM events e JOIN sources s ON s.id=e.source_id
                WHERE e.change_id=? ORDER BY e.rowid
            """, (args.change_id,))
            print(dump({"change": dict(change), "events": [dict(row) for row in events]}))
            return
        if args.command in ("import", "export"):
            export(db, args.project)
        print(dump({table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in ("sources", "records", "changes", "events")}))
    finally:
        db.close()


if __name__ == "__main__":
    main()
