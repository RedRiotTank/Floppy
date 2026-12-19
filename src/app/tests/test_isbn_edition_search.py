"""Exact ISBN/ISSN edition search and manga ISBN enrichment."""

from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse

from app import manga_volumes
from app.models import MediaTypes, Sources, Status
from app.providers import openlibrary, services, tebeosfera


class IsbnEditionLookupTests(TestCase):
    """ISBN barcodes resolve to the exact Spanish edition when it exists."""

    def test_normalize_barcode_candidate_parses_isbn_and_issn_issue_forms(self):
        isbn = services._normalize_barcode_candidate("978-8-483-57004-3")
        self.assertEqual(isbn, {"kind": "isbn", "isbn": "9788483570043"})

        issn = services._normalize_barcode_candidate("9770005502007-00001")
        self.assertEqual(
            issn,
            {
                "kind": "issn",
                "ean": "9770005502007",
                "addon": "00001",
                "issue": 1,
            },
        )
        self.assertEqual(
            services._normalize_barcode_candidate("977000555000800010")["addon"],
            "00010",
        )
        self.assertIsNone(services._normalize_barcode_candidate("El buscón"))

    @patch("app.providers.openlibrary.lookup_isbn_edition")
    def test_isbn_search_result_returns_exact_edition(self, mock_lookup):
        mock_lookup.return_value = {
            "key": "/books/OL47328845M",
            "title": "Biblioteca Sandman vol. 01",
            "subtitle": "Preludios y nocturnos",
            "publisher": ["ECC Ediciones"],
            "isbn_13": ["9788418326592"],
            "cover_i": 123,
        }

        data = openlibrary.isbn_search_result(
            "9788418326592",
            MediaTypes.COMIC.value,
        )

        mock_lookup.assert_called_once_with("9788418326592")
        self.assertEqual(data["total_results"], 1)
        result = data["results"][0]
        self.assertEqual(result["media_id"], "OL47328845M")
        self.assertEqual(result["source"], Sources.OPENLIBRARY.value)
        self.assertEqual(result["media_type"], MediaTypes.COMIC.value)
        self.assertEqual(
            result["title"],
            "Biblioteca Sandman vol. 01: Preludios y nocturnos",
        )

    @patch("app.providers.services._isbn_series_title")
    @patch("app.providers.openlibrary.isbn_search_result")
    def test_services_search_openlibrary_manga_isbn_keeps_exact_edition(
        self,
        mock_exact,
        mock_series,
    ):
        exact = {
            "page": 1,
            "total_results": 1,
            "total_pages": 1,
            "results": [
                {
                    "media_id": "OL45368859M",
                    "source": Sources.OPENLIBRARY.value,
                    "media_type": MediaTypes.MANGA.value,
                    "title": "Death Note, 1",
                },
            ],
        }
        mock_exact.return_value = exact

        result = services.search(
            MediaTypes.MANGA.value,
            "9788483570043",
            1,
            source=Sources.OPENLIBRARY.value,
        )

        self.assertEqual(result, exact)
        mock_exact.assert_called_once_with("9788483570043", MediaTypes.MANGA.value)
        mock_series.assert_not_called()

    @patch("app.providers.services._resolve_search_source", return_value=Sources.HARDCOVER.value)
    @patch("app.providers.hardcover.search")
    @patch("app.providers.openlibrary.isbn_search_result")
    def test_book_isbn_uses_exact_openlibrary_edition_for_hardcover(
        self,
        mock_exact,
        mock_hardcover_search,
        _resolve,
    ):
        exact = {
            "page": 1,
            "total_results": 1,
            "total_pages": 1,
            "results": [
                {
                    "media_id": "OL28308493M",
                    "source": Sources.OPENLIBRARY.value,
                    "media_type": MediaTypes.BOOK.value,
                    "title": "El buscón en las indias",
                },
            ],
        }
        mock_exact.return_value = exact

        result = services.search(
            MediaTypes.BOOK.value,
            "9788467938241",
            1,
            source=Sources.HARDCOVER.value,
        )

        self.assertEqual(result, exact)
        mock_exact.assert_called_once_with("9788467938241", MediaTypes.BOOK.value)
        mock_hardcover_search.assert_not_called()

    @patch("app.providers.openlibrary.book")
    def test_collection_metadata_expands_isbn10_and_passes_it_to_issues(
        self,
        mock_book,
    ):
        mock_book.return_value = {
            "media_id": "OL45368859M",
            "source": Sources.OPENLIBRARY.value,
            "media_type": MediaTypes.BOOK.value,
            "title": "Death Note, 1",
            "image": "https://example.com/death-note.jpg",
            "details": {
                "publishers": ["Glénat"],
                "isbn": ["8483570041"],
                "publish_date": "2006",
            },
        }

        metadata = openlibrary.collection_metadata(
            "OL45368859M",
            MediaTypes.COMIC.value,
        )

        self.assertEqual(metadata["details"]["isbn"], ["8483570041", "9788483570043"])
        self.assertEqual(metadata["openlibrary_edition"]["isbn"], "9788483570043")
        self.assertEqual(metadata["issues"][0]["isbn"], "9788483570043")

    @patch("app.providers.openlibrary.cache.set")
    @patch("app.providers.openlibrary.cache.get", return_value=None)
    @patch("app.providers.openlibrary.services.api_request")
    def test_edition_search_retries_preposition_variant(
        self,
        mock_request,
        _cache_get,
        _cache_set,
    ):
        empty = {"numFound": 10, "docs": []}
        hit = {
            "numFound": 1,
            "docs": [
                {
                    "title": "El buscón en las indias",
                    "editions": {
                        "docs": [
                            {
                                "key": "/books/OL28308493M",
                                "title": "El buscón en las indias",
                                "isbn": ["9788467938241", "8467938242"],
                                "publisher": ["NORMA EDITORIAL, S.A."],
                            },
                        ],
                    },
                },
            ],
        }
        mock_request.side_effect = [empty, hit]

        data = openlibrary.search_editions(
            "El buscón de las Indias",
            1,
            MediaTypes.COMIC.value,
        )

        self.assertEqual(data["total_results"], 1)
        self.assertEqual(data["results"][0]["title"], "El buscón en las indias")
        self.assertEqual(mock_request.call_count, 2)


class TebeosferaBarcodeTests(TestCase):
    """Tebeosfera resolves Spanish comic ISSN barcodes and issue pages."""

    def test_parse_issue_page_reads_barcode_issue_and_date(self):
        html = """
        <html><head>
          <meta property="og:title" content="SPIDERMAN (2016, PANINI) 39">
          <meta property="og:image" content="https://example.com/cover.jpg">
        </head><body>
          <div class="dato">Nº 39 (10 en portada) de SPIDER-MAN [de 72]</div>
          <div class="dato">SD DISTRIBUCIONES · · 7-I-2021 · 5 €</div>
          <div class="T3WISIWISI">Cuaderno de historieta grapado.</div>
          <div class="tab_datos"><span class="tab_subtitulo">Guionista 1</span>: <a href="/a">SALADIN AHMED</a></div>
          <div>Formato: CUADERNO · GRAPA Tamaño: 25,8 x 16,8 cm Paginación: 52 págs.
          Registros: ISSN: 977000555000800010</div>
        </body></html>
        """
        metadata = tebeosfera._parse_issue_page(
            html,
            "spiderman_2016_panini_39",
        )
        self.assertEqual(metadata["title"], "SPIDERMAN (2016, PANINI) 39")
        self.assertEqual(metadata["details"]["issue_number"], "39")
        self.assertEqual(metadata["details"]["cover_date"], "2021-01-07")
        self.assertEqual(metadata["details"]["publisher"], "Panini Comics")
        self.assertEqual(metadata["details"]["isbn"], ["977000555000800010"])
        self.assertEqual(metadata["details"]["author"], ["SALADIN AHMED"])
        self.assertEqual(metadata["image"], "https://example.com/cover.jpg")

    @patch("app.providers.tebeosfera._get_issue_metadata")
    @patch("app.providers.tebeosfera._search_rows")
    def test_resolve_issn_barcode_falls_back_to_issue_number(
        self,
        mock_search,
        mock_metadata,
    ):
        ean_rows = [
            {
                "media_id": "spiderman_2016_panini_30",
                "title": "SPIDERMAN (2016, PANINI) 30 : SPIDER-MAN",
                "image": "https://example.com/30.jpg",
            },
            {
                "media_id": "spiderman_2016_panini_45",
                "title": "SPIDERMAN (2016, PANINI) 45 : SPIDER-MAN",
                "image": "https://example.com/45.jpg",
            },
        ]
        mock_search.side_effect = [([], 0), (ean_rows, 2)]
        mock_metadata.return_value = {
            "media_id": "spiderman_2016_panini_39",
            "title": "SPIDERMAN (2016, PANINI) 39",
            "image": "https://example.com/39.jpg",
            "details": {"cover_date": "2021-01-07"},
            "_barcode": "977000555000800010",
        }
        barcode = services._normalize_barcode_candidate("977000555000800010")

        result = tebeosfera._resolve_issn_barcode(barcode)

        self.assertEqual(result["media_id"], "spiderman_2016_panini_39")
        self.assertEqual(result["title"], "SPIDERMAN (2016, PANINI) 39")
        self.assertEqual(result["media_type"], MediaTypes.COMIC_ISSUE.value)
        self.assertEqual(mock_metadata.call_args.args[0], "spiderman_2016_panini_39")


class MangaIsbnEnrichmentTests(TestCase):
    """Open Library ISBNs are matched per publisher and edition."""

    def test_enrichment_keeps_publishers_and_edition_variants_apart(self):
        editions = [
            {
                "id": "glenat",
                "title": "Death Note (EDT/Glénat)",
                "label": "Death Note (EDT/Glénat) · Glénat",
                "publisher": "EDT Editores de Tebeos / Ediciones Glénat",
                "volumes": [{"number": 1, "title": "Death Note nº 1"}],
            },
            {
                "id": "norma",
                "title": "Death Note (Norma)",
                "label": "Death Note (Norma) · Norma Editorial",
                "publisher": "Norma Editorial",
                "volumes": [{"number": 1, "title": "Death Note nº 1"}],
            },
            {
                "id": "black",
                "title": "Death Note (Black Edition) (Castellano)",
                "label": "Death Note (Black Edition) · Norma Editorial",
                "publisher": "Norma Editorial",
                "volumes": [{"number": 1, "title": "Death Note nº 1"}],
            },
        ]
        records = {
            "Glénat": [
                {
                    "key": "/books/OL1M",
                    "title": "Death Note, 1",
                    "publisher": ["Glénat"],
                    "isbn": ["8483570041", "9788483570043"],
                },
            ],
            "Norma": [
                {
                    "key": "/books/OL2M",
                    "title": "Death Note 1",
                    "publisher": ["NORMA EDITORIAL, S.A."],
                    "isbn": ["9788467917031", "8467917032"],
                },
                {
                    "key": "/books/OL3M",
                    "title": "Death Note Black Edition 01",
                    "publisher": ["Norma Editorial"],
                    "isbn": ["9788467963045", "8467963042"],
                },
            ],
        }

        with patch(
            "app.manga_volumes._openlibrary_edition_records",
            side_effect=lambda _title, term="", pages=5: records.get(term, []),
        ):
            manga_volumes.enrich_editions_with_isbns(editions, "Death Note")

        self.assertEqual(editions[0]["volumes"][0]["isbn"], "9788483570043")
        self.assertEqual(editions[1]["volumes"][0]["isbn"], "9788467917031")
        self.assertEqual(editions[2]["volumes"][0]["isbn"], "9788467963045")


class LibraryIsbnDisplayTests(TestCase):
    """Volume cards show ISBN when it is known."""

    def test_manga_and_comic_volume_cards_render_isbn_under_title(self):
        user = get_user_model().objects.create_user("isbn-display", password="x")
        request = RequestFactory().get("/")
        request.user = user
        volume = {
            "number": 1,
            "title": "Death Note nº 1",
            "publisher": "Glénat",
            "isbn": "9788483570043",
            "base_image": "https://example.com/1.jpg",
            "custom_image": "",
            "image": "https://example.com/1.jpg",
            "owned": False,
        }
        edition = {
            "id": "ed-1",
            "label": "Death Note · Glénat",
            "publisher": "Glénat",
            "volumes": [volume],
            "owned_count": 0,
            "volume_count": 1,
            "missing_count": 1,
        }
        html = render_to_string(
            "app/components/manga_volumes.html",
            {
                "request": request,
                "user": user,
                "media": {
                    "media_id": "manga-isbn",
                    "source": Sources.OPENLIBRARY.value,
                    "title": "Death Note",
                    "image": "https://example.com/series.jpg",
                },
                "manga_selected_edition": edition,
                "manga_volume_editions": [edition],
                "manga_owned_editions": [],
            },
            request=request,
        )
        self.assertIn("ISBN 9788483570043", html)

        comic = {
            "media_id": "30861",
            "source": Sources.COMICVINE.value,
            "title": "Civil War",
            "image": "https://example.com/civil-war.jpg",
        }
        episode = {
            "media_id": "issue-1",
            "title": "Civil War Integral",
            "issue_number": "1",
            "cover_date": "2016-02-19",
            "image": "https://example.com/issue.jpg",
            "image_large": "https://example.com/issue-large.jpg",
            "physical_owned": True,
            "isbn": "9788490944943",
        }
        comic_html = render_to_string(
            "app/components/volume_card.html",
            {
                "request": request,
                "user": user,
                "media": comic,
                "episode": episode,
                "volume_kind": "comic",
            },
            request=request,
        )
        self.assertIn("ISBN 9788490944943", comic_html)


class AllScopeBarcodeTests(TestCase):
    """All-scope ISSN scans create a Comic Issues group from Tebeosfera."""

    def test_issn_barcode_adds_comic_issue_group(self):
        user = get_user_model().objects.create_user("issn-scan", password="12345")
        self.client.login(username="issn-scan", password="12345")
        payload = {
            "page": 1,
            "total_results": 1,
            "total_pages": 1,
            "results": [
                {
                    "media_id": "spiderman_2016_panini_1",
                    "source": Sources.TEBEOSFERA.value,
                    "media_type": MediaTypes.COMIC_ISSUE.value,
                    "title": "SPIDERMAN (2016, PANINI) 1",
                    "image": "https://example.com/spider.jpg",
                    "year": 2016,
                },
            ],
        }
        with patch("app.providers.tebeosfera.search", return_value=payload):
            response = self.client.get(
                reverse("search"),
                {"media_type": "all", "q": "9770005502007-00001"},
            )
        self.assertEqual(response.status_code, 200)
        groups = {
            group["media_type"]: group
            for group in response.context["local_groups"]
        }
        self.assertIn(MediaTypes.COMIC_ISSUE.value, groups)
        self.assertEqual(groups[MediaTypes.COMIC_ISSUE.value]["total"], 1)
        self.assertEqual(
            groups[MediaTypes.COMIC_ISSUE.value]["results"][0]["item"]["title"],
            "SPIDERMAN (2016, PANINI) 1",
        )

    @patch("app.providers.openlibrary.isbn_search_result")
    @patch("app.providers.services.search")
    def test_all_scope_isbn_prepends_exact_openlibrary_edition(
        self,
        mock_search,
        mock_exact,
    ):
        user = get_user_model().objects.create_user("isbn-all", password="12345")
        self.client.login(username="isbn-all", password="12345")
        mock_search.side_effect = lambda media_type, *a, **k: {
            "page": 1,
            "total_results": 1,
            "total_pages": 1,
            "results": [
                {
                    "media_id": f"{media_type}-series",
                    "source": Sources.MANUAL.value,
                    "media_type": media_type,
                    "title": "Death Note",
                    "image": "",
                },
            ],
        }
        mock_exact.return_value = {
            "page": 1,
            "total_results": 1,
            "total_pages": 1,
            "results": [
                {
                    "media_id": "OL45368859M",
                    "source": Sources.OPENLIBRARY.value,
                    "media_type": MediaTypes.MANGA.value,
                    "title": "Death Note, 1",
                    "image": "https://example.com/death-note.jpg",
                    "year": 2006,
                },
            ],
        }
        response = self.client.get(
            reverse("search"),
            {"media_type": "all", "q": "9788483570043"},
        )
        self.assertEqual(response.status_code, 200)
        groups = {
            group["media_type"]: group
            for group in response.context["local_groups"]
        }
        titles = [
            result["item"]["title"]
            for result in groups[MediaTypes.MANGA.value]["results"]
        ]
        self.assertEqual(titles[0], "Death Note, 1")
        self.assertIn("Death Note", titles)
