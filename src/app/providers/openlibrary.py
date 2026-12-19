import asyncio
import logging
import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.core.cache import cache
from app import cache_policy

from app import helpers, request_timing
from app.models import MediaTypes, Sources
from app.providers import services

logger = logging.getLogger(__name__)

base_url = "https://openlibrary.org/api"
search_url = "https://openlibrary.org/search.json"
isbn_url = "https://openlibrary.org/isbn/{isbn}.json"
_ISBN_MISSING = "__openlibrary_isbn_missing__"


def handle_error(error):
    """Handle Open Library API errors."""
    raise services.ProviderAPIError(
        Sources.OPENLIBRARY.value,
        error,
    )


def search(query, page):
    """Search for books on Open Library."""
    cache_key = (
        f"search_{Sources.OPENLIBRARY.value}_{MediaTypes.BOOK.value}_{query}_{page}"
    )
    data = cache_policy.get(cache_key)

    if data is None:
        def fetch_response(search_query):
            params = {
                "q": search_query,
                "fields": "title,key,editions,editions.key,editions.cover_i,editions.title,first_publish_year",
                "limit": settings.PER_PAGE,
                "page": page,
            }
            try:
                return services.api_request(
                    Sources.OPENLIBRARY.value,
                    "GET",
                    search_url,
                    params=params,
                )
            except requests.RequestException as e:
                handle_error(e)

        response = fetch_response(query)
        if not _response_title_matches_query(response, query):
            for variant in _query_variants(query)[1:]:
                alt_response = fetch_response(variant)
                if alt_response.get("docs"):
                    response = alt_response
                    break

        results = []
        for doc in response.get("docs", []):
            if doc["editions"]["docs"] == []:
                continue

            top_edition = doc["editions"]["docs"][0]
            media_id = extract_openlibrary_id(top_edition["key"])
            title = doc["title"]
            edition_title = top_edition.get("title", title)

            if edition_title != title:
                result_title = f"{edition_title}: {title}"
            else:
                result_title = title

            results.append(
                {
                    "media_id": media_id,
                    "source": Sources.OPENLIBRARY.value,
                    "media_type": MediaTypes.BOOK.value,
                    "title": result_title,
                    "image": get_image_url(top_edition),
                    "year": doc.get("first_publish_year"),
                },
            )

        total_results = response["numFound"]
        data = helpers.format_search_response(
            page,
            settings.PER_PAGE,
            total_results,
            results,
        )

        cache_policy.set(cache_key, data)
    return data


def extract_openlibrary_id(path):
    """
    Extract the ID from an OpenLibrary path.

    Args:
        path (str): A path like '/works/OL123W'

    Returns:
        str: The extracted ID (e.g., 'OL123W')
    """
    if not path:
        return None

    # Handle both full URLs and path fragments
    return path.rstrip("/").split("/")[-1]


def get_image_url(doc):
    """Get the cover image URL for a book."""
    try:
        cover_id = doc["cover_i"]
        if cover_id:
            return f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"

    except KeyError:
        return settings.IMG_NONE


def _edition_title(record):
    """Return an edition title including its subtitle when present."""
    title = str(record.get("title") or "").strip()
    full_title = str(record.get("full_title") or "").strip()
    if full_title:
        return full_title
    subtitle = str(record.get("subtitle") or "").strip()
    if subtitle and subtitle.casefold() not in title.casefold():
        return f"{title}: {subtitle}"
    return title


def _isbn13_from_isbn10(isbn10):
    """Convert an ISBN-10 to its ISBN-13 form, or return an empty string."""
    value = re.sub(r"[^0-9Xx]", "", str(isbn10 or "")).upper()
    if len(value) != 10:
        return ""
    core = "978" + value[:9]
    total = sum((1 if index % 2 == 0 else 3) * int(digit) for index, digit in enumerate(core))
    check = (10 - total % 10) % 10
    return f"{core}{check}"


def _normalized_isbn_values(values):
    """Return unique normalized ISBN values, expanding ISBN-10 to ISBN-13."""
    normalized = []
    for raw in values or []:
        value = re.sub(r"[^0-9Xx]", "", str(raw or "")).upper()
        if len(value) == 10:
            converted = _isbn13_from_isbn10(value)
            for candidate in (value, converted):
                if candidate and candidate not in normalized:
                    normalized.append(candidate)
        elif len(value) == 13 and value.isdigit() and value not in normalized:
            normalized.append(value)
    return normalized


def _query_variants(query):
    """Return small wording variations for Spanish preposition mismatches."""
    text = str(query or "").strip()
    variants = [text] if text else []
    swapped = re.sub(
        r"\bde (las?|los?)\b",
        lambda match: f"en {match.group(1)}",
        text,
        flags=re.IGNORECASE,
    )
    if swapped != text and swapped not in variants:
        variants.append(swapped)
    return variants


def _response_title_matches_query(response, query):
    """Whether any result title carries the significant query words."""
    tokens = [
        token
        for token in re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", str(query or "").lower()).encode("ascii", "ignore").decode())
        if len(token) >= 3 and token not in {"del", "las", "los", "the", "and"}
    ]
    if not tokens:
        return True
    for doc in response.get("docs") or []:
        title = unicodedata.normalize("NFKD", str(doc.get("title") or "").lower()).encode("ascii", "ignore").decode()
        if all(token in re.findall(r"[a-z0-9]+", title) for token in tokens):
            return True
    return False


def _isbn_cache_key(isbn):
    return f"openlibrary_isbn_edition_v1_{isbn}"


def lookup_isbn_edition(isbn):
    """Return the raw Open Library edition record for an ISBN, or None."""
    isbn = str(isbn or "").strip().upper()
    if not isbn:
        return None
    cache_key = _isbn_cache_key(isbn)
    cached = cache.get(cache_key)
    if cached == _ISBN_MISSING:
        return None
    if isinstance(cached, dict):
        return cached
    try:
        record = services.api_request(
            Sources.OPENLIBRARY.value,
            "GET",
            isbn_url.format(isbn=isbn),
        )
    except Exception as error:  # missing ISBNs and provider failures are normal here
        logger.debug("Open Library ISBN lookup failed for %s: %s", isbn, error)
        cache.set(cache_key, _ISBN_MISSING, 60 * 60)
        return None
    if not isinstance(record, dict) or not record.get("key"):
        cache.set(cache_key, _ISBN_MISSING, 60 * 60)
        return None
    cache.set(cache_key, record, 60 * 60 * 24)
    return record


def _cover_for_isbn_record(record, isbn=None):
    cover_id = (record.get("covers") or [None])[0]
    if cover_id:
        return f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"
    if isbn:
        return f"https://covers.openlibrary.org/b/isbn/{isbn}-L.jpg"
    return settings.IMG_NONE


def _year_from_publish_date(value):
    match = re.search(r"\b(1[89]\d{2}|20\d{2})\b", str(value or ""))
    return int(match.group(1)) if match else None


def _edition_series(record):
    """Return the first series name listed on an Open Library edition."""
    series = record.get("series") or []
    if isinstance(series, str):
        series = [series]
    for entry in series:
        text = str(entry or "").strip()
        if text:
            return text
    return ""


def _edition_search_result(record, media_type, isbn=None):
    media_id = extract_openlibrary_id(record.get("key"))
    if not media_id:
        return None
    title = _edition_title(record)
    if not title:
        return None
    publishers = record.get("publisher") or []
    if isinstance(publishers, str):
        publishers = [publishers]
    series = _edition_series(record)
    number = _volume_number_from_title(title)
    return {
        "media_id": media_id,
        "source": Sources.OPENLIBRARY.value,
        "media_type": media_type,
        "title": title,
        "image": _cover_for_isbn_record(record, isbn),
        "year": _year_from_publish_date(record.get("publish_date")),
        "publisher": str(publishers[0]) if publishers else "",
        "collection_name": series,
        "collection_number": str(number) if number else "",
        "isbn": isbn or "",
    }


def isbn_search_result(isbn, media_type):
    """Return a single exact-edition search result for an ISBN."""
    normalized = services._normalize_isbn_candidate(isbn) if isbn else None
    if not normalized:
        return None
    record = lookup_isbn_edition(normalized)
    if not record:
        return None
    result = _edition_search_result(record, media_type, normalized)
    if result is None:
        return None
    return helpers.format_search_response(1, 1, 1, [result])


def _record_is_spanish(record, isbn=""):
    languages = [str(value).lower() for value in (record.get("language") or [])]
    if any(value in {"spa", "spanish", "es"} for value in languages):
        return True
    if str(isbn or "").startswith("97884"):
        return True
    publishers = " ".join(str(p) for p in (record.get("publisher") or [])).lower()
    return any(
        name in publishers
        for name in (
            "norma",
            "panini",
            "ecc",
            "glenat",
            "glénat",
            "planeta",
            "ivrea",
            "edt",
            "mangaline",
            "astro",
            "milkyway",
        )
    )


def _edition_score(record, query_tokens):
    title = _edition_title(record)
    normalized_title = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
    normalized_query = " ".join(query_tokens)
    score = 0
    if normalized_title == normalized_query:
        score += 100
    elif normalized_title.startswith(normalized_query):
        score += 60
    elif normalized_query and normalized_query in normalized_title:
        score += 40
    if _record_is_spanish(record, (record.get("isbn") or [""])[0]):
        score += 15
    if record.get("cover_i") or record.get("covers"):
        score += 5
    return score


def search_editions(query, page, media_type):
    """Search Open Library editions for manga/comic library routes."""
    cache_key = f"openlibrary_edition_search_v1_{media_type}_{query}_{page}"
    cached = cache_policy.get(cache_key)
    if cached is not None:
        return cached

    barcode = getattr(services, "_normalize_barcode_candidate", lambda value: None)(query)
    if barcode and barcode.get("kind") == "isbn":
        exact = isbn_search_result(barcode["isbn"], media_type)
        result = exact or helpers.format_search_response(page, settings.PER_PAGE, 0, [])
        cache_policy.set(cache_key, result, 60 * 60)
        return result
    if barcode and barcode.get("kind") == "issn":
        result = helpers.format_search_response(page, settings.PER_PAGE, 0, [])
        cache_policy.set(cache_key, result, 60 * 60)
        return result

    fields = (
        "title,key,editions,editions.key,editions.title,editions.isbn,"
        "editions.publisher,editions.cover_i,editions.publish_date,"
        "editions.language"
    )
    normalized_query = re.sub(r"[^a-z0-9]+", " ", str(query or "").lower()).strip()
    query_tokens = [
        token
        for token in normalized_query.split()
        if len(token) >= 3 and token not in {"del", "las", "los", "the", "and"}
    ]
    if not query_tokens:
        query_tokens = [token for token in normalized_query.split() if token]

    def collect_candidates(search_query):
        try:
            response = services.api_request(
                Sources.OPENLIBRARY.value,
                "GET",
                search_url,
                params={"q": search_query, "fields": fields, "limit": 100},
            )
        except Exception as error:
            logger.warning("Open Library edition search failed for %s: %s", search_query, error)
            return None
        found = {}
        for work in response.get("docs") or []:
            editions = (work.get("editions") or {}).get("docs") or []
            for edition in editions:
                title = _edition_title(edition)
                if not title:
                    continue
                normalized_title = re.sub(r"[^a-z0-9]+", " ", title.lower())
                if query_tokens and not all(token in normalized_title for token in query_tokens):
                    continue
                media_id = extract_openlibrary_id(edition.get("key"))
                if not media_id or media_id in found:
                    continue
                result = _edition_search_result(
                    edition,
                    media_type,
                    _normalized_isbn_values(edition.get("isbn"))[:1][0]
                    if edition.get("isbn")
                    else None,
                )
                if result:
                    result["_score"] = _edition_score(edition, normalized_query)
                    found[media_id] = result
        return found

    candidates = None
    for attempt, variant in enumerate(_query_variants(query) or [query]):
        candidates = collect_candidates(variant)
        if candidates:
            break
        if candidates is None and attempt == 0 and len(_query_variants(query)) == 1:
            break
    candidates = candidates or {}

    ordered = sorted(
        candidates.values(),
        key=lambda item: (-item.pop("_score", 0), item.get("title") or ""),
    )
    per_page = settings.PER_PAGE
    offset = (max(1, int(page or 1)) - 1) * per_page
    page_items = ordered[offset : offset + per_page]
    result = helpers.format_search_response(page, per_page, len(ordered), page_items)
    cache_policy.set(cache_key, result, 60 * 60)
    return result


def _volume_number_from_title(title):
    match = re.search(
        r"(?:\b(?:vol(?:ume)?|tomo|tom|book|tomo|nº|no|#)\b\.?\s*[:#-]?\s*|,\s*)(\d{1,3})\b",
        str(title or ""),
        re.IGNORECASE,
    )
    if not match:
        return None
    number = int(match.group(1))
    return number if number > 0 else None


def _primary_isbn(isbns):
    for value in _normalized_isbn_values(isbns):
        if len(value) == 13 and value.isdigit():
            return value
    for value in _normalized_isbn_values(isbns):
        if len(value) == 10:
            return value
    return ""


def collection_metadata(media_id, media_type):
    """Return Open Library book metadata adapted for a manga/comic route."""
    metadata = dict(book(media_id))
    metadata["source"] = Sources.OPENLIBRARY.value
    metadata["media_type"] = media_type
    metadata["max_progress"] = None
    details = dict(metadata.get("details") or {})
    isbns = details.get("isbn") or []
    if isinstance(isbns, str):
        isbns = [isbns]
    isbns = _normalized_isbn_values(isbns)
    details["isbn"] = isbns
    publisher_list = details.get("publishers") or []
    if isinstance(publisher_list, str):
        publisher_list = [publisher_list]
    publisher = publisher_list[0] if publisher_list else ""
    if publisher and not details.get("publisher"):
        details["publisher"] = publisher
    metadata["details"] = details
    title = metadata.get("title") or ""
    number = _volume_number_from_title(title) or 1
    series_name = ""
    raw_series = details.get("series") or []
    if isinstance(raw_series, str):
        raw_series = [raw_series]
    for entry in raw_series:
        text = str(entry or "").strip()
        if text:
            series_name = text
            break
    if series_name:
        metadata["collection_name"] = series_name
        metadata["collection_number"] = str(number) if number > 1 else ""
    details["collection_name"] = series_name
    isbn = _primary_isbn(isbns)
    edition = {
        "id": f"ol-{media_id}",
        "media_id": media_id,
        "title": title,
        "publisher": publisher,
        "isbn": isbn,
        "image": metadata.get("image") or settings.IMG_NONE,
        "number": number,
        "publish_date": details.get("publish_date") or "",
    }
    metadata["openlibrary_edition"] = edition
    if media_type == MediaTypes.COMIC.value:
        metadata["issues"] = [
            {
                "media_id": f"{media_id}-v{number}",
                "source": Sources.OPENLIBRARY.value,
                "media_type": MediaTypes.COMIC_ISSUE.value,
                "title": title,
                "issue_number": str(number) if number > 1 or _volume_number_from_title(title) else "",
                "cover_date": edition["publish_date"],
                "image": edition["image"],
                "image_large": edition["image"],
                "isbn": isbn,
            },
        ]
        metadata["last_issue_id"] = f"{media_id}-v{number}"
        metadata["last_issue_number"] = str(number)
    elif media_type == MediaTypes.COMIC_ISSUE.value:
        metadata["max_progress"] = 1
        details["issue_number"] = str(number)
        details["volume_name"] = title
        details["cover_date"] = edition["publish_date"]
    return metadata


@request_timing.timed_provider_call
def book(media_id):
    """Get metadata for a book from Open Library."""
    return asyncio.run(async_book(media_id))


async def async_book(media_id):
    """Asynchronous implementation of book metadata retrieval."""
    cache_key = f"{Sources.OPENLIBRARY.value}_{MediaTypes.BOOK.value}_{media_id}"
    data = cache.get(cache_key)

    if data is None:
        book_url = f"https://openlibrary.org/books/{media_id}.json"

        try:
            response_book = services.api_request(
                Sources.OPENLIBRARY.value,
                "GET",
                book_url,
            )
        except requests.RequestException as e:
            handle_error(e)

        works = response_book.get("works", [])
        if works:
            work = works[0]
            work_id = extract_openlibrary_id(work["key"])
            work_url = f"https://openlibrary.org/works/{work_id}.json"

            try:
                response_work = services.api_request(
                    Sources.OPENLIBRARY.value,
                    "GET",
                    work_url,
                )
            except requests.RequestException as e:
                handle_error(e)
        else:
            response_work = {}

        # Run authors, editions, and ratings concurrently
        authors_full, other_editions, (score, score_count) = await asyncio.gather(
            get_authors_full(response_work),
            get_editions(response_book, response_work),
            get_ratings(response_work),
        )
        author_names = [
            author.get("name") for author in authors_full if author.get("name")
        ]

        data = {
            "media_id": media_id,
            "source": Sources.OPENLIBRARY.value,
            "source_url": f"https://openlibrary.org/books/{media_id}",
            "media_type": MediaTypes.BOOK.value,
            "title": _edition_title(response_book),
            "max_progress": response_book.get("number_of_pages"),
            "image": get_cover_image_url(response_book),
            "synopsis": get_description(response_book, response_work),
            "genres": get_subjects(response_work),
            "score": score,
            "score_count": score_count,
            "details": {
                "physical_format": get_physical_format(response_book),
                "number_of_pages": response_book.get("number_of_pages"),
                "publish_date": get_publish_date(response_book),
                "subtitle": response_book.get("subtitle"),
                "series": response_book.get("series") or [],
                "author": author_names or None,
                "publishers": get_publishers(response_book),
                "isbn": get_isbns(response_book) or [],
            },
            "authors_full": authors_full,
            "related": {
                "other_editions": other_editions,
            },
        }

        cache.set(cache_key, data)

    return data


def get_cover_image_url(response):
    """Get the cover image URL from a work response."""
    covers = response.get("covers", [])
    if covers:
        return f"https://covers.openlibrary.org/b/id/{covers[0]}-L.jpg"
    return settings.IMG_NONE


def get_description(response_book, response_work):
    """Extract and clean up the book description."""
    # Imported here, not at module scope: beautifulsoup4 is only needed to
    # flatten an HTML description, so importing it at module scope would
    # keep it resident in every process that touches this provider.
    from bs4 import BeautifulSoup

    if "description" in response_book:
        description = response_book["description"]
    elif "description" in response_work:
        description = response_work["description"]
    else:
        description = "No synopsis available."

    # sometimes the description is a dict
    # like {'type': '/type/text', 'value': '...'}
    if isinstance(description, dict):
        description = description["value"]

    if description != "No synopsis available.":
        soup = BeautifulSoup(description, "html.parser")
        text = soup.get_text(separator=" ")
        description = " ".join(text.split())

    return description


def get_physical_format(response):
    """Get the physical format of the book."""
    format_value = response.get("physical_format")
    if format_value:
        return format_value.title()
    return None


def get_publish_date(response):
    """Get the first publication date."""
    if "publish_date" in response:
        publish_date = response["publish_date"].removeprefix("cop. ")

        date_formats = [
            "%B %d, %Y",  # January 19, 2001
            "%b %d, %Y",  # Sep 27, 2016
            "%d %B %Y",  # 18 March 2025
            "%d %b %Y",  # 27 Sep 2016
            "%B %Y",  # March 2025
            "%b %Y",  # Mar 2025
            "%Y",  # 2016
        ]
        for date_format in date_formats:
            try:
                parsed_date = datetime.strptime(publish_date, date_format).replace(
                    tzinfo=ZoneInfo("UTC"),
                )
                return parsed_date.strftime("%Y-%m-%d")
            except ValueError:
                continue
        # If no format matches, return the original string
        return publish_date
    return None


def get_publish_year(response):
    """Get the publication year from an edition response."""
    publish_date = response.get("publish_date", "")
    if publish_date:
        import re

        year_match = re.search(r"\b(1[89]\d{2}|20\d{2})\b", str(publish_date))
        if year_match:
            return int(year_match.group(1))
    return None


def _get_author_image_url(photo_id):
    if photo_id is None:
        return settings.IMG_NONE
    return f"https://covers.openlibrary.org/a/id/{photo_id}-L.jpg"


async def get_authors(response):
    """Get list of author names asynchronously."""
    authors_full = await get_authors_full(response)
    return [author.get("name") for author in authors_full if author.get("name")] or None


async def get_authors_full(response):
    """Get full author payloads asynchronously."""
    # Imported here, not at module scope: aiohttp is the single heaviest
    # import in the provider set, and only this async path needs it. An
    # install that tracks no manga or books never loads it at all.
    import aiohttp

    authors = []
    author_entries = response.get("authors", [])

    timeout = aiohttp.ClientTimeout(total=services.request_timeout())
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            tasks = []
            for index, author in enumerate(author_entries):
                if isinstance(author, dict) and "author" in author:
                    author_key = author["author"]["key"]
                    author_url = f"https://openlibrary.org{author_key}.json"
                    tasks.append(
                        fetch_author_data(session, author_url, author_key, index),
                    )

            author_data_list = await asyncio.gather(*tasks)
    except (aiohttp.ClientError, TimeoutError) as error:
        handle_error(error)

    for data in author_data_list:
        if not data:
            continue
        author_id = data.get("person_id")
        name = data.get("name") or ""
        if not author_id or not name:
            continue
        authors.append(data)

    return authors


async def fetch_author_data(session, url, author_key=None, sort_order=0):
    """Fetch author data asynchronously."""
    async with session.get(url) as response:
        if response.status == requests.codes.ok:
            data = await response.json()
            author_id = extract_openlibrary_id(author_key or data.get("key"))
            photo_ids = data.get("photos") or []
            photo_id = photo_ids[0] if photo_ids else None
            return {
                "person_id": author_id,
                "name": data.get("name", "Unknown Author"),
                "image": _get_author_image_url(photo_id),
                "role": "Author",
                "sort_order": sort_order,
            }

    return None


def get_subjects(response):
    """Get list of subjects/genres."""
    if "subjects" in response:
        return response["subjects"][:5]
    return None


def get_publishers(response):
    """Get list of publishers."""
    if "publishers" in response:
        return response.get("publishers", [])[:5]
    return None


def get_isbns(response):
    """Get list of ISBNs, expanding ISBN-10 values to ISBN-13."""
    isbns = _normalized_isbn_values(
        list(response.get("isbn_13", []) or []) + list(response.get("isbn_10", []) or []),
    )
    if isbns:
        return isbns
    return None


async def get_editions(response_book, response_work):
    """Get list of editions asynchronously."""
    # Imported here, not at module scope: aiohttp is the single heaviest
    # import in the provider set, and only this async path needs it. An
    # install that tracks no manga or books never loads it at all.
    import aiohttp

    book_id = extract_openlibrary_id(response_book.get("key", ""))
    work_id = extract_openlibrary_id(response_work.get("key", ""))

    if not work_id:
        work_id = book_id

    # limit to 500 editions, pagination is not supported
    url = f"https://openlibrary.org/works/{work_id}/editions.json?limit=500"

    timeout = aiohttp.ClientTimeout(total=services.request_timeout())
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(url) as response,
        ):
            data = (
                await response.json() if response.status == requests.codes.ok else None
            )
    except (aiohttp.ClientError, TimeoutError) as error:
        handle_error(error)

    if data is not None:
        return [
            {
                "source": Sources.OPENLIBRARY.value,
                "source_url": f"https://openlibrary.org/books/{extract_openlibrary_id(edition['key'])}",
                "media_id": extract_openlibrary_id(edition["key"]),
                "media_type": MediaTypes.BOOK.value,
                "title": edition.get("title"),
                "image": get_cover_image_url(edition),
                "year": get_publish_year(edition),
            }
            for edition in data["entries"]
            if extract_openlibrary_id(edition["key"]) != book_id
            and edition.get("title")
        ]
    return []


async def get_ratings(response_work):
    """Get ratings data for a book asynchronously."""
    # Imported here, not at module scope: aiohttp is the single heaviest
    # import in the provider set, and only this async path needs it. An
    # install that tracks no manga or books never loads it at all.
    import aiohttp

    work_id = extract_openlibrary_id(response_work.get("key", ""))

    if not work_id:
        return None, None

    url = f"https://openlibrary.org/works/{work_id}/ratings.json"

    timeout = aiohttp.ClientTimeout(total=services.request_timeout())
    try:
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(url) as response,
        ):
            data = (
                await response.json() if response.status == requests.codes.ok else None
            )
    except (aiohttp.ClientError, TimeoutError) as error:
        handle_error(error)

    if data is not None:
        summary = data.get("summary", {})
        average = summary.get("average")
        count = summary.get("count")

        if average and count:
            # Convert to 10-point scale (multiply by 2) and round to 1 decimal place
            score = round(summary["average"] * 2, 1)
            score_count = summary["count"]
            return score, score_count

    return None, 0


def _normalize_bio(value):
    if isinstance(value, dict):
        return value.get("value") or ""
    return value or ""


def _resolve_edition_id_from_work_id(work_id):
    if not work_id:
        return None
    editions_url = f"https://openlibrary.org/works/{work_id}/editions.json"
    try:
        editions_response = services.api_request(
            Sources.OPENLIBRARY.value,
            "GET",
            editions_url,
            params={"limit": 1},
        )
    except requests.RequestException as error:
        logger.debug("Failed to resolve work editions for %s: %s", work_id, error)
        return None

    entries = editions_response.get("entries") or []
    for entry in entries:
        edition_id = extract_openlibrary_id(entry.get("key"))
        if edition_id:
            return edition_id
    return None


def author_profile(author_id):
    """Return metadata for an Open Library author profile."""
    cache_key = f"{Sources.OPENLIBRARY.value}_person_{author_id}"
    data = cache.get(cache_key)
    if data is not None:
        return data

    author_id = extract_openlibrary_id(author_id)
    author_url = f"https://openlibrary.org/authors/{author_id}.json"
    works_url = f"https://openlibrary.org/authors/{author_id}/works.json"
    try:
        author_data = services.api_request(
            Sources.OPENLIBRARY.value,
            "GET",
            author_url,
        )
        works_data = services.api_request(
            Sources.OPENLIBRARY.value,
            "GET",
            works_url,
            params={"limit": 100},
        )
    except requests.RequestException as error:
        handle_error(error)

    bibliography = []
    for entry in works_data.get("entries", []) or []:
        if not isinstance(entry, dict):
            continue
        work_id = extract_openlibrary_id(entry.get("key"))
        edition_id = _resolve_edition_id_from_work_id(work_id)
        if not edition_id:
            continue
        bibliography.append(
            {
                "media_id": edition_id,
                "source": Sources.OPENLIBRARY.value,
                "media_type": MediaTypes.BOOK.value,
                "title": entry.get("title") or "Unknown Title",
                "image": settings.IMG_NONE,
                "year": entry.get("first_publish_year"),
            },
        )

    photo_ids = author_data.get("photos") or []
    photo_id = photo_ids[0] if photo_ids else None
    data = {
        "person_id": author_id,
        "source": Sources.OPENLIBRARY.value,
        "name": author_data.get("name") or "",
        "image": _get_author_image_url(photo_id),
        "biography": _normalize_bio(author_data.get("bio")),
        "known_for_department": "Author",
        "birth_date": author_data.get("birth_date"),
        "death_date": author_data.get("death_date"),
        "place_of_birth": author_data.get("location") or "",
        "bibliography": bibliography,
    }
    cache.set(cache_key, data)
    return data
