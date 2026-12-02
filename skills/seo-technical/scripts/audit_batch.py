"""Audit sitemap URLs and links in named page blocks from live or saved GET responses."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from lxml import etree, html

from audit_page import audit_page
from compare_snapshots import entries


class Redirects(HTTPRedirectHandler):
    def __init__(self):
        self.chain = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.chain.append({"url": req.full_url, "status": code, "target": newurl})
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def snapshot(url, directory, live):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise ValueError(f"Expected an HTTP URL: {url}")
    key = sha256(url.encode()).hexdigest()
    metadata_path = directory / f"{key}.json"
    body_path = directory / f"{key}.body"
    if not live:
        if metadata_path.is_file():
            return json.loads(metadata_path.read_text()), body_path
        return {"requested_url": url, "error": "snapshot_missing"}, body_path

    redirects = Redirects()
    opener = build_opener(redirects)
    result = {
        "requested_url": url,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "redirects": redirects.chain,
    }
    try:
        try:
            response = opener.open(Request(url, headers={"User-Agent": "ZIAS-SEO-Audit/0.2"}), timeout=12)
        except HTTPError as exc:
            response = exc
        with response:
            result.update(status=response.code, final_url=response.geturl(), headers=list(response.headers.items()))
            body = response.read(10_000_001)
            if len(body) > 10_000_000:
                raise ValueError("Response exceeds 10 MB")
            body_path.write_bytes(body)
    except (OSError, URLError, ValueError) as exc:
        result["error"] = str(exc)
    metadata_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result, body_path


def block_links(path, final_url, heading):
    document = html.parse(str(path))
    labels = document.xpath(
        "//*[not(*) and normalize-space(.)=$heading]", heading=heading
    )
    if len(labels) != 1:
        return None, len(labels)
    parent = labels[0].getparent()
    return [urljoin(final_url, node.get("href")) for node in parent.xpath(".//a[@href]")], 1


def audit(manifest, directory, live):
    responses = {}

    def fetch(url):
        if url not in responses:
            responses[url] = snapshot(url, directory, live)
        return responses[url]

    gaps = []
    findings = []
    maps = {}
    sitemap_urls = [*manifest.get("page_sitemaps", []), *manifest.get("image_sitemaps", [])]
    for url in dict.fromkeys(sitemap_urls):
        metadata, body = fetch(url)
        if metadata.get("error") or metadata.get("status") != 200 or not body.is_file():
            gaps.append({"url": url, "check": "sitemap_contents", "reason": "XML response unavailable"})
            continue
        try:
            maps[url] = entries(body)
        except (ValueError, SyntaxError) as exc:
            gaps.append({"url": url, "check": "sitemap_contents", "reason": str(exc)})

    page_maps = manifest.get("page_sitemaps", [])
    image_maps = manifest.get("image_sitemaps", [])
    image_only = []
    if image_maps and page_maps and all(url in maps for url in [*page_maps, *image_maps]):
        regular = set().union(*(maps[url] for url in page_maps))
        image_entries = set().union(*(maps[url] for url in image_maps))
        image_only = sorted(image_entries - regular)

    limit = manifest.get("max_image_candidates", 25)
    for url in image_only[limit:]:
        gaps.append({"url": url, "check": "image_sitemap_url", "reason": "candidate limit reached"})
    for url in image_only[:limit]:
        metadata, _ = fetch(url)
        if metadata.get("error") or "status" not in metadata:
            gaps.append({"url": url, "check": "image_sitemap_url", "reason": "HTTP result unavailable"})
            continue
        chain = metadata.get("redirects", [])
        status = chain[0]["status"] if chain else metadata["status"]
        if status != 200:
            findings.append({
                "url": url, "status": status, "check": "image_sitemap_url",
                "final_status": metadata["status"], "final_url": metadata["final_url"],
                "retained_images": [image for key in image_maps for row in maps[key].get(url, []) for image in row],
            })

    pages = []
    for page in manifest.get("pages", []):
        url = page["url"]
        metadata, body = fetch(url)
        if metadata.get("error") or metadata.get("status") != 200 or not body.is_file():
            gaps.append({"url": url, "check": "page_html", "reason": "HTML response unavailable"})
            continue
        try:
            row = audit_page(metadata["final_url"], body, [])
            row["requested_url"] = url
            row["signals"]["sitemap_matches"] = {
                key: len(value.get(metadata["final_url"], [])) for key, value in maps.items()
            }
            if "block_heading" in page:
                links, labels = block_links(body, metadata["final_url"], page["block_heading"])
                expected = page["expected_links"]
                row["block"] = {
                    "heading": page["block_heading"], "matching_labels": labels,
                    "expected": expected, "actual": links,
                    "passed": links == expected,
                }
            pages.append(row)
        except (ValueError, etree.LxmlError) as exc:
            gaps.append({"url": url, "check": "page_html", "reason": str(exc)})
    return {
        "mode": "live" if live else "snapshots",
        "responses": {url: metadata for url, (metadata, _) in responses.items()},
        "image_only_candidates": image_only,
        "findings": findings,
        "pages": pages,
        "unavailable": gaps,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("snapshots", type=Path)
    parser.add_argument("--live", action="store_true", help="Collect GET responses into a new snapshot folder")
    args = parser.parse_args()
    if args.live:
        args.snapshots.mkdir(parents=True, exist_ok=False)
    manifest = json.loads(args.manifest.read_text())
    if not isinstance(manifest.get("max_image_candidates", 25), int) or manifest.get("max_image_candidates", 25) < 0:
        parser.error("max_image_candidates must be a nonnegative integer")
    print(json.dumps(audit(manifest, args.snapshots, args.live), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
