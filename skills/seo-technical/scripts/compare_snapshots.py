"""Compare locally saved sitemap XML snapshots for one page migration."""
import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as ET


def entries(path):
    root = ET.parse(path).getroot()
    if root.tag.rsplit("}", 1)[-1] != "urlset":
        raise ValueError(f"{path}: expected a sitemap urlset")
    result = {}
    for url in root.findall("./{*}url"):
        location = url.findtext("./{*}loc")
        if not location:
            raise ValueError(f"{path}: entry missing loc")
        images = sorted(
            image.findtext("./{*}loc") for image in url.findall("./{*}image")
            if image.findtext("./{*}loc")
        )
        result.setdefault(location, []).append(images)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("old_url")
    parser.add_argument("new_url")
    args = parser.parse_args()
    if args.old_url == args.new_url:
        parser.error("Provide distinct URLs")
    before, after = entries(args.before), entries(args.after)
    original = before.get(args.old_url, [])
    updated = after.get(args.new_url, [])
    checks = {
        "original_entry_unique": len(original) == 1,
        "old_url_removed": args.old_url not in after,
        "new_entry_unique": len(updated) == 1,
        "image_links_preserved": bool(original) and original == updated,
    }
    print(json.dumps(checks, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
