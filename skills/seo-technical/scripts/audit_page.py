"""Audit a saved HTML response and optional XML urlsets. Requires lxml."""
import argparse
import json
from pathlib import Path
from urllib.parse import urljoin

from lxml import html

from compare_snapshots import entries


def audit_page(url, page, sitemaps):
    document = html.parse(str(page))
    canonicals = [
        urljoin(url, node.get("href")) if node.get("href") else ""
        for node in document.xpath("//link[@rel]")
        if "canonical" in node.get("rel").lower().split()
    ]
    metadata = {"description": [], "robots": [], "googlebot": [], "yandex": []}
    for node in document.xpath("//meta[@name]"):
        key = node.get("name").lower()
        if key in metadata:
            metadata[key].append(node.get("content", "").strip())
    signals = {
        "title": [" ".join(node.text_content().split()) for node in document.xpath("//title")],
        "h1": [" ".join(node.text_content().split()) for node in document.xpath("//h1")],
        **metadata,
        "canonical": canonicals,
        "sitemap_matches": {str(path): len(entries(path).get(url, [])) for path in sitemaps},
    }
    observations = []
    for field in ("title", "description", "h1", "canonical"):
        values = signals[field]
        if len(values) != 1 or not values[0]:
            observations.append(f"review_{field}")
    if len(canonicals) == 1 and canonicals[0] and canonicals[0] != url:
        observations.append("canonical_points_to_other_url")
    if sitemaps and not any(signals["sitemap_matches"].values()):
        observations.append("url_missing_from_supplied_sitemaps")
    if any(count > 1 for count in signals["sitemap_matches"].values()):
        observations.append("duplicate_url_within_sitemap")
    for key in ("robots", "googlebot", "yandex"):
        if any("noindex" in value.lower().replace(",", " ").split() for value in metadata[key]):
            observations.append(f"noindex_in_{key}")
    return {"url": url, "signals": signals, "observations": observations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Final URL of the saved response")
    parser.add_argument("html", type=Path)
    parser.add_argument("sitemaps", type=Path, nargs="*")
    args = parser.parse_args()
    print(json.dumps(audit_page(args.url, args.html, args.sitemaps), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
