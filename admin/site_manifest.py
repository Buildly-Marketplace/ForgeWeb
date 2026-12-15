#!/usr/bin/env python3
"""Export a ForgeWeb static site as forgeweb.site-manifest/v1 JSON."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from typing import Optional
from urllib.parse import urljoin, urlparse


CONTRACT_VERSION = "forgeweb.site-manifest/v1"


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta_description = ""
        self.canonical_url = ""
        self.robots = ""
        self.published_at: Optional[str] = None
        self.updated_at: Optional[str] = None
        self.headings: list[dict] = []
        self.links: list[dict] = []
        self.structured_data_types: set[str] = set()
        self._capture: Optional[str] = None
        self._capture_level: Optional[int] = None
        self._text: list[str] = []
        self._json_ld: list[str] = []
        self._visible_text: list[str] = []
        self._hidden_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {key.lower(): value or "" for key, value in attrs}
        tag = tag.lower()
        if tag in {"script", "style", "template", "noscript"}:
            self._hidden_depth += 1
        if tag == "title":
            self._capture = "title"
            self._text = []
        elif re.fullmatch(r"h[1-6]", tag):
            self._capture = "heading"
            self._capture_level = int(tag[1])
            self._text = []
        elif tag == "script" and values.get("type", "").lower() == "application/ld+json":
            self._capture = "jsonld"
            self._json_ld = []
        elif tag == "meta":
            name = values.get("name", "").lower()
            prop = values.get("property", "").lower()
            content = values.get("content", "").strip()
            if name == "description":
                self.meta_description = content
            elif name == "robots":
                self.robots = content.lower()
            elif prop in {"article:published_time", "og:published_time"}:
                self.published_at = content or self.published_at
            elif prop in {"article:modified_time", "og:updated_time"}:
                self.updated_at = content or self.updated_at
        elif tag == "link" and "canonical" in values.get("rel", "").lower().split():
            self.canonical_url = values.get("href", "").strip()
        elif tag == "a" and values.get("href"):
            self.links.append({
                "target": values["href"].strip(),
                "anchor_text": "",
                "status_code": None,
            })

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title" and self._capture == "title":
            self.title = " ".join(self._text).strip()
            self._capture = None
        elif re.fullmatch(r"h[1-6]", tag) and self._capture == "heading":
            self.headings.append({
                "level": self._capture_level,
                "text": " ".join(self._text).strip(),
            })
            self._capture = None
            self._capture_level = None
        elif tag == "script" and self._capture == "jsonld":
            self._collect_json_ld("".join(self._json_ld))
            self._capture = None
        if tag in {"script", "style", "template", "noscript"}:
            self._hidden_depth = max(0, self._hidden_depth - 1)

    def handle_data(self, data: str) -> None:
        if self._capture in {"title", "heading"}:
            self._text.append(data)
        elif self._capture == "jsonld":
            self._json_ld.append(data)
        elif self._hidden_depth == 0:
            text = " ".join(data.split())
            if text:
                self._visible_text.append(text)

    def _collect_json_ld(self, raw: str) -> None:
        try:
            payload = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return

        def visit(value) -> None:
            if isinstance(value, dict):
                item_type = value.get("@type")
                if isinstance(item_type, str):
                    self.structured_data_types.add(item_type)
                elif isinstance(item_type, list):
                    self.structured_data_types.update(str(item) for item in item_type)
                for child in value.values():
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)

        visit(payload)

    @property
    def word_count(self) -> int:
        return len(" ".join(self._visible_text).split())


def _page_url(base_url: str, relative_path: Path) -> str:
    text = relative_path.as_posix()
    if text == "index.html":
        text = ""
    elif text.endswith("/index.html"):
        text = text[: -len("index.html")]
    elif text.endswith(".html"):
        text = text[:-5]
    return urljoin(base_url.rstrip("/") + "/", text)


def _page_kind(relative_path: Path) -> str:
    text = relative_path.as_posix().lower()
    if text == "index.html":
        return "home"
    if text.startswith("articles/") or text.startswith("blog/"):
        return "article"
    if relative_path.name in {"404.html", "privacy.html", "terms.html"}:
        return "utility"
    return "page"


def export_site_manifest(*, website_root: Path | str, base_url: str, site_id: str) -> dict:
    root = Path(website_root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Website root does not exist: {root}")
    parsed_base = urlparse(base_url)
    if parsed_base.scheme not in {"http", "https"} or not parsed_base.netloc:
        raise ValueError("base_url must be an absolute HTTP(S) URL")
    if not site_id.strip():
        raise ValueError("site_id is required")

    pages = []
    for html_path in sorted(root.rglob("*.html")):
        if any(part.startswith(".") for part in html_path.relative_to(root).parts):
            continue
        parser = PageParser()
        parser.feed(html_path.read_text(encoding="utf-8", errors="replace"))
        relative = html_path.relative_to(root)
        url = _page_url(base_url, relative)
        normalized_links = []
        for link in parser.links:
            target = urljoin(url, link["target"])
            target_host = urlparse(target).netloc
            normalized_links.append({
                **link,
                "target": target,
                "internal": target_host == parsed_base.netloc,
            })
        indexable = "noindex" not in parser.robots and relative.name != "404.html"
        pages.append({
            "page_id": relative.as_posix(),
            "url": url,
            "path": urlparse(url).path or "/",
            "kind": _page_kind(relative),
            "title": parser.title,
            "meta_description": parser.meta_description,
            "canonical_url": urljoin(url, parser.canonical_url) if parser.canonical_url else "",
            "headings": parser.headings,
            "links": normalized_links,
            "structured_data_types": sorted(parser.structured_data_types),
            "indexable": indexable,
            "word_count": parser.word_count,
            "published_at": parser.published_at,
            "updated_at": parser.updated_at,
        })

    return {
        "contract_version": CONTRACT_VERSION,
        "site_id": site_id.strip(),
        "base_url": base_url.rstrip("/"),
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "robots_txt_present": (root / "robots.txt").is_file(),
        "sitemap_urls": [urljoin(base_url.rstrip("/") + "/", "sitemap.xml")]
        if (root / "sitemap.xml").is_file() else [],
        "pages": pages,
        "metadata": {"generator": "ForgeWeb"},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export ForgeWeb site-manifest v1 JSON")
    parser.add_argument("--website-root", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--output", help="Write JSON to this file; defaults to stdout")
    args = parser.parse_args()
    manifest = export_site_manifest(
        website_root=args.website_root,
        base_url=args.base_url,
        site_id=args.site_id,
    )
    rendered = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    if args.output:
        Path(args.output).expanduser().resolve().write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
