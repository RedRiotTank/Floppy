"""Tebeosfera (tebeosfera.com) Spanish comics catalogue provider.

Tebeosfera indexes Spanish comic issues, including their ISBN/ISSN barcodes.
Its search is a small session-backed AJAX endpoint, so this provider keeps
requests deliberately small, caches parsed responses and never fails a search
page when the catalogue is unavailable.
"""

import logging
import re
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.cache import cache
from app import cache_policy

from app import helpers, identifiers
from app.models import MediaTypes, Sources
from app.providers import services

logger = logging.getLogger(__name__)

BASE_URL = "https://www.tebeosfera.com"
AJAX_URL = f"{BASE_URL}/neko/php/ajax/megaAjax.php"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9",
}
_MISSING = "__tebeosfera_missing__"
_ROMAN_MONTHS = {
    "I": "01",
    "II": "02",
    "III": "03",
    "IV": "04",
    "V": "05",
    "VI": "06",
    "VII": "07",
    "VIII": "08",
    "IX": "09",
    "X": "10",
    "XI": "11",
    "XII": "12",
}
_PUBLISHER_SLUGS = (
    ("forum", "Forum"),
    ("deagostini", "Planeta-DeAgostini"),
    ("panini", "Panini Comics"),
    ("norma", "Norma Editorial"),
    ("planeta", "Planeta Cómics"),
    ("ecc", "ECC Ediciones"),
    ("glenat", "Glénat"),
    ("ivrea", "Editorial Ivrea"),
    ("mangaline", "MangaLine"),
    ("milkyway", "MilkyWay"),
)


def _digits(value):
    return re.sub(r"\D", "", str(value or ""))


def _clean_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _image_url(value):
    value = str(value or "").strip()
    if not value:
        return settings.IMG_NONE
    return urljoin(BASE_URL, value)


def _open_search_session():
    session = requests.Session()
    session.headers.update(HEADERS)
    # Tebeosfera only answers its AJAX catalogue from a session opened on the
    # site itself; the homepage sets the required cookie.
    session.get(f"{BASE_URL}/", timeout=15)
    return session


def _search_html(session, query, page=1, results_per_page=None):
    rpp = results_per_page or settings.PER_PAGE or 24
    path = f"{BASE_URL}/buscador/{quote(str(query), safe='')}/Numeros/"
    session.get(path, headers={"Referer": f"{BASE_URL}/"}, timeout=20)
    response = session.post(
        AJAX_URL,
        data={
            "action": "buscador_simple_numeros",
            "busqueda": str(query),
            "reg_ini": max(0, (int(page) - 1) * rpp),
            "rpp": rpp,
        },
        headers={
            "X-Requested-With": "XMLHttpRequest",
            "Referer": path,
        },
        timeout=20,
    )
    response.raise_for_status()
    return response.text


def _parse_search_results(html):
    """Parse Tebeosfera search result rows into result dictionaries."""
    if not html:
        return [], 0
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for row in soup.select(".linea_resultados"):
        link = row.select_one('a[href*="/numeros/"]')
        if not link:
            continue
        href = link.get("href") or ""
        media_id = href.rstrip("/").split("/")[-1].removesuffix(".html")
        if not media_id:
            continue
        image = ""
        cover_link = row.select_one("a.highslide[href]") or row.find("img")
        if cover_link is not None:
            image = cover_link.get("href") or cover_link.get("src") or ""
        title = _clean_text(link.get_text(" ", strip=True))
        if image and "/R-100_" in image:
            image = image.replace("/R-100_", "/")
        rows.append(
            {
                "media_id": media_id,
                "title": title or media_id,
                "image": _image_url(image),
            },
        )
    total_match = soup.select_one("#span_total_T3_numeros")
    total = 0
    if total_match:
        digits = _digits(total_match.get_text(" ", strip=True))
        total = int(digits) if digits else len(rows)
    if not total:
        total = len(rows)
    return rows, total


def _search_rows(query, page=1, results_per_page=None):
    with services.interactive_request_scope():
        session = _open_search_session()
        html = _search_html(
            session,
            query,
            page=page,
            results_per_page=results_per_page,
        )
    return _parse_search_results(html)


def _issue_number_from_title(title):
    base = re.split(r"\s*:\s*", str(title or ""), maxsplit=1)[0]
    match = re.search(r"(\d+)\s*$", base)
    if not match:
        return None
    number = int(match.group(1))
    return number if number > 0 else None


def _issue_slug_for_number(row, target_number):
    media_id = str(row.get("media_id") or "")
    if not re.search(r"_\d+$", media_id):
        return None
    return re.sub(r"_\d+$", f"_{target_number}", media_id)


def _parse_date(value):
    text = str(value or "")
    match = re.search(r"\b(\d{1,2})-([IVXLC]+)-(\d{4})\b", text)
    if match:
        day, month, year = match.groups()
        month_number = _ROMAN_MONTHS.get(month.upper())
        if month_number:
            return f"{year}-{month_number}-{int(day):02d}"
    match = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text)
    if match:
        day, month, year = match.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    match = re.search(r"\b(\d{4})\b", text)
    return match.group(1) if match else ""


def _publisher_from_slug(media_id):
    tokens = re.split(r"[_-]+", str(media_id or "").lower())
    for needle, label in _PUBLISHER_SLUGS:
        if needle in tokens:
            return label
    return ""


def _parse_issue_page(html, media_id):
    """Parse one Tebeosfera issue page into provider metadata."""
    soup = BeautifulSoup(html, "html.parser")
    og_title = ""
    og_image = ""
    for meta in soup.find_all("meta"):
        prop = (meta.get("property") or "").lower()
        if prop == "og:title" and not og_title:
            og_title = _clean_text(meta.get("content"))
        elif prop == "og:image" and not og_image:
            og_image = _clean_text(meta.get("content"))
    title = og_title
    if not title and soup.title:
        title = _clean_text(soup.title.get_text(" ", strip=True)).split(
            " - Ficha",
            1,
        )[0]
    if not title:
        return None

    page_text = _clean_text(soup.get_text(" ", strip=True))
    dato_texts = [_clean_text(node.get_text(" ", strip=True)) for node in soup.select(".dato")]
    joined_datos = " \n ".join(dato_texts)

    issue_number = None
    volume_name = ""
    collection_total = None
    for value in dato_texts:
        match = re.search(
            r"N[ºo]\s*([^\s(]+).*?\bde\s+(.+?)(?:\s*\[|$)",
            value,
        )
        if match:
            issue_number = match.group(1).strip()
            volume_name = match.group(2).strip(" ,.-")
            total_match = re.search(r"\[de\s*(\d+)\]", value)
            if total_match:
                collection_total = int(total_match.group(1))
            break
    if issue_number is None:
        trailing = re.search(r"(\d+)\s*$", title)
        if trailing:
            issue_number = trailing.group(1)
    if not volume_name:
        volume_name = re.sub(r"\s+\d+\s*$", "", title).strip() or title

    cover_date = _parse_date(joined_datos)
    barcode_match = re.search(r"(?:ISBN|ISSN)\s*:\s*([0-9Xx-]+)", page_text)
    barcode = _digits(barcode_match.group(1)) if barcode_match else ""
    legal_deposit = identifiers.extract_legal_deposit(page_text)

    format_match = re.search(r"Formato:\s*(.*?)\s+Tamaño:", page_text)
    format_value = format_match.group(1).strip() if format_match else ""
    pages_match = re.search(r"Paginación:\s*(\d+)\s*p", page_text)
    pages = int(pages_match.group(1)) if pages_match else None

    synopsis_node = soup.select_one(".T3WISIWISI")
    synopsis = (
        _clean_text(synopsis_node.get_text(" ", strip=True))
        if synopsis_node
        else ""
    )
    image = og_image
    if not image:
        cover = soup.select_one("#img_principal")
        if cover is not None:
            image = cover.get("src") or ""
    image = _image_url(image)

    authors = []
    for row in soup.select(".tab_datos"):
        role_node = row.select_one(".tab_subtitulo")
        role_text = _clean_text(role_node.get_text(" ", strip=True)) if role_node else ""
        if any(
            word in role_text.lower()
            for word in ("guion", "dibuj", "ilustrad", "portad", "autor", "traduc", "rotul")
        ):
            for link in row.find_all("a", href=True):
                name = _clean_text(link.get_text(" ", strip=True))
                if name and name not in authors:
                    authors.append(name)

    publisher = _publisher_from_slug(media_id)
    publisher_match = re.search(
        r"\b(Panini\w*|Norma\w*|Planeta(?:[- ]?DeAgostini)?\w*|Forum|ECC\w*|"
        r"Glénat|Glenat|Ivrea|MangaLine|MilkyWay|DeAgostini)\b",
        page_text,
        re.IGNORECASE,
    )
    if publisher_match:
        publisher = identifiers.canonical_publisher(
            publisher or _clean_text(publisher_match.group(1)),
        )
    elif publisher:
        publisher = identifiers.canonical_publisher(publisher)

    details = {
        "issue_number": str(issue_number or ""),
        "volume_name": volume_name,
        "collection_name": volume_name,
        "collection_number": str(issue_number or ""),
        "collection_total": collection_total,
        "cover_date": cover_date,
        "year": cover_date[:4] if cover_date else "",
        "format": format_value,
        "number_of_pages": pages,
        "publisher": publisher,
        "legal_deposit": legal_deposit,
        "isbn": [barcode] if barcode else [],
        "author": authors or None,
    }
    return {
        "media_id": media_id,
        "source": Sources.TEBEOSFERA.value,
        "source_url": f"{BASE_URL}/numeros/{media_id}.html",
        "media_type": MediaTypes.COMIC_ISSUE.value,
        "title": title,
        "max_progress": 1,
        "image": image,
        "synopsis": synopsis,
        "genres": None,
        "score": None,
        "score_count": None,
        "details": details,
        "_barcode": barcode,
    }


def _remember_barcode(media_id, barcode):
    if media_id and barcode:
        cache.set(f"tebeosfera_barcode_v1_{media_id}", str(barcode), 60 * 60 * 24)


def _get_issue_metadata(media_id, *, raise_errors=True):
    cache_key = f"tebeosfera_issue_v1_{media_id}"
    cached = cache.get(cache_key)
    if cached == _MISSING:
        if raise_errors:
            services.raise_not_found_error(
                Sources.TEBEOSFERA.value,
                media_id,
                "comic_issue",
            )
        return None
    if isinstance(cached, dict):
        return cached
    url = f"{BASE_URL}/numeros/{quote(str(media_id), safe='._-')}.html"
    try:
        response = requests.get(url, headers=HEADERS, timeout=25)
        response.raise_for_status()
    except Exception as error:
        logger.warning("Tebeosfera issue lookup failed for %s: %s", media_id, error)
        cache.set(cache_key, _MISSING, 60 * 60)
        if raise_errors:
            if isinstance(error, requests.RequestException) and getattr(
                error.response,
                "status_code",
                None,
            ) == 404:
                services.raise_not_found_error(
                    Sources.TEBEOSFERA.value,
                    media_id,
                    "comic_issue",
                )
            raise services.ProviderAPIError(Sources.TEBEOSFERA.value, error) from error
        return None
    metadata = _parse_issue_page(response.text, media_id)
    if metadata is not None and not metadata.get("_barcode"):
        remembered = cache.get(f"tebeosfera_barcode_v1_{media_id}")
        if remembered:
            metadata["_barcode"] = str(remembered)
            details = metadata.setdefault("details", {})
            isbns = details.get("isbn") or []
            if remembered not in isbns:
                details["isbn"] = [str(remembered), *isbns]
    if metadata is None:
        cache.set(cache_key, _MISSING, 60 * 60)
        if raise_errors:
            services.raise_not_found_error(
                Sources.TEBEOSFERA.value,
                media_id,
                "comic_issue",
                confirmed_absent=True,
            )
        return None
    cache.set(cache_key, metadata, 60 * 60 * 24)
    return metadata


def _public_issue_metadata(metadata):
    return {key: value for key, value in metadata.items() if not key.startswith("_")}


def _parse_title_hints(title, media_id=""):
    """Best-effort collection hints from a Tebeosfera search result title."""
    text = _clean_text(title)
    hints = {
        "collection_name": "",
        "collection_number": "",
        "publisher": _publisher_from_slug(media_id),
        "year": None,
        "legal_deposit": "",
        "collection_total": None,
    }
    legal = identifiers.extract_legal_deposit(text)
    if legal:
        hints["legal_deposit"] = legal
    line_match = re.search(
        r"N[ºo]\s*([^\s(]+).*?\bde\s+(.+?)(?:\s*\[de\s*(\d+)\])?$",
        text,
        re.IGNORECASE,
    )
    if line_match:
        hints["collection_number"] = identifiers.normalize_issue_number(
            line_match.group(1),
        )
        hints["collection_name"] = line_match.group(2).strip(" ,.-")
        if line_match.group(3):
            hints["collection_total"] = int(line_match.group(3))
        return hints
    structured = re.match(
        r"^(?P<name>.*?)\s*\((?P<year>\d{4}),\s*(?P<publisher>[^)]+)\)"
        r"(?P<rest>.*)$",
        text,
    )
    if structured:
        hints["collection_name"] = structured.group("name").strip()
        hints["year"] = int(structured.group("year"))
        hints["publisher"] = identifiers.canonical_publisher(
            structured.group("publisher"),
        )
        rest = structured.group("rest") or ""
        number_match = re.search(
            r"(?:^|\s|-)(\d{1,4})\s*(?::|$)|\((?P<bracket>\d{1,4})\)",
            rest,
        )
        if number_match:
            number = number_match.group("bracket") or number_match.group(1)
            if number:
                hints["collection_number"] = identifiers.normalize_issue_number(
                    number,
                )
    return hints


def _search_result_from_row(row, metadata=None):
    title = metadata.get("title") if metadata else row.get("title")
    image = metadata.get("image") if metadata else row.get("image")
    details = (metadata or {}).get("details") or {}
    hints = _parse_title_hints(title or row.get("title"), row.get("media_id"))
    year = None
    if details.get("cover_date"):
        match = re.search(r"\b(\d{4})\b", str(details.get("cover_date")))
        year = int(match.group(1)) if match else None
    if year is None:
        year = hints.get("year")
    publisher = details.get("publisher") or hints.get("publisher") or ""
    return {
        "media_id": row["media_id"],
        "source": Sources.TEBEOSFERA.value,
        "media_type": MediaTypes.COMIC_ISSUE.value,
        "title": title or row["title"],
        "image": image or settings.IMG_NONE,
        "year": year,
        "collection_name": details.get("collection_name")
        or details.get("volume_name")
        or hints.get("collection_name")
        or "",
        "collection_number": details.get("collection_number")
        or hints.get("collection_number")
        or "",
        "collection_total": details.get("collection_total")
        or hints.get("collection_total"),
        "publisher": identifiers.canonical_publisher(publisher) if publisher else "",
        "legal_deposit": details.get("legal_deposit")
        or hints.get("legal_deposit")
        or "",
    }


def _resolve_issn_barcode(barcode):
    """Resolve an ISSN+issue barcode to a Tebeosfera issue search result."""
    ean = str(barcode.get("ean") or "")
    addon = str(barcode.get("addon") or "")
    full = f"{ean}{addon}" if addon else ean
    try:
        rows, _total = _search_rows(full, 1, results_per_page=100)
    except Exception as error:
        logger.warning("Tebeosfera barcode search failed for %s: %s", full, error)
        return None
    if rows:
        _remember_barcode(rows[0]["media_id"], full)
        return _search_result_from_row(rows[0])

    if not addon or barcode.get("issue") is None:
        return None
    try:
        ean_rows, _total = _search_rows(ean, 1, results_per_page=100)
    except Exception as error:
        logger.warning("Tebeosfera ISSN search failed for %s: %s", ean, error)
        return None
    numbered = [
        (number, row)
        for row in ean_rows
        if (number := _issue_number_from_title(row.get("title"))) is not None
    ]
    if not numbered:
        return None
    min_issue = min(number for number, _row in numbered)
    target_issue = min_issue + int(barcode["issue"]) - 1
    ordered_rows = [
        row for _number, row in numbered if _issue_slug_for_number(row, target_issue)
    ]
    if not ordered_rows:
        ordered_rows = [row for _number, row in numbered]
    for row in ordered_rows:
        slug = _issue_slug_for_number(row, target_issue)
        if not slug:
            continue
        metadata = _get_issue_metadata(slug, raise_errors=False)
        if not metadata:
            continue
        page_barcode = _digits(metadata.get("_barcode"))
        metadata_issue = str(
            (metadata.get("details") or {}).get("issue_number")
            or _issue_number_from_title(metadata.get("title"))
            or "",
        )
        barcode_matches = page_barcode in ("", ean, full)
        issue_matches = metadata_issue == str(target_issue)
        if barcode_matches and issue_matches:
            _remember_barcode(slug, full)
            metadata["_barcode"] = full
            details = metadata.setdefault("details", {})
            isbns = details.get("isbn") or []
            if full not in isbns:
                details["isbn"] = [full, *isbns]
            result_row = {
                "media_id": slug,
                "title": metadata.get("title") or row.get("title") or slug,
                "image": metadata.get("image") or settings.IMG_NONE,
            }
            return _search_result_from_row(result_row, metadata)
    return None


def search(query, page, media_type=MediaTypes.COMIC_ISSUE.value):
    """Search Tebeosfera issues by title or ISBN/ISSN barcode."""
    per_page = settings.PER_PAGE or 24
    cache_key = (
        f"search_{Sources.TEBEOSFERA.value}_{media_type}_{query}_{page}"
    )
    cached = cache_policy.get(cache_key)
    if cached is not None:
        return cached

    barcode = services._normalize_barcode_candidate(query)
    results = []
    total = 0
    if barcode and barcode.get("kind") == "issn":
        if page == 1:
            result = _resolve_issn_barcode(barcode)
            if result:
                results = [result]
                total = 1
    elif barcode and barcode.get("kind") == "isbn":
        if page == 1:
            try:
                rows, total = _search_rows(barcode["isbn"], 1)
            except Exception as error:
                logger.warning(
                    "Tebeosfera ISBN search failed for %s: %s",
                    barcode["isbn"],
                    error,
                )
                rows, total = [], 0
            for row in rows:
                _remember_barcode(row["media_id"], barcode["isbn"])
            results = [_search_result_from_row(row) for row in rows]
    else:
        try:
            rows, total = _search_rows(query, page)
        except Exception as error:
            logger.warning(
                "Tebeosfera search failed for %s: %s",
                query,
                error,
            )
            rows, total = [], 0
        results = [
            _search_result_from_row(row)
            for row in rows[:per_page]
        ]

    data = helpers.format_search_response(page, per_page, total, results)
    cache_policy.set(cache_key, data, 60 * 60)
    return data


def comic_issue(media_id, user=None):
    """Return metadata for one Tebeosfera comic issue."""
    metadata = _get_issue_metadata(media_id)
    return _public_issue_metadata(metadata)


def comic(media_id, user=None):
    """Return Tebeosfera issue metadata adapted to a single-issue comic."""
    issue = comic_issue(media_id, user=user)
    number = (issue.get("details") or {}).get("issue_number") or "1"
    title = (issue.get("details") or {}).get("volume_name") or issue.get("title")
    issue_row = {
        "media_id": media_id,
        "source": Sources.TEBEOSFERA.value,
        "media_type": MediaTypes.COMIC_ISSUE.value,
        "title": issue.get("title") or title,
        "issue_number": str(number),
        "cover_date": (issue.get("details") or {}).get("cover_date") or "",
        "image": issue.get("image") or settings.IMG_NONE,
        "image_large": issue.get("image") or settings.IMG_NONE,
        "isbn": next(
            iter((issue.get("details") or {}).get("isbn") or []),
            "",
        ),
    }
    details = issue.get("details") or {}
    return {
        **issue,
        "media_type": MediaTypes.COMIC.value,
        "title": title or issue.get("title") or "",
        "collection_name": details.get("collection_name")
        or details.get("volume_name")
        or title
        or "",
        "collection_number": str(
            details.get("collection_number") or number or "",
        ),
        "collection_total": details.get("collection_total"),
        "legal_deposit": details.get("legal_deposit") or "",
        "max_progress": None,
        "issues": [issue_row],
        "last_issue_id": media_id,
        "last_issue_number": str(number),
    }
