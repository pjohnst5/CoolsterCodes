#!/usr/bin/env python3
"""Check a production artifact before it can be published to AWS."""

import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import sys
from urllib.parse import unquote, urlsplit


class References(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if value and key in ("src", "href", "poster"):
                self.urls.append(value)


def validate(target, media_base):
    base = urlsplit(media_base)
    if base.scheme != "https" or not base.netloc or base.path.rstrip("/"):
        raise ValueError("--media-base must be an HTTPS origin without a path prefix")
    for required in ("index.html", "404.html", "about.html", "tags/index.html", "content/index.json"):
        if not (target / required).is_file():
            raise ValueError(f"Missing generated file: {required}")
    errors = []
    count = 0
    for page in target.rglob("*.html"):
        text = page.read_text()
        count += 1
        if "ws://localhost:" in text:
            errors.append(f"{page.name}: development websocket present")
        parser = References()
        parser.feed(text)
        for value in parser.urls:
            url = urlsplit(value)
            path = unquote(url.path)
            is_media = path.startswith(("/content/articles/", "/content/pages/", "/content/images/", "/wp-content/"))
            if is_media and (url.scheme or url.netloc) and (url.scheme, url.netloc) != (base.scheme, base.netloc):
                errors.append(f"{page.name}: media outside configured origin: {value}")
            if url.scheme or url.netloc or not url.path.startswith("/"):
                continue
            if is_media:
                errors.append(f"{page.name}: media must use the configured absolute media origin: {path}")
                continue
            candidate = target / path.lstrip("/")
            if path in ("/", "/tags", "/tags/"):
                candidate = target / ("index.html" if path == "/" else "tags/index.html")
            elif not Path(path).suffix:
                candidate = target / (path.rstrip("/") + ".html").lstrip("/")
            if not candidate.is_file():
                errors.append(f"{page.name}: unresolved local reference {value}")
    index = json.loads((target / "content/index.json").read_text())
    for entry in index.values():
        image = entry.get("img")
        if image and not image.startswith(media_base.rstrip("/") + "/"):
            errors.append(f"Search index has media outside configured origin: {image}")
    if errors:
        raise ValueError("\n".join(sorted(set(errors))))
    print(f"Validated {count} HTML files and search index for AWS publication.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--media-base", required=True)
    args = parser.parse_args()
    validate(args.target, args.media_base)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        print(f"Artifact validation failed: {error}", file=sys.stderr)
        sys.exit(1)
