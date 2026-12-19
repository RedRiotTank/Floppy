"""Shared normalization for editorial identifiers, collections and queries."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_LEGAL_DEPOSIT_RE = re.compile(
    r"^(?P<prefix>[A-Z]{1,3})\s*[-–/]?\s*(?P<number>\d{1,8})"
    r"\s*[-–/]?\s*(?P<year>\d{2,4})$",
)
_LEGAL_DEPOSIT_EXTRACT_RE = re.compile(
    r"(?:D\.?\s*L\.?|Dep[óo]sito\s+Legal)\s*:?\s*"
    r"([A-Za-z]{1,3}\s*[-–/]?\s*\d{1,8}\s*[-–/]?\s*\d{2,4})",
    re.IGNORECASE,
)
_QUERY_TOKEN_RE = re.compile(
    r'(?P<key>[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+)\s*:\s*(?P<value>"[^"]*"|\'[^\']*\'|\S+)',
)
_PUBLISHER_ALIASES = (
    ("forum", "Forum"),
    ("planeta deagostini", "Planeta-DeAgostini"),
    ("planeta-deagostini", "Planeta-Deagostini"),
    ("planeta de agostini", "Planeta-DeAgostini"),
    ("planeta", "Planeta Cómics"),
    ("panini", "Panini Comics"),
    ("norma", "Norma Editorial"),
    ("ecc", "ECC Ediciones"),
    ("glenat", "Glénat"),
    ("ivrea", "Ivrea"),
    ("mangaline", "MangaLine"),
    ("milkyway", "MilkyWay"),
    ("deagostini", "Planeta-DeAgostini"),
)
_EDITION_WORDS = {"edicion", "edición", "ed", "vol", "volume", "tomo", "rustica", "cartone"}


def normalize_text(value) -> str:
    """Return lowercase ASCII alphanumeric text with single spaces."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def normalize_collection_title(value) -> str:
    """Normalize an editorial collection title for matching and uniqueness."""
    normalized = normalize_text(value)
    # Keep edition qualifiers out of the parent key so "Libros Grandes Sagas
    # Marvel (1994-1995)" and the same line without years meet.
    normalized = re.sub(r"\b(19|20)\d{2}\b", " ", normalized)
    normalized = re.sub(r"\b\d+\s*-\s*\d+\b", " ", normalized)
    tokens = [
        token
        for token in normalized.split()
        if token not in _EDITION_WORDS
    ]
    return " ".join(tokens)


def canonical_publisher(value) -> str:
    """Return a canonical display publisher name for known Spanish labels."""
    raw = re.sub(r"\s+", " ", str(value or "")).strip()
    normalized = normalize_text(raw)
    if not normalized:
        return ""
    for needle, label in _PUBLISHER_ALIASES:
        if needle in normalized:
            return label
    return raw


def publisher_key(value) -> str:
    """Return the normalized key used to match publisher aliases."""
    canonical = canonical_publisher(value)
    return normalize_text(canonical)


def normalize_legal_deposit(value) -> str:
    """Return compact uppercase Depósito Legal text, or an empty string."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    extracted = _LEGAL_DEPOSIT_EXTRACT_RE.search(raw)
    if extracted:
        raw = extracted.group(1)
    raw = re.sub(
        r"^(?:D\.?\s*L\.?|Dep[óo]sito\s+Legal)\s*:?\s*",
        "",
        raw,
        flags=re.IGNORECASE,
    ).strip()
    match = _LEGAL_DEPOSIT_RE.match(raw.upper())
    if not match:
        compact = re.sub(r"[^A-Z0-9]", "", raw.upper())
        if re.match(r"^[A-Z]{1,3}\d{4,12}$", compact):
            return compact
        return ""
    return f"{match.group('prefix')}{match.group('number')}{match.group('year')}"


def extract_legal_deposit(value) -> str:
    """Extract and normalize a Depósito Legal from free text."""
    raw = str(value or "")
    match = _LEGAL_DEPOSIT_EXTRACT_RE.search(raw)
    if match:
        return normalize_legal_deposit(match.group(1))
    return normalize_legal_deposit(raw)


def format_legal_deposit(value) -> str:
    """Format compact stored Depósito Legal text for display."""
    raw = normalize_legal_deposit(value)
    match = re.match(r"^([A-Z]{1,3})(\d+)(\d{4})$", raw)
    if not match:
        match = re.match(r"^([A-Z]{1,3})(\d+)(\d{2})$", raw)
    if not match:
        return raw
    prefix, number, year = match.groups()
    return f"{prefix}-{number}-{year}"


def normalize_issue_number(value) -> str:
    """Return a clean issue/delivery number string."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = re.sub(r"^(?:n[ºo]\.?|#)\s*", "", text, flags=re.IGNORECASE)
    return text[:50]


def issue_sort_order(value) -> Decimal:
    """Return a stable numeric sort key for an issue number."""
    text = normalize_issue_number(value)
    match = re.match(r"^(\d+(?:[.,]\d+)?)", text)
    if not match:
        return Decimal("999999")
    try:
        return Decimal(match.group(1).replace(",", "."))
    except InvalidOperation:
        return Decimal("999999")


def next_issue_number(value: Decimal | None) -> str:
    """Return the next integer delivery number after *value*."""
    if value is None:
        return "1"
    try:
        number = int(value)
    except (TypeError, ValueError):
        return "1"
    return str(max(number, 0) + 1)


@dataclass(frozen=True, slots=True)
class ParsedSearchQuery:
    """Structured query filters extracted from a search box value."""

    free_text: str = ""
    publisher: str = ""
    collection: str = ""
    year: str = ""
    number: str = ""
    legal_deposit: str = ""

    @property
    def has_filters(self) -> bool:
        return bool(
            self.publisher
            or self.collection
            or self.year
            or self.number
            or self.legal_deposit
        )

    @property
    def effective_query(self) -> str:
        """Text sent to providers when no structured filter is present."""
        if not self.has_filters:
            return self.free_text
        return " ".join(
            part
            for part in (
                self.free_text,
                self.collection,
                self.publisher,
                self.year,
                self.number,
                format_legal_deposit(self.legal_deposit)
                if self.legal_deposit
                else "",
            )
            if part
        ).strip()


_QUERY_ALIASES = {
    "editorial": "publisher",
    "publisher": "publisher",
    "edita": "publisher",
    "coleccion": "collection",
    "colección": "collection",
    "collection": "collection",
    "serie": "collection",
    "linea": "collection",
    "línea": "collection",
    "ano": "year",
    "año": "year",
    "year": "year",
    "numero": "number",
    "número": "number",
    "number": "number",
    "no": "number",
    "dl": "legal_deposit",
    "deposito": "legal_deposit",
    "depósito": "legal_deposit",
    "deposito_legal": "legal_deposit",
    "depósito legal": "legal_deposit",
}


def parse_search_query(value) -> ParsedSearchQuery:
    """Parse ``publisher:Forum coleccion:"..." year:1994`` style filters.

    Text without structured tokens is returned unchanged as free text, so
    normal searches behave exactly as before.
    """
    raw = str(value or "").strip()
    if not raw:
        return ParsedSearchQuery()
    values = {
        "publisher": "",
        "collection": "",
        "year": "",
        "number": "",
        "legal_deposit": "",
    }
    spans = []
    for match in _QUERY_TOKEN_RE.finditer(raw):
        key = match.group("key").lower()
        mapped = _QUERY_ALIASES.get(key)
        if mapped is None:
            continue
        token_value = match.group("value").strip()
        if token_value[:1] in {'"', "'"} and token_value[-1:] == token_value[:1]:
            token_value = token_value[1:-1]
        if mapped == "legal_deposit":
            token_value = normalize_legal_deposit(token_value) or token_value
        elif mapped == "number":
            token_value = normalize_issue_number(token_value)
        elif mapped == "year":
            token_value = token_value.strip()
        else:
            token_value = token_value.strip()
        values[mapped] = token_value
        spans.append(match.span())

    free_parts = []
    cursor = 0
    for start, end in spans:
        free_parts.append(raw[cursor:start])
        cursor = end
    free_parts.append(raw[cursor:])
    free_text = re.sub(r"\s+", " ", " ".join(free_parts)).strip()

    # A bare Depósito Legal value is also a structured identifier.
    if not any(values.values()):
        legal_deposit = normalize_legal_deposit(raw)
        if legal_deposit and _LEGAL_DEPOSIT_RE.match(
            re.sub(
                r"^(?:D\.?\s*L\.?|Dep[óo]sito\s+Legal)\s*:?\s*",
                "",
                raw,
                flags=re.IGNORECASE,
            ).upper(),
        ):
            return ParsedSearchQuery(legal_deposit=legal_deposit)

    return ParsedSearchQuery(free_text=free_text, **values)
