"""Lightweight Whakoom edition importer.

Only public edition pages (``/ediciones/...`` and their ``/todos`` list) are
read. Individual ``/comics/`` pages are deliberately never fetched, matching
Whakoom's robots.txt and keeping the importer a small, user-triggered helper
for Spanish editorial lines.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from django.core.cache import cache

from app import identifiers

logger = logging.getLogger(__name__)

BASE_URL = "https://www.whakoom.com"
HEADERS = {
    "User-Agent": "Floppy/1.0 (self-hosted media catalogue; editorial collection importer)",
    "Accept-Language": "es-ES,es;q=0.9",
}
_EDITION_URL_RE = re.compile(r"/ediciones/(?P<id>\d+)(?:/(?P<slug>[^/?#]+))?")
_COMIC_HREF_RE = re.compile(
    r"^/comics/(?P<comic_id>[^/]+)/(?P<slug>[^/]+)/(?P<number>[^/?#]+)",
)
_YEAR_RANGE_RE = re.compile(r"\((19\d{2}|20\d{2})(?:\s*[-–]\s*(19\d{2}|20\d{2}))?\)")
_BINDINGS = (
    "Rústica",
    "Cartoné",
    "Tapa dura",
    "Tapa blanda",
    "Grapa",
    "Bolsillo",
    "Integral",
)


def _clean_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def parse_edition_url(url_or_id):
    """Return ``(edition_id, canonical_url)`` for a Whakoom URL or numeric id."""
    raw = str(url_or_id or "").strip()
    if not raw:
        raise ValueError("Indica una URL de edición de Whakoom.")
    if raw.isdigit():
        return raw, f"{BASE_URL}/ediciones/{raw}/"
    parsed = urlparse(raw)
    match = _EDITION_URL_RE.search(parsed.path or raw)
    if not match:
        raise ValueError("La URL no es una edición válida de Whakoom.")
    path = match.group(0).rstrip("/")
    return match.group("id"), urljoin(BASE_URL, path + "/")


def _fetch_url(url):
    cache_key = f"whakoom_html_v1_{url}"
    cached = cache.get(cache_key)
    if isinstance(cached, str):
        return cached
    response = requests.get(url, headers=HEADERS, timeout=20)
    response.raise_for_status()
    cache.set(cache_key, response.text, 60 * 60 * 24)
    return response.text


def _section_text(soup, headings):
    wanted = {heading.casefold() for heading in headings}
    for node in soup.find_all(["h2", "h3", "h4"]):
        text = _clean_text(node.get_text(" ", strip=True)).casefold()
        if text not in wanted:
            continue
        parts = []
        for sibling in node.find_next_siblings():
            if sibling.name in {"h1", "h2", "h3", "h4"}:
                break
            text = _clean_text(sibling.get_text(" ", strip=True))
            if text:
                parts.append(text)
        if parts:
            return " ".join(parts)
    return ""


def _parse_issue_anchor(anchor, *, edition_title, edition_slug=""):
    href = (anchor.get("href") or "").split("?", 1)[0]
    match = _COMIC_HREF_RE.match(href)
    if not match:
        return None
    number = identifiers.normalize_issue_number(match.group("number"))
    if not number:
        return None
    text = _clean_text(anchor.get_text(" ", strip=True))
    title = text
    if edition_title:
        title = re.sub(re.escape(edition_title), "", title, flags=re.IGNORECASE).strip()
    title = re.sub(r"^#\s*\d+\s*[:.-]?\s*", "", title).strip(" -–:·")
    if not title:
        title_attr = _clean_text(anchor.get("title"))
        title = re.sub(
            r"^.*?#\s*\d+\s*",
            "",
            title_attr,
        ).strip()
    if not title or title == f"#{number}":
        title = f"{edition_title} #{number}".strip()
    image = ""
    image_node = anchor.find("img")
    if image_node is not None:
        image = (
            image_node.get("data-src")
            or image_node.get("data-lazy-src")
            or image_node.get("src")
            or ""
        )
        if image.startswith("//"):
            image = f"https:{image}"
        elif image and not image.startswith(("http://", "https://")):
            image = urljoin(BASE_URL, image)
    return {
        "source": "whakoom",
        "source_id": f"{match.group('comic_id')}:{number}",
        "number": number,
        "title": title,
        "image": image,
        "source_url": urljoin(BASE_URL, href),
        "metadata": {
            "whakoom_comic_id": match.group("comic_id"),
            "whakoom_slug": match.group("slug"),
            "whakoom_edition_slug": edition_slug,
        },
    }


def parse_edition_page(html, url):
    """Parse one Whakoom edition page into normalized collection metadata."""
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h1")
    title = _clean_text(heading.get_text(" ", strip=True)) if heading else ""
    if not title and soup.title:
        title = _clean_text(soup.title.get_text(" ", strip=True)).split(" - ", 1)[0]
    if not title:
        raise ValueError("La página de Whakoom no contiene título de edición.")

    edition_id, canonical_url = parse_edition_url(url)
    edition_slug = canonical_url.rstrip("/").split("/")[-1]

    publisher = ""
    publisher_link = soup.select_one('a[href*="/publisher/"]')
    if publisher_link is not None:
        publisher = identifiers.canonical_publisher(
            _clean_text(publisher_link.get_text(" ", strip=True)),
        )

    page_text = _clean_text(soup.get_text(" ", strip=True))
    total_match = re.search(r"\b(\d+)\s+c[oó]mics?\b", page_text, re.IGNORECASE)
    total_issues = int(total_match.group(1)) if total_match else None

    binding = ""
    for candidate in _BINDINGS:
        if re.search(rf"\b{re.escape(candidate)}\b", page_text, re.IGNORECASE):
            binding = candidate
            break

    language = "es" if re.search(
        r"\b(?:Spanish|Español|Castellano)\b",
        page_text,
        re.IGNORECASE,
    ) else ""

    start_year = end_year = None
    year_match = _YEAR_RANGE_RE.search(title)
    if year_match:
        start_year = int(year_match.group(1))
        end_year = int(year_match.group(2)) if year_match.group(2) else start_year
    else:
        year_match = re.search(r"\b(19\d{2}|20\d{2})\b", title)
        if year_match:
            start_year = int(year_match.group(1))
            end_year = start_year

    description = _section_text(
        soup,
        ("About this edition", "Sobre esta edición", "Plot", "Argumento"),
    )
    if not description:
        description = _section_text(soup, ("Plot", "Argumento"))

    issues = []
    seen = set()
    for anchor in soup.select('a[href*="/comics/"]'):
        issue = _parse_issue_anchor(
            anchor,
            edition_title=title,
            edition_slug=edition_slug,
        )
        if issue is None or issue["source_url"] in seen:
            continue
        seen.add(issue["source_url"])
        issues.append(issue)

    todos_link = soup.select_one('a[href$="/todos"]')
    todos_url = ""
    if todos_link is not None:
        todos_url = urljoin(BASE_URL, todos_link.get("href") or "")
    elif total_issues and len(issues) < total_issues:
        todos_url = canonical_url.rstrip("/") + "/todos"

    status = ""
    if re.search(r"\bEn curso\b", page_text, re.IGNORECASE):
        status = "ongoing"
    elif re.search(r"\bTerminada\b", page_text, re.IGNORECASE):
        status = "completed"

    first_image = next((issue["image"] for issue in issues if issue["image"]), "")
    return {
        "source": "whakoom",
        "source_id": edition_id,
        "source_url": canonical_url,
        "title": title,
        "publisher": publisher,
        "start_year": start_year,
        "end_year": end_year,
        "total_issues": total_issues,
        "language": language or "es",
        "format": binding,
        "binding": binding,
        "description": description,
        "image": first_image,
        "issues": issues,
        "status": status,
        "todos_url": todos_url,
        "metadata": {
            "whakoom_edition_id": edition_id,
            "whakoom_slug": edition_slug,
            "status": status,
        },
    }


def fetch_edition(url_or_id):
    """Fetch and parse one public Whakoom edition, including its full list."""
    edition_id, canonical_url = parse_edition_url(url_or_id)
    html = _fetch_url(canonical_url)
    edition = parse_edition_page(html, canonical_url)
    edition["source_id"] = edition_id
    todos_url = edition.pop("todos_url", "")
    if todos_url and (
        not edition.get("total_issues")
        or len(edition.get("issues") or []) < edition["total_issues"]
    ):
        try:
            todos_html = _fetch_url(todos_url)
        except Exception as error:  # partial page still useful if todos fails
            logger.warning("Whakoom todos fetch failed for %s: %s", todos_url, error)
        else:
            if "Inicia sesión" in todos_html and "Login" in todos_html:
                logger.info(
                    "Whakoom todos list requires login for %s; using public page entries",
                    canonical_url,
                )
            else:
                extended = parse_edition_page(todos_html, canonical_url)
                if extended.get("issues"):
                    edition["issues"] = extended["issues"]
                    edition["total_issues"] = (
                        extended.get("total_issues") or len(extended["issues"])
                    )
                    if not edition.get("image"):
                        edition["image"] = extended.get("image", "")
    return edition
