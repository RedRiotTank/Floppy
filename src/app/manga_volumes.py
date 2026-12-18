import difflib
import hashlib
import logging
import re
import unicodedata
from urllib.parse import quote, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.cache import cache

from app.models import MediaTypes, Sources
from app.providers import services

logger = logging.getLogger(__name__)

LISTADO_MANGA_BASE_URL = "https://www.listadomanga.es"
LISTADO_MANGA_CDN_URL = "https://cdn.listadomanga.es"
LISTADO_MANGA_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9",
}
SEARCH_URL = "https://openlibrary.org/search.json"
SEARCH_FIELDS = "title,publisher,cover_i,isbn,first_publish_year,key,author_name"
HEADERS = {"User-Agent": "Yamtrack/1.0 (github@fuzzygrim.com)"}
CACHE_TIMEOUT = 60 * 60 * 24
MAX_PAGES = 5
PAGE_SIZE = 100
MAX_VOLUME_NUMBER = 999
SIMILARITY_THRESHOLD = 0.84
MIN_SIMILAR_TOKEN_LENGTH = 5
MIN_COLLECTION_TOKEN_SCORE = 0.6
MIN_QUERY_TOKEN_LENGTH = 3
MAX_LISTADO_COLLECTIONS = 10
LANGUAGE_TOKENS = {"castellano", "catalan", "catala"}
NORMA_BASE_URL = "https://www.normaeditorial.com"
NORMA_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9",
}
PANINI_BASE_URL = "https://www.panini.es"
PANINI_SEARCH_URL = f"{PANINI_BASE_URL}/shp_esp_es/catalogsearch/result/"
PANINI_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept-Language": "es-ES,es;q=0.9",
}
PANINI_PAGE_SIZE = 36
MAX_PANINI_PAGES = 4
MAX_HARDCOVER_PAGES = 2
PANINI_VARIANT_WORDS = {
    "alternativa",
    "cofre",
    "dorada",
    "especial",
    "figura",
    "limitada",
    "pack",
    "postal",
    "postales",
}
PRODUCT_STOP_WORDS = {
    "castellano",
    "catalan",
    "catala",
    "comic",
    "comics",
    "de",
    "del",
    "ed",
    "edicion",
    "edicio",
    "editorial",
    "el",
    "en",
    "la",
    "manga",
    "norma",
    "panini",
    "tomo",
    "vol",
    "volume",
}

PAREN_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]")
VOLUME_RE = re.compile(
    r"\b(?:vol(?:ume)?|tomo|tom|band|bd|n|no|num|number|#)\b\.?\s*[:#-]?\s*(\d{1,3})\b",
    re.IGNORECASE,
)
TRAILING_NUMBER_RE = re.compile(r"[\s,:#-]+(\d{1,3})\s*$")

EDITION_WORDS = {
    "maximum",
    "max",
    "maximun",
    "maximo",
    "maxima",
    "deluxe",
    "edition",
    "edicion",
    "reedicion",
    "reissue",
    "kanzenban",
    "perfect",
    "omnibus",
    "integral",
    "collection",
    "coleccion",
    "completa",
    "complete",
    "ultimate",
    "special",
    "especial",
    "nueva",
    "nuevo",
    "new",
    "manga",
    "comic",
    "comics",
    "panini",
    "norma",
    "mangaline",
    "glenat",
    "edt",
    "ivrea",
    "planeta",
    "milkyway",
    "master",
    "castellano",
    "catalan",
    "catala",
    "serie",
    "series",
    "part",
    "parte",
    "book",
    "books",
    "libro",
    "tomos",
    "volume",
    "vol",
    "tomo",
}

EDITION_ALIASES = {
    "maximun": "maximum",
    "maximo": "maximum",
    "maxima": "maximum",
    "edicion": "edition",
    "coleccion": "collection",
    "completa": "complete",
    "nueva": "new",
    "nuevo": "new",
    "especial": "special",
    "comics": "comics",
}

DISPLAY_OVERRIDES = {
    "reedicion": "Reedición",
    "maximun": "Maximum",
    "maximum": "Maximum",
    "max": "Max",
    "edicion": "Edición",
    "coleccion": "Colección",
    "comics": "Comics",
    "panini": "Panini",
}

PUBLISHER_PATTERNS = (
    ("panini", "Panini Comics"),
    ("dark horse", "Dark Horse Comics"),
    ("planeta", "Planeta Cómic"),
    ("norma", "Norma Editorial"),
    ("mangaline", "MangaLine"),
    ("ivrea", "Editorial Ivrea"),
    ("viz", "VIZ Media"),
    ("kodansha", "Kodansha"),
    ("yen press", "Yen Press"),
    ("glenat", "Glénat"),
)


def edition_id_for(base_norm, publisher):
    """Return the stable 12-character id of an edition."""
    group_key = f"{base_norm}|{publisher.lower()}"
    return hashlib.sha256(group_key.encode()).hexdigest()[:12]


def tokens_similar(first, second):
    """Return True when two title tokens are equal or a likely typo variant."""
    if first == second:
        return True
    if min(len(first), len(second)) < MIN_SIMILAR_TOKEN_LENGTH:
        return False
    return difflib.SequenceMatcher(None, first, second).ratio() >= SIMILARITY_THRESHOLD


def normalize(value):
    """Return a lowercase ASCII alphanumeric string for comparisons."""
    value = unicodedata.normalize("NFKD", str(value))
    value = value.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def canonical_publisher(publishers):
    """Return a clean, grouped publisher name for a document."""
    if isinstance(publishers, str):
        publishers = [publishers]
    cleaned = [str(p).strip() for p in (publishers or []) if str(p).strip()]
    lowered = [p.lower() for p in cleaned]
    for needle, label in PUBLISHER_PATTERNS:
        if any(needle in publisher for publisher in lowered):
            return label
    return cleaned[0] if cleaned else "Unknown"


def parse_volume_title(title, manga_title):
    """Parse a volume number and edition title from a book title.

    Returns ``(number, base_display, base_normalized)`` or ``None`` when the
    title does not look like a volume of ``manga_title``.
    """
    raw_title = (title or "").strip()
    if not raw_title:
        return None

    cleaned = PAREN_RE.sub(" ", raw_title)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    primary = cleaned.split(":", 1)[0].strip()

    match = VOLUME_RE.search(primary) or TRAILING_NUMBER_RE.search(primary)
    if not match:
        return None
    if match.re is TRAILING_NUMBER_RE:
        base_display = primary[: match.start()].strip(" ,;:.-")
    else:
        base_display = (primary[: match.start()] + primary[match.end() :]).strip(
            " ,;:.-",
        )
    base_display = re.sub(r"\s+", " ", base_display).strip(" ,;:.-")
    if not base_display:
        return None

    number = int(match.group(1))
    if number < 0 or number > MAX_VOLUME_NUMBER:
        return None

    title_tokens = normalize(manga_title).split()
    base_tokens = normalize(base_display).split()
    if not title_tokens or not base_tokens:
        return None

    canonical_tokens = []
    matched_title_tokens = set()
    for token in base_tokens:
        matched = next(
            (
                title_token
                for title_token in title_tokens
                if tokens_similar(token, title_token)
            ),
            None,
        )
        if matched:
            matched_title_tokens.add(matched)
            canonical_tokens.append(matched)
        else:
            canonical_tokens.append(EDITION_ALIASES.get(token, token))

    if matched_title_tokens != set(title_tokens):
        return None
    if any(
        token not in title_tokens and token not in EDITION_WORDS
        for token in canonical_tokens
    ):
        return None

    base_norm = " ".join(canonical_tokens)
    display_tokens = [
        DISPLAY_OVERRIDES.get(token, token.title()) for token in canonical_tokens
    ]
    canonical_display = " ".join(display_tokens)
    return number, canonical_display, base_norm


def _token_similarity(first, second):
    """Return a normalized similarity score for two title tokens."""
    if first == second:
        return 1.0
    if min(len(first), len(second)) < MIN_SIMILAR_TOKEN_LENGTH:
        return 0.0
    return difflib.SequenceMatcher(None, first, second).ratio()


def collection_title_score(collection_title, manga_title):
    """Return how strongly a Listado Manga collection matches a series."""
    title_tokens = normalize(manga_title).split()
    base_title = PAREN_RE.sub(" ", collection_title)
    collection_tokens = normalize(base_title).split()
    if not collection_tokens:
        collection_tokens = normalize(collection_title).split()
    if not title_tokens or not collection_tokens:
        return 0.0

    matched_indexes = set()
    match_total = 0.0
    for title_token in title_tokens:
        best_score = 0.0
        best_index = None
        for index, collection_token in enumerate(collection_tokens):
            if index in matched_indexes:
                continue
            score = _token_similarity(title_token, collection_token)
            if score > best_score:
                best_score = score
                best_index = index
        if best_score < MIN_COLLECTION_TOKEN_SCORE or best_index is None:
            return 0.0
        matched_indexes.add(best_index)
        match_total += best_score

    match_ratio = match_total / len(title_tokens)
    leftover = [
        token
        for index, token in enumerate(collection_tokens)
        if index not in matched_indexes
        and token not in EDITION_WORDS
        and token not in LANGUAGE_TOKENS
    ]
    return match_ratio / (1 + (len(leftover) * 0.5))


def collection_title_matches(collection_title, manga_title):
    """Return whether a Listado Manga collection title belongs to a series."""
    return collection_title_score(collection_title, manga_title) > 0


def collection_edition_base(collection_title):
    """Return a canonical base title for stable Listado Manga edition ids.

    Parenthetical edition qualifiers come first so Spanish collection names
    like ``Berserk (Maximum)`` share ids with legacy titles like
    ``MAXIMUM BERSERK``. Default Spanish language tags are omitted, while
    other languages stay part of the id so they remain separate editions.
    """
    raw_title = str(collection_title or "").strip()
    base_title = PAREN_RE.sub(" ", raw_title)
    base_tokens = normalize(base_title).split()
    if not base_tokens:
        base_tokens = normalize(raw_title).split()

    qualifier_tokens = []
    for match in re.finditer(r"\(([^)]*)\)|\[([^\]]*)\]", raw_title):
        qualifier = match.group(1) or match.group(2) or ""
        qualifier_tokens.extend(normalize(qualifier).split())

    edition_tokens = []
    language_tokens = []
    subtitle_tokens = []
    for word in qualifier_tokens:
        if word in LANGUAGE_TOKENS:
            if word != "castellano":
                language_tokens.append(word)
        elif word in EDITION_WORDS:
            edition_tokens.append(EDITION_ALIASES.get(word, word))
        else:
            subtitle_tokens.append(word)
    return " ".join(
        edition_tokens + base_tokens + subtitle_tokens + language_tokens,
    )


def build_editions(manga_title, docs):
    """Build grouped volume editions from Open Library search documents."""
    editions = {}
    for doc in docs:
        title = doc.get("title") or ""
        parsed = parse_volume_title(title, manga_title)
        if not parsed:
            continue
        number, base_display, base_norm = parsed
        publisher = canonical_publisher(doc.get("publisher"))
        edition_id = edition_id_for(base_norm, publisher)
        edition = editions.setdefault(
            edition_id,
            {
                "id": edition_id,
                "title": base_display,
                "publisher": publisher,
                "volumes": {},
            },
        )

        cover_id = doc.get("cover_i")
        image = (
            f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"
            if cover_id
            else settings.IMG_NONE
        )
        isbns = doc.get("isbn") or []
        if isinstance(isbns, str):
            isbns = [isbns]
        volume = {
            "number": number,
            "title": title.strip(),
            "image": image,
            "publisher": publisher,
            "isbn": str(isbns[0]) if isbns else "",
            "first_publish_year": doc.get("first_publish_year"),
        }
        existing = edition["volumes"].get(number)
        if existing is None or (
            existing["image"] == settings.IMG_NONE and image != settings.IMG_NONE
        ):
            edition["volumes"][number] = volume

    result = []
    for edition in editions.values():
        volumes = [edition["volumes"][number] for number in sorted(edition["volumes"])]
        if not volumes:
            continue
        publisher = edition["publisher"]
        label = (
            f"{edition['title']} · {publisher}"
            if publisher and publisher != "Unknown"
            else edition["title"]
        )
        result.append(
            {
                "id": edition["id"],
                "label": label,
                "title": edition["title"],
                "publisher": publisher,
                "volumes": volumes,
            },
        )
    return result


def _extract_publisher(soup):
    """Read the Spanish publisher from a Listado Manga collection page."""
    info = soup.select_one(".datos-bibliograficos")
    if not info:
        return "Unknown"
    for block in info.find_all("div", recursive=False):
        dt = block.find("dt")
        dd = block.find("dd")
        if dt and dd and dt.get_text(" ", strip=True) == "Editorial española":
            link = dd.find("a")
            value = (
                link.get_text(" ", strip=True) if link else dd.get_text(" ", strip=True)
            )
            return canonical_publisher(value)
    return "Unknown"


def _find_edited_numbers_section(soup):
    """Return the Listado Manga section listing published volumes."""
    for candidate in soup.find_all("section", class_="seccion-portadas"):
        heading = candidate.find("h2")
        if heading and heading.get_text(" ", strip=True) == "Números editados":
            return candidate
    return None


def _volume_number(card):
    """Return the numeric volume number from a Listado Manga card."""
    badge = card.select_one(".insignia-numero")
    if not badge:
        return None
    match = re.search(r"\d+", badge.get_text(" ", strip=True))
    if not match:
        return None
    number = int(match.group())
    if number < 0 or number > MAX_VOLUME_NUMBER:
        return None
    return number


def _volume_cover_and_title(card, collection_title, number):
    """Return the cover URL and title from a Listado Manga volume card."""
    img = card.find("img", class_="portada")
    if img and img.get("src"):
        return img["src"], (img.get("alt") or "").strip()

    censored = card.select_one(".portada[data-imagen]")
    image = settings.IMG_NONE
    title = ""
    if censored:
        filename = censored.get("data-imagen")
        if filename:
            image = f"{LISTADO_MANGA_CDN_URL}/{filename}"
        title = (censored.get("data-alt") or "").strip()
    return image, title or f"{collection_title} nº {number}"


def _parse_collection_page(text, fallback_title):
    """Parse one Listado Manga collection page into a volume edition."""
    soup = BeautifulSoup(text, "html.parser")
    h1 = soup.find("h1")
    collection_title = h1.get_text(" ", strip=True) if h1 else fallback_title
    publisher = _extract_publisher(soup)
    section = _find_edited_numbers_section(soup)
    if section is None:
        return None

    volumes = {}
    for card in section.select("li.tarjeta-portada.tarjeta-numero"):
        number = _volume_number(card)
        if number is None or number in volumes:
            continue
        image, title = _volume_cover_and_title(card, collection_title, number)
        volumes[number] = {
            "number": number,
            "title": title,
            "image": image,
            "publisher": publisher,
            "isbn": "",
            "first_publish_year": None,
        }

    if not volumes:
        return None

    base_norm = collection_edition_base(collection_title)
    edition_id = edition_id_for(base_norm, publisher)
    label = (
        f"{collection_title} · {publisher}"
        if publisher and publisher != "Unknown"
        else collection_title
    )
    return {
        "id": edition_id,
        "label": label,
        "title": collection_title,
        "publisher": publisher,
        "volumes": [volumes[number] for number in sorted(volumes)],
    }


def _listado_search_candidates(soup, title):
    """Extract matching Listado Manga collection links from search results."""
    scored = []
    seen = set()
    for card in soup.select("li.tarjeta-coleccion"):
        link = card.find("a", href=lambda href: href and "/coleccion/" in href)
        if not link:
            continue
        href = link["href"]
        paragraph = card.find("p")
        title_link = paragraph.find("a") if paragraph else None
        name = title_link.get_text(" ", strip=True) if title_link else ""
        if not name:
            image = card.find("img")
            name = image.get("alt", "") if image else ""
        if not name or href in seen:
            continue
        score = collection_title_score(name, title)
        if score <= 0:
            continue
        seen.add(href)
        scored.append((score, href, name))
    if not scored:
        return []
    best_score = max(score for score, _href, _name in scored)
    threshold = best_score * 0.85
    matches = [(href, name) for score, href, name in scored if score >= threshold]
    matches.sort(
        key=lambda match: collection_title_score(match[1], title),
        reverse=True,
    )
    return matches[:MAX_LISTADO_COLLECTIONS]


def _fetch_listado_collection(session, href, name):
    """Fetch and parse one Listado Manga collection page."""
    try:
        response = session.get(
            f"{LISTADO_MANGA_BASE_URL}{href}",
            headers=LISTADO_MANGA_HEADERS,
            timeout=20,
        )
        response.raise_for_status()
    except Exception as exc:
        logger.warning(
            "Failed to fetch Listado Manga collection %s: %s",
            href,
            exc,
        )
        return None
    return _parse_collection_page(response.text, name)


def fetch_listadomanga_editions(title):
    """Fetch Spanish editions and volumes from Listado Manga."""
    if not title:
        return []
    session = requests.Session()
    try:
        search = session.get(
            f"{LISTADO_MANGA_BASE_URL}/buscar",
            params={"q": title},
            headers=LISTADO_MANGA_HEADERS,
            timeout=20,
        )
        search.raise_for_status()
    except Exception as exc:
        logger.warning("Failed to search Listado Manga for %s: %s", title, exc)
        return []

    soup = BeautifulSoup(search.text, "html.parser")
    candidates = _listado_search_candidates(soup, title)
    editions = []
    for href, name in candidates:
        edition = _fetch_listado_collection(session, href, name)
        if edition:
            editions.append(edition)
    return editions


def fetch_openlibrary_editions(title):
    """Fetch editions from Open Library as a fallback."""
    docs = []
    seen = set()

    def add_docs(page_docs):
        for doc in page_docs:
            key = (
                doc.get("key"),
                doc.get("title"),
                tuple(doc.get("isbn") or []),
            )
            if key in seen:
                continue
            seen.add(key)
            docs.append(doc)

    try:
        for page in range(1, MAX_PAGES + 1):
            data = services.api_request(
                Sources.OPENLIBRARY.value,
                "GET",
                SEARCH_URL,
                params={
                    "title": title,
                    "page": page,
                    "limit": PAGE_SIZE,
                    "fields": SEARCH_FIELDS,
                },
                headers=HEADERS,
            )
            page_docs = data.get("docs", [])
            add_docs(page_docs)
            total = data.get("numFound", 0)
            if len(page_docs) < PAGE_SIZE or len(docs) >= total:
                break
    except Exception as exc:
        logger.warning("Failed to fetch Open Library volumes for %s: %s", title, exc)
        if not docs:
            return []
    return build_editions(title, docs)


def get_manga_editions(title, user=None):
    """Fetch and group available editions/volumes for a manga title."""
    if not title:
        return []

    title_hash = hashlib.sha256(normalize(title).encode()).hexdigest()
    cache_key = f"manga_volumes_v6_{title_hash}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    editions = fetch_listadomanga_editions(title)
    if not editions:
        editions = fetch_openlibrary_editions(title)
    editions.sort(key=lambda edition: (-len(edition["volumes"]), edition["label"]))
    cache.set(cache_key, editions, CACHE_TIMEOUT)
    return editions


def select_edition(editions, requested_id=None, saved_ids=None):
    """Pick the edition to display for a manga detail page."""
    if not editions:
        return None

    if requested_id:
        for edition in editions:
            if edition["id"] == requested_id:
                return edition

    owned_editions = [
        edition for edition in editions if edition.get("owned_count", 0) > 0
    ]
    if owned_editions:
        return max(
            owned_editions,
            key=lambda edition: (
                edition.get("owned_count", 0),
                edition.get("saved_count", 0),
                len(edition["volumes"]),
            ),
        )

    for saved_id in saved_ids or []:
        for edition in editions:
            if edition["id"] == saved_id:
                return edition

    return max(
        editions,
        key=lambda edition: (
            len(edition["volumes"]),
            "catala" not in edition["label"].lower(),
            "castellano" in edition["label"].lower(),
            "panini" in edition["publisher"].lower(),
            edition["label"],
        ),
    )


def _is_catalan(value):
    """Return whether normalized text refers to the Catalan edition."""
    normalized = normalize(value)
    return "catala" in normalized or "catalan" in normalized


def _edition_cover_tokens(edition):
    """Return normalized title tokens used to match publisher products."""
    raw_title = edition.get("title") or edition.get("label") or ""
    base_tokens = normalize(PAREN_RE.sub(" ", raw_title)).split()
    if not base_tokens:
        base_tokens = normalize(raw_title).split()
    edition_tokens = []
    for match in re.finditer(r"\(([^)]*)\)|\[([^\]]*)\]", raw_title):
        qualifier = match.group(1) or match.group(2) or ""
        for word in normalize(qualifier).split():
            if word in EDITION_WORDS and word not in LANGUAGE_TOKENS:
                edition_tokens.extend([EDITION_ALIASES.get(word, word)])
    return {
        token
        for token in edition_tokens + base_tokens
        if token not in LANGUAGE_TOKENS and token not in PRODUCT_STOP_WORDS
    }


def _parse_product_volume(title):
    """Parse a publisher product title into a volume number and base tokens."""
    cleaned = PAREN_RE.sub(" ", title or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    match = VOLUME_RE.search(cleaned) or TRAILING_NUMBER_RE.search(cleaned)
    if not match:
        return None
    number = int(match.group(1))
    if number < 0 or number > MAX_VOLUME_NUMBER:
        return None
    base = (cleaned[: match.start()] + " " + cleaned[match.end() :]).strip()
    tokens = {
        token for token in normalize(base).split() if token not in PRODUCT_STOP_WORDS
    }
    return number, tokens


def _fetch_norma_albums(query):
    """Fetch Norma Editorial search albums for a query."""
    encoded_query = quote(query, safe="")
    session = requests.Session()
    try:
        page = session.get(
            f"{NORMA_BASE_URL}/buscador/{encoded_query}",
            headers=NORMA_HEADERS,
            timeout=20,
        )
        page.raise_for_status()
        token_match = re.search(
            r'id="buscando"[^>]*data-token="([^"]+)"',
            page.text,
        )
        if not token_match:
            return []
        token = quote(token_match.group(1), safe="")
        response = session.get(
            f"{NORMA_BASE_URL}/solr/{token}/{encoded_query}",
            headers={
                **NORMA_HEADERS,
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json",
                "Referer": page.url,
            },
            timeout=20,
        )
        response.raise_for_status()
        return response.json().get("album") or []
    except Exception as exc:
        logger.warning("Failed to fetch Norma covers for %s: %s", query, exc)
        return []


def _norma_album_cover(album, query, edition_tokens, catalan_edition):
    """Return a matching volume number and cover URL for a Norma album."""
    raw_title = (album.get("titulo") or "").strip()
    slug = album.get("slug") or ""
    if not raw_title:
        return None
    if _is_catalan(f"{raw_title} {slug}") != catalan_edition:
        return None
    parsed = parse_volume_title(raw_title, query)
    if not parsed:
        return None
    number, _display, parsed_base = parsed
    parsed_tokens = {
        token
        for token in normalize(parsed_base).split()
        if token not in LANGUAGE_TOKENS and token not in PRODUCT_STOP_WORDS
    }
    if parsed_tokens != edition_tokens:
        return None
    image_path = album.get("imagen_big") or album.get("imagen") or ""
    if not image_path:
        return None
    return number, urljoin(NORMA_BASE_URL, image_path)


def fetch_norma_cover_images(edition):
    """Return high-quality Norma covers keyed by volume number."""
    if "norma" not in _extract_publisher_name(edition):
        return {}

    query = PAREN_RE.sub(" ", edition.get("title") or "").strip()
    if not query:
        query = edition.get("label") or ""
    albums = _fetch_norma_albums(query)
    edition_tokens = _edition_cover_tokens(edition)
    catalan_edition = _is_catalan(edition.get("title") or edition.get("label"))
    covers = {}
    for album in albums:
        match = _norma_album_cover(
            album,
            query,
            edition_tokens,
            catalan_edition,
        )
        if match:
            number, image = match
            covers[number] = image
    return covers


def _extract_publisher_name(edition):
    """Return the lower-cased publisher for an edition."""
    return (edition.get("publisher") or "").strip().lower()


def _panini_get(session, url, params=None):
    """Fetch a Panini URL while passing its simple Queue-it redirect."""
    response = session.get(
        url,
        params=params,
        headers=PANINI_HEADERS,
        timeout=25,
        allow_redirects=True,
    )
    if "queue-it.net" in response.url:
        match = re.search(
            r"document\.location\.href = decodeURIComponent\('([^']+)'\)",
            response.text,
        )
        if match:
            parsed = urlparse(response.url)
            redirect_url = f"{parsed.scheme}://{parsed.netloc}{unquote(match.group(1))}"
            response = session.get(
                redirect_url,
                headers={**PANINI_HEADERS, "Referer": response.url},
                timeout=25,
                allow_redirects=True,
            )
    response.raise_for_status()
    return response


def _panini_search_query(edition):
    """Build a Panini search query from the edition title."""
    raw_title = edition.get("title") or edition.get("label") or ""
    tokens = [
        token
        for token in normalize(raw_title).split()
        if token not in LANGUAGE_TOKENS and token not in PRODUCT_STOP_WORDS
    ]
    return " ".join(tokens)


def _panini_product_catalan(title, href):
    """Return whether a Panini product belongs to the Catalan edition."""
    raw = f"{title} {href}".lower()
    return "catal" in raw or "cat-es" in raw


def _panini_product_is_variant(title):
    """Return whether a Panini product title is an alternate/collector cover."""
    tokens = set(normalize(title).split())
    return bool(tokens & PANINI_VARIANT_WORDS)


def _match_panini_product(edition, title, href):
    """Return the volume number if a Panini product matches the edition."""
    if _panini_product_catalan(title, href) != _is_catalan(
        edition.get("title") or edition.get("label"),
    ):
        return None
    if _panini_product_is_variant(title):
        return None
    parsed = _parse_product_volume(title)
    if not parsed:
        return None
    number, product_tokens = parsed
    if product_tokens != _edition_cover_tokens(edition):
        return None
    return number


def _parse_panini_search_page(html, edition):
    """Extract matching Panini products and item count from a search page."""
    soup = BeautifulSoup(html, "html.parser")
    items = soup.select("li.product-item")
    products = []
    for item in items:
        title_link = item.select_one(
            "h3.product-item-name a.product-item-link",
        ) or item.select_one("a.product-item-link")
        if not title_link:
            continue
        title = title_link.get_text(" ", strip=True)
        href = title_link.get("href") or ""
        image_tag = item.select_one(
            "img.product-image-photo",
        ) or item.select_one("img")
        image = ""
        if image_tag:
            image = (
                image_tag.get("src")
                or image_tag.get("data-src")
                or image_tag.get("data-original")
                or ""
            )
            image = image.split("?", 1)[0]
        number = _match_panini_product(edition, title, href)
        if number is not None and image:
            products.append((number, urljoin(PANINI_BASE_URL, image)))
    return products, len(items)


def fetch_panini_cover_images(edition):
    """Return high-quality Panini covers keyed by volume number."""
    if "panini" not in _extract_publisher_name(edition):
        return {}
    query = _panini_search_query(edition)
    if not query:
        return {}
    wanted = {volume["number"] for volume in edition.get("volumes") or []}
    session = requests.Session()
    covers = {}
    try:
        for page in range(1, MAX_PANINI_PAGES + 1):
            params = {"q": query, "product_list_limit": PANINI_PAGE_SIZE}
            if page > 1:
                params["p"] = page
            response = _panini_get(session, PANINI_SEARCH_URL, params=params)
            products, item_count = _parse_panini_search_page(
                response.text,
                edition,
            )
            for number, image in products:
                if number in wanted and number not in covers:
                    covers[number] = image
            if wanted <= set(covers) or item_count < PANINI_PAGE_SIZE:
                break
    except Exception as exc:
        logger.warning("Failed to fetch Panini covers for %s: %s", query, exc)
        return covers
    return covers


def _hardcover_queries(edition):
    """Return sensible title queries for Hardcover cover fallback."""
    raw_title = edition.get("title") or edition.get("label") or ""
    outer = PAREN_RE.sub(" ", raw_title)
    outer = re.sub(r"\s+", " ", outer).strip()
    if not outer:
        return []
    parts = [
        re.sub(r"\s+", " ", part).strip()
        for part in re.split(r"\s+-\s+", outer)
        if part.strip()
    ]
    queries = []
    for candidate in parts if len(parts) > 1 else [outer]:
        if candidate not in queries:
            queries.append(candidate)
    return queries[:3]


def _title_volume_number(title):
    """Extract a volume number from a provider book title."""
    cleaned = PAREN_RE.sub(" ", title or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    match = VOLUME_RE.search(cleaned) or TRAILING_NUMBER_RE.search(cleaned)
    if not match:
        return None
    number = int(match.group(1))
    if number < 0 or number > MAX_VOLUME_NUMBER:
        return None
    return number


def _title_matches_query(title, query):
    """Check that a provider result title shares a significant query token."""
    query_tokens = {
        token
        for token in normalize(query).split()
        if token not in PRODUCT_STOP_WORDS and len(token) >= MIN_QUERY_TOKEN_LENGTH
    }
    if not query_tokens:
        return True
    title_tokens = set(normalize(title).split())
    return bool(query_tokens & title_tokens)


def _is_usable_cover(image):
    """Return whether a provider cover URL is a real, non-placeholder image."""
    return bool(
        image and image != settings.IMG_NONE and "themoviedb.org/assets" not in image,
    )


def fetch_hardcover_cover_images(edition, missing_numbers, user=None):
    """Fill missing covers using Yamtrack's Hardcover book provider."""
    missing = set(missing_numbers)
    if not missing:
        return {}
    covers = {}
    for query in _hardcover_queries(edition):
        for page in range(1, MAX_HARDCOVER_PAGES + 1):
            try:
                data = services.search(
                    MediaTypes.BOOK.value,
                    query,
                    page,
                    Sources.HARDCOVER.value,
                    user=user,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to fetch Hardcover fallback covers for %s: %s",
                    query,
                    exc,
                )
                break
            items = data.get("results") or []
            for item in items:
                title = item.get("title") or ""
                image = item.get("image") or ""
                if not _is_usable_cover(image) or not _title_matches_query(
                    title,
                    query,
                ):
                    continue
                number = _title_volume_number(title)
                if number in missing and number not in covers:
                    covers[number] = image
            if missing <= set(covers):
                return covers
            if not items or page * 24 >= data.get("total_results", 0):
                break
    return covers


def get_edition_cover_images(edition, user=None):
    """Resolve high-quality cover images for an edition and cache them."""
    edition_id = edition.get("id") or ""
    volume_count = len(edition.get("volumes") or [])
    cache_key = f"manga_covers_v3_{edition_id}_{volume_count}"
    cached = cache.get(cache_key)
    if cached is not None:
        return {int(number): image for number, image in cached.items()}

    publisher = _extract_publisher_name(edition)
    if "norma" in publisher:
        covers = fetch_norma_cover_images(edition)
    elif "panini" in publisher:
        covers = fetch_panini_cover_images(edition)
    else:
        covers = {}
    covers = {int(number): image for number, image in covers.items()}
    wanted = {volume["number"] for volume in edition.get("volumes") or []}
    missing = wanted - set(covers)
    if missing:
        covers.update(fetch_hardcover_cover_images(edition, missing, user=user))
    cache.set(cache_key, covers, CACHE_TIMEOUT if covers else 60 * 60)
    return covers
