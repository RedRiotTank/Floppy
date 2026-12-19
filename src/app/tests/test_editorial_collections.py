"""Editorial collections, alternative identifiers, Tebeosfera and Whakoom."""

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from app import identifiers
from app.models import (
    CollectionEntry,
    Comic,
    ComicIssueOwnership,
    EditorialCollection,
    EditorialCollectionIssue,
    Item,
    MediaTypes,
    Sources,
    Status,
)
from app.providers import tebeosfera, whakoom
from app.services import editorial_collections


class IdentifierTests(TestCase):
    """Structured filters and alternative identifiers normalize consistently."""

    def test_legal_deposit_variants_normalize_to_the_same_key(self):
        cases = [
            "M-12345-1994",
            "m 12345 1994",
            "D.L.: M-12345-1994",
            "Depósito Legal: M-12345-1994",
        ]
        for value in cases:
            with self.subTest(value=value):
                self.assertEqual(
                    identifiers.normalize_legal_deposit(value),
                    "M123451994",
                )
        self.assertEqual(
            identifiers.format_legal_deposit("M123451994"),
            "M-12345-1994",
        )
        self.assertEqual(identifiers.normalize_legal_deposit("One Piece"), "")

    def test_publisher_aliases_share_a_key(self):
        self.assertEqual(
            identifiers.canonical_publisher("Planeta DeAgostini Cómics - Forum"),
            "Forum",
        )
        self.assertEqual(
            identifiers.publisher_key("EDITORIAL FORUM"),
            identifiers.publisher_key("Forum"),
        )
        self.assertEqual(
            identifiers.canonical_publisher("Planeta DeAgostini"),
            "Planeta-DeAgostini",
        )

    def test_parse_search_query_extracts_collection_publisher_and_year(self):
        parsed = identifiers.parse_search_query(
            'Daredevil editorial:Forum coleccion:"Libros Grandes Sagas Marvel" year:1994 number:8',
        )
        self.assertEqual(parsed.free_text, "Daredevil")
        self.assertEqual(parsed.publisher, "Forum")
        self.assertEqual(parsed.collection, "Libros Grandes Sagas Marvel")
        self.assertEqual(parsed.year, "1994")
        self.assertEqual(parsed.number, "8")
        self.assertIn("Libros Grandes Sagas Marvel", parsed.effective_query)

    def test_bare_legal_deposit_is_parsed_as_identifier(self):
        parsed = identifiers.parse_search_query("M-12345-1994")
        self.assertEqual(parsed.legal_deposit, "M123451994")


class EditorialCollectionServiceTests(TestCase):
    """Collections group loose items and track owned/missing deliveries."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="collection-owner",
            password="x",
        )

    def loose_item(self, title="Daredevil: La caída de Kingpin", **extra):
        return Item.objects.create(
            media_id=f"tebeosfera-{title}",
            source=Sources.TEBEOSFERA.value,
            media_type=MediaTypes.COMIC.value,
            library_media_type=MediaTypes.COMIC.value,
            title=title,
            image="https://example.com/daredevil.jpg",
            publishers="Forum",
            **extra,
        )

    def test_find_or_create_collection_dedupes_and_builds_manual_facade(self):
        first = editorial_collections.find_or_create_collection(
            title="Libros Grandes Sagas Marvel (1994-1995)",
            publisher="Planeta DeAgostini Cómics - Forum",
            start_year=1994,
            created_by=self.user,
        )
        second = editorial_collections.find_or_create_collection(
            title="Libros Grandes Sagas Marvel",
            publisher="Forum",
            start_year=1994,
            created_by=self.user,
        )
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.publisher, "Forum")
        self.assertEqual(first.normalized_title, "libros grandes sagas marvel")
        self.assertIsNotNone(first.item)
        self.assertEqual(first.item.source, Sources.MANUAL.value)
        self.assertEqual(first.item.media_type, MediaTypes.COMIC.value)

    def test_assign_item_creates_numbered_slot_and_normalizes_legal_deposit(self):
        collection = editorial_collections.find_or_create_collection(
            title="Libros Grandes Sagas Marvel",
            publisher="Forum",
            start_year=1994,
        )
        item = self.loose_item()
        issue = editorial_collections.assign_item_to_collection(
            item,
            collection,
            "8",
            legal_deposit="M-12345-1994",
        )
        self.assertEqual(issue.number, "8")
        self.assertEqual(issue.sort_order, Decimal("8.00"))
        self.assertEqual(issue.item_id, item.pk)
        self.assertEqual(issue.legal_deposit, "M123451994")
        item.refresh_from_db()
        self.assertEqual(item.legal_deposit, "M123451994")

        progress = editorial_collections.collection_progress(self.user, collection)
        self.assertEqual(progress["total_count"], 1)
        self.assertEqual(progress["owned_count"], 0)
        self.assertEqual(progress["missing_count"], 1)

        ComicIssueOwnership.objects.create(
            user=self.user,
            comic_item=collection.item,
            collection_issue=issue,
            issue_media_id=issue.ownership_key,
            physical_owned=True,
        )
        progress = editorial_collections.collection_progress(self.user, collection)
        self.assertEqual(progress["owned_count"], 1)
        self.assertEqual(progress["missing_count"], 0)

    def test_bulk_assign_sequential_and_explicit_numbers(self):
        collection = editorial_collections.find_or_create_collection(
            title="Bulk Line",
            publisher="Forum",
        )
        items = [self.loose_item(f"Tomo {number}") for number in range(3)]
        result = editorial_collections.bulk_assign_items(
            self.user,
            items,
            collection,
            start_number="8",
            step=2,
        )
        self.assertEqual(result["updated"], 3)
        self.assertEqual(
            list(collection.issues.order_by("sort_order").values_list("number", flat=True)),
            ["8", "10", "12"],
        )

        collection2 = editorial_collections.find_or_create_collection(title="Explicit Line")
        editorial_collections.bulk_assign_items(
            self.user,
            items[:2],
            collection2,
            numbers="1, 4",
        )
        self.assertEqual(
            list(collection2.issues.order_by("sort_order").values_list("number", flat=True)),
            ["1", "4"],
        )

    def test_collection_media_metadata_lists_slots_in_order(self):
        collection = editorial_collections.find_or_create_collection(title="Ordered Line")
        editorial_collections.upsert_collection_issue(
            collection,
            "2",
            title="Second",
            image="https://example.com/2.jpg",
        )
        editorial_collections.upsert_collection_issue(
            collection,
            "1",
            title="First",
            image="https://example.com/1.jpg",
        )
        metadata = editorial_collections.collection_media_metadata(collection)
        self.assertEqual(
            [issue["title"] for issue in metadata["issues"]],
            ["First", "Second"],
        )
        self.assertEqual(metadata["details"]["issues_count"], 2)
        self.assertEqual(metadata["media_type"], MediaTypes.COMIC.value)

    def test_unassign_manual_slot_removes_blank_membership(self):
        collection = editorial_collections.find_or_create_collection(title="Unassign Line")
        item = self.loose_item("Loose issue")
        editorial_collections.assign_item_to_collection(item, collection, "1")
        self.assertEqual(collection.issues.count(), 1)
        removed = editorial_collections.unassign_item_from_collection(item)
        self.assertEqual(removed, 1)
        self.assertEqual(collection.issues.count(), 0)

    def test_metadata_hydration_auto_creates_collection_from_provider_hints(self):
        from app.services.tracking_hydration import ensure_item_metadata

        metadata = {
            "media_id": "daredevil_1994_forum_8",
            "source": Sources.TEBEOSFERA.value,
            "media_type": MediaTypes.COMIC.value,
            "title": "Daredevil: La caída de Kingpin",
            "image": "https://example.com/8.jpg",
            "details": {
                "collection_name": "Libros Grandes Sagas Marvel",
                "collection_number": "8",
                "collection_total": 21,
                "publisher": "Forum",
                "legal_deposit": "M-12345-1994",
                "year": "1994",
            },
        }
        result = ensure_item_metadata(
            self.user,
            MediaTypes.COMIC.value,
            "daredevil_1994_forum_8",
            Sources.TEBEOSFERA.value,
            prefetched_metadata=metadata,
        )
        item = result.item
        self.assertEqual(item.legal_deposit, "M123451994")
        self.assertEqual(item.series_name, "Libros Grandes Sagas Marvel")
        self.assertEqual(item.series_position, 8.0)
        collection = EditorialCollection.objects.get(
            title="Libros Grandes Sagas Marvel",
        )
        issue = collection.issues.get(number="8")
        self.assertEqual(issue.item_id, item.pk)
        self.assertEqual(issue.legal_deposit, "M123451994")

    def test_whakoom_import_creates_slots_and_links_loose_item(self):
        existing = self.loose_item("Daredevil: La caída de Kingpin")
        parsed = {
            "source": "whakoom",
            "source_id": "4034",
            "source_url": "https://www.whakoom.com/ediciones/4034/libros-grandes-sagas-marvel",
            "title": "Libros Grandes Sagas Marvel (1994-1995)",
            "publisher": "Forum",
            "start_year": 1994,
            "end_year": 1995,
            "total_issues": 2,
            "language": "es",
            "format": "Rústica",
            "binding": "Rústica",
            "description": "Color.",
            "image": "https://example.com/cover.jpg",
            "issues": [
                {
                    "source": "whakoom",
                    "source_id": "haF7k:1",
                    "number": "1",
                    "title": "Los Vengadores (1). Venganza Mortal",
                    "image": "https://example.com/1.jpg",
                    "source_url": "https://www.whakoom.com/comics/haF7k/x/1",
                },
                {
                    "source": "whakoom",
                    "source_id": "jyhap:8",
                    "number": "8",
                    "title": "Daredevil: La caída de Kingpin",
                    "image": "https://example.com/8.jpg",
                    "source_url": "https://www.whakoom.com/comics/jyhap/x/8",
                },
            ],
        }
        with patch("app.providers.whakoom.fetch_edition", return_value=parsed):
            result = editorial_collections.import_whakoom_collection(
                self.user,
                "https://www.whakoom.com/ediciones/4034/libros-grandes-sagas-marvel",
            )
        collection = result["collection"]
        self.assertEqual(collection.source, "whakoom")
        self.assertEqual(collection.source_id, "4034")
        self.assertEqual(collection.publisher, "Forum")
        self.assertEqual(collection.issues.count(), 2)
        self.assertEqual(result["linked"], 1)
        daredevil = collection.issues.get(number="8")
        self.assertEqual(daredevil.item_id, existing.pk)
        self.assertEqual(collection.total_issues, 2)

        with patch("app.providers.whakoom.fetch_edition", return_value=parsed):
            again = editorial_collections.import_whakoom_collection(
                self.user,
                "4034",
            )
        self.assertEqual(again["collection"].pk, collection.pk)
        self.assertEqual(collection.issues.count(), 2)

    def test_whakoom_import_chooses_the_series_that_covers_the_missing_range(self):
        parsed = {
            "source": "whakoom",
            "source_id": "400059",
            "source_url": "https://www.whakoom.com/ediciones/400059/spider-man",
            "title": "Spider-Man / Miles Morales: Spider-Man (2016-)",
            "publisher": "Panini Comics España",
            "start_year": 2016,
            "total_issues": 5,
            "issues": [
                {
                    "source": "whakoom",
                    "source_id": f"x:{number}",
                    "number": str(number),
                    "title": f"Whakoom {number}",
                    "image": f"https://whakoom.example/{number}.jpg",
                    "source_url": "",
                }
                for number in (1, 2)
            ],
        }
        main_rows = [
            {
                "media_id": f"spiderman_2016_panini_{number}",
                "title": f"SPIDERMAN (2016, PANINI) {number} : REAL {number}",
                "image": f"https://tebeosfera.example/main-{number}.jpg",
            }
            for number in range(1, 6)
        ]
        wrong_rows = [
            {
                "media_id": "spiderman_2016_panini_-marvel_saga-_3",
                "title": "SPIDERMAN (2016, PANINI) -MARVEL SAGA- 3 : WRONG SERIES",
                "image": "https://tebeosfera.example/wrong-3.jpg",
            },
            {
                "media_id": "spiderman_2016_panini_-marvel_saga-_4",
                "title": "SPIDERMAN (2016, PANINI) -MARVEL SAGA- 4 : WRONG SERIES",
                "image": "https://tebeosfera.example/wrong-4.jpg",
            },
        ]

        def fake_search(query, page, results_per_page=24):
            if query == "spider man miles morales":
                return [], 0
            if query == "spiderman 2016 panini":
                return (main_rows + wrong_rows if page == 1 else []), 7
            return [], 0

        with (
            patch("app.providers.whakoom.fetch_edition", return_value=parsed),
            patch("app.providers.tebeosfera._search_rows", side_effect=fake_search),
        ):
            result = editorial_collections.import_whakoom_collection(self.user, "400059")
        collection = result["collection"]
        for number in (3, 4, 5):
            issue = collection.issues.get(number=str(number))
            self.assertEqual(issue.title, f"Real {number}")
            self.assertEqual(
                issue.image,
                f"https://tebeosfera.example/main-{number}.jpg",
            )
            self.assertEqual(
                issue.source_id,
                f"spiderman_2016_panini_{number}",
            )

    def test_whakoom_import_fills_missing_numbers_when_public_page_is_partial(self):
        parsed = {
            "source": "whakoom",
            "source_id": "4034",
            "source_url": "https://www.whakoom.com/ediciones/4034/x",
            "title": "Libros Grandes Sagas Marvel (1994-1995)",
            "publisher": "Forum",
            "total_issues": 4,
            "issues": [
                {
                    "source": "whakoom",
                    "source_id": "x:1",
                    "number": "1",
                    "title": "Primero",
                    "image": "",
                    "source_url": "",
                },
                {
                    "source": "whakoom",
                    "source_id": "x:2",
                    "number": "2",
                    "title": "Segundo",
                    "image": "",
                    "source_url": "",
                },
            ],
        }
        with (
            patch("app.providers.whakoom.fetch_edition", return_value=parsed),
            patch("app.providers.tebeosfera._search_rows", return_value=([], 0)),
        ):
            result = editorial_collections.import_whakoom_collection(self.user, "4034")
        collection = result["collection"]
        self.assertEqual(
            list(collection.issues.order_by("sort_order").values_list("number", flat=True)),
            ["1", "2", "3", "4"],
        )
        self.assertEqual(collection.total_issues, 4)
        self.assertTrue(
            collection.issues.get(number="3").metadata["whakoom"]["placeholder"],
        )

    def test_whakoom_import_enriches_missing_issues_from_tebeosfera(self):
        parsed = {
            "source": "whakoom",
            "source_id": "4034",
            "source_url": "https://www.whakoom.com/ediciones/4034/x",
            "title": "Libros Grandes Sagas Marvel (1994-1995)",
            "publisher": "Forum",
            "total_issues": 4,
            "issues": [
                {
                    "source": "whakoom",
                    "source_id": "x:1",
                    "number": "1",
                    "title": "Primero",
                    "image": "https://example.com/1.jpg",
                    "source_url": "",
                },
                {
                    "source": "whakoom",
                    "source_id": "x:2",
                    "number": "2",
                    "title": "Segundo",
                    "image": "https://example.com/2.jpg",
                    "source_url": "",
                },
            ],
        }
        tebeosfera_rows = [
            {
                "media_id": "marvel_1994_grandes_sagas_3",
                "title": "MARVEL (1994, PLANETA-DEAGOSTINI) -GRANDES SAGAS- 3 : EL TERCER TOMO DE PRUEBA",
                "image": "https://www.tebeosfera.com/3.jpg",
            },
            {
                "media_id": "marvel_1994_grandes_sagas_4",
                "title": "MARVEL (1994, PLANETA-DEAGOSTINI) -GRANDES SAGAS- 4 : EL CUARTO TOMO DE PRUEBA",
                "image": "https://www.tebeosfera.com/4.jpg",
            },
        ]
        with (
            patch("app.providers.whakoom.fetch_edition", return_value=parsed),
            patch(
                "app.providers.tebeosfera._search_rows",
                return_value=(tebeosfera_rows, 4),
            ) as search,
        ):
            result = editorial_collections.import_whakoom_collection(self.user, "4034")
        collection = result["collection"]
        search.assert_called_once_with("grandes sagas marvel", 1, results_per_page=100)
        third = collection.issues.get(number="3")
        fourth = collection.issues.get(number="4")
        self.assertEqual(third.title, "El Tercer Tomo de Prueba")
        self.assertEqual(third.image, "https://www.tebeosfera.com/3.jpg")
        self.assertEqual(third.source, "tebeosfera")
        self.assertEqual(third.source_id, "marvel_1994_grandes_sagas_3")
        self.assertEqual(fourth.title, "El Cuarto Tomo de Prueba")
        self.assertEqual(fourth.image, "https://www.tebeosfera.com/4.jpg")
        self.assertFalse(third.metadata["whakoom"]["placeholder"])

    def test_refresh_adds_new_issues_and_preserves_existing_ownership(self):
        first = {
            "source": "whakoom",
            "source_id": "500",
            "source_url": "https://www.whakoom.com/ediciones/500/x",
            "title": "Ongoing Line (2024-)",
            "publisher": "Panini Comics",
            "start_year": 2024,
            "total_issues": 2,
            "issues": [
                {
                    "source": "whakoom",
                    "source_id": f"x:{number}",
                    "number": str(number),
                    "title": f"Tomo {number}",
                    "image": f"https://example.com/{number}.jpg",
                    "source_url": "",
                }
                for number in (1, 2)
            ],
        }
        second = {
            **first,
            "total_issues": 3,
            "issues": [
                *first["issues"],
                {
                    "source": "whakoom",
                    "source_id": "x:3",
                    "number": "3",
                    "title": "Tomo 3",
                    "image": "https://example.com/3.jpg",
                    "source_url": "",
                },
            ],
        }
        with patch("app.providers.whakoom.fetch_edition", return_value=first):
            result = editorial_collections.import_whakoom_collection(self.user, "500")
        collection = result["collection"]
        issue_one = collection.issues.get(number="1")
        ComicIssueOwnership.objects.create(
            user=self.user,
            comic_item=collection.item,
            collection_issue=issue_one,
            issue_media_id=issue_one.ownership_key,
            physical_owned=True,
        )
        self.assertIsNotNone(collection.last_synced_at)

        with patch("app.providers.whakoom.fetch_edition", return_value=second):
            refreshed = editorial_collections.refresh_editorial_collection(
                collection,
                self.user,
            )
        collection.refresh_from_db()
        self.assertEqual(refreshed["new_issues"], 1)
        self.assertEqual(collection.issues.count(), 3)
        self.assertEqual(collection.total_issues, 3)
        self.assertTrue(collection.issues.filter(number="3", title="Tomo 3").exists())
        self.assertTrue(
            ComicIssueOwnership.objects.filter(
                user=self.user,
                collection_issue=issue_one,
                physical_owned=True,
            ).exists(),
        )

    def test_refresh_does_not_overwrite_existing_issues_when_enrichment_fails(self):
        first = {
            "source": "whakoom",
            "source_id": "501",
            "source_url": "https://www.whakoom.com/ediciones/501/x",
            "title": "Partially Public Line (2024-)",
            "publisher": "Panini Comics",
            "start_year": 2024,
            "total_issues": 3,
            "issues": [
                {
                    "source": "whakoom",
                    "source_id": "x:1",
                    "number": "1",
                    "title": "Tomo 1",
                    "image": "https://example.com/1.jpg",
                    "source_url": "",
                },
            ],
        }
        rows = [
            {
                "media_id": f"partially_public_line_2024_panini_{number}",
                "title": f"PARTIALLY PUBLIC LINE (2024, PANINI) {number} : REAL {number}",
                "image": f"https://www.tebeosfera.com/{number}.jpg",
            }
            for number in (1, 2, 3)
        ]
        with (
            patch("app.providers.whakoom.fetch_edition", return_value=first),
            patch("app.providers.tebeosfera._search_rows", return_value=(rows, 3)),
        ):
            collection = editorial_collections.import_whakoom_collection(
                self.user,
                "501",
            )["collection"]
        self.assertEqual(collection.issues.get(number="2").title, "Real 2")
        second = {**first, "total_issues": 4}
        with (
            patch("app.providers.whakoom.fetch_edition", return_value=second),
            patch(
                "app.providers.tebeosfera._search_rows",
                return_value=([], 0),
            ),
        ):
            editorial_collections.refresh_editorial_collection(
                collection,
                self.user,
            )
        collection.refresh_from_db()
        issue_two = collection.issues.get(number="2")
        self.assertEqual(issue_two.title, "Real 2")
        self.assertEqual(issue_two.image, "https://www.tebeosfera.com/2.jpg")
        self.assertTrue(
            collection.issues.get(number="4").metadata["whakoom"]["placeholder"],
        )

    def test_refresh_error_is_recorded_on_collection(self):
        collection = editorial_collections.find_or_create_collection(
            title="Broken Line",
            source="whakoom",
            source_id="999",
            source_url="https://www.whakoom.com/ediciones/999/x",
        )
        with patch(
            "app.providers.whakoom.fetch_edition",
            side_effect=RuntimeError("network down"),
        ):
            with self.assertRaises(RuntimeError):
                editorial_collections.refresh_editorial_collection(
                    collection,
                    self.user,
                )
        collection.refresh_from_db()
        self.assertIn("network down", collection.sync_error)

    def test_refresh_due_collections_skips_recent_and_updates_old(self):
        from django.utils import timezone

        old = editorial_collections.find_or_create_collection(
            title="Old Line",
            source="whakoom",
            source_id="700",
            source_url="https://www.whakoom.com/ediciones/700/x",
        )
        recent = editorial_collections.find_or_create_collection(
            title="Recent Line",
            source="whakoom",
            source_id="701",
            source_url="https://www.whakoom.com/ediciones/701/x",
        )
        recent.last_synced_at = timezone.now()
        recent.save(update_fields=["last_synced_at"])
        with patch(
            "app.services.editorial_collections.refresh_editorial_collection",
            return_value={"new_issues": 2},
        ) as refresh:
            stats = editorial_collections.refresh_due_collections()
        self.assertEqual(stats["refreshed"], 1)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(stats["new_issues"], 2)
        self.assertEqual(refresh.call_args.args[0].pk, old.pk)

    def test_refresh_task_runs_due_collections(self):
        from app.tasks_editorial_collections import (
            refresh_editorial_collections_task,
        )

        with patch(
            "app.services.editorial_collections.refresh_due_collections",
            return_value={"refreshed": 1, "skipped": 0, "failed": 0, "new_issues": 1},
        ):
            result = refresh_editorial_collections_task()
        self.assertEqual(result["refreshed"], 1)

    def test_whakoom_import_marks_owned_when_linked_item_is_collected(self):
        existing = self.loose_item("Daredevil: La caída de Kingpin")
        CollectionEntry.objects.create(user=self.user, item=existing)
        parsed = {
            "source": "whakoom",
            "source_id": "4034",
            "source_url": "https://www.whakoom.com/ediciones/4034/x",
            "title": "Libros Grandes Sagas Marvel (1994-1995)",
            "publisher": "Forum",
            "total_issues": 1,
            "issues": [
                {
                    "source": "whakoom",
                    "source_id": "jyhap:8",
                    "number": "8",
                    "title": "Daredevil: La caída de Kingpin",
                    "image": "",
                    "source_url": "",
                },
            ],
        }
        with patch("app.providers.whakoom.fetch_edition", return_value=parsed):
            result = editorial_collections.import_whakoom_collection(self.user, "4034")
        issue = result["collection"].issues.get(number="8")
        self.assertTrue(
            ComicIssueOwnership.objects.filter(
                user=self.user,
                collection_issue=issue,
                physical_owned=True,
            ).exists(),
        )


class WhakoomParserTests(TestCase):
    """The edition parser reads the public Whakoom HTML shape."""

    HTML = """
    <html><head><title>Libros Grandes Sagas Marvel - Whakoom</title></head>
    <body>
      <h1>Libros Grandes Sagas Marvel (1994-1995)</h1>
      <a href="/publisher/15776/planeta_deagostini_comics_-_forum">Planeta DeAgostini Cómics - Forum</a>
      <div>21 cómics</div>
      <div>Rústica</div>
      <div>En curso</div>
      <div>Spanish (Spain)</div>
      <a href="/comics/haF7k/libros_grandes_sagas_marvel_1994-1995/1">
        <img src="https://i1.whakoom.com/small/1.jpg">
        Libros Grandes Sagas Marvel (1994-1995) #1 Los Vengadores (1). Venganza Mortal
      </a>
      <a href="/comics/jyhap/libros_grandes_sagas_marvel_1994-1995/8">
        <img src="https://i1.whakoom.com/small/8.jpg">
        Libros Grandes Sagas Marvel (1994-1995) #8 Daredevil (1). La caída de Kingpin
      </a>
      <a href="/ediciones/4034/libros_grandes_sagas_marvel_1994-1995-rustica/todos">View all</a>
      <h2>About this edition</h2><p>Color.</p>
    </body></html>
    """

    def test_parse_edition_page_returns_parent_and_ordered_deliveries(self):
        edition = whakoom.parse_edition_page(
            self.HTML,
            "https://www.whakoom.com/ediciones/4034/libros_grandes_sagas_marvel_1994-1995-rustica",
        )
        self.assertEqual(edition["source_id"], "4034")
        self.assertEqual(edition["title"], "Libros Grandes Sagas Marvel (1994-1995)")
        self.assertEqual(edition["publisher"], "Forum")
        self.assertEqual(edition["total_issues"], 21)
        self.assertEqual(edition["start_year"], 1994)
        self.assertEqual(edition["end_year"], 1995)
        self.assertEqual(edition["binding"], "Rústica")
        self.assertEqual(edition["status"], "ongoing")
        self.assertEqual(edition["description"], "Color.")
        self.assertEqual(len(edition["issues"]), 2)
        self.assertEqual(edition["issues"][0]["number"], "1")
        self.assertEqual(
            edition["issues"][0]["title"],
            "Los Vengadores (1). Venganza Mortal",
        )
        self.assertEqual(
            edition["issues"][1]["title"],
            "Daredevil (1). La caída de Kingpin",
        )
        self.assertEqual(
            edition["issues"][0]["image"],
            "https://i1.whakoom.com/small/1.jpg",
        )
        self.assertIn("/todos", edition["todos_url"])

    def test_parse_edition_url_accepts_urls_and_numeric_ids(self):
        self.assertEqual(
            whakoom.parse_edition_url("4034"),
            ("4034", "https://www.whakoom.com/ediciones/4034/"),
        )
        self.assertEqual(
            whakoom.parse_edition_url(
                "https://www.whakoom.com/ediciones/4034/libros_grandes_sagas_marvel_1994-1995-rustica",
            )[0],
            "4034",
        )
        with self.assertRaises(ValueError):
            whakoom.parse_edition_url("https://www.whakoom.com/comics/abc/x/1")


class TebeosferaCollectionParsingTests(TestCase):
    """Tebeosfera page metadata exposes its editorial parent and legal deposit."""

    def test_parse_issue_page_reads_collection_line_total_and_deposit(self):
        html = """
        <html><head><meta property="og:title" content="DAREDEVIL (1994, FORUM) 8">
        <meta property="og:image" content="https://example.com/cover.jpg"></head><body>
          <div class="dato">Nº 8 de LIBROS GRANDES SAGAS MARVEL [de 21]</div>
          <div class="dato">FORUM · 1-I-1994</div>
          <div>Formato: RÚSTICA Tamaño: 17 x 24 cm Paginación: 64 págs.
          Depósito Legal: M-12345-1994</div>
        </body></html>
        """
        metadata = tebeosfera._parse_issue_page(html, "daredevil_1994_forum")
        details = metadata["details"]
        self.assertEqual(details["collection_name"], "LIBROS GRANDES SAGAS MARVEL")
        self.assertEqual(details["collection_number"], "8")
        self.assertEqual(details["collection_total"], 21)
        self.assertEqual(details["publisher"], "Forum")
        self.assertEqual(details["legal_deposit"], "M123451994")

    def test_search_result_carries_collection_hints(self):
        result = tebeosfera._search_result_from_row(
            {
                "media_id": "spiderman_2016_panini_39",
                "title": "SPIDERMAN (2016, PANINI) 39 : SPIDER-MAN",
                "image": "https://example.com/39.jpg",
            },
        )
        self.assertEqual(result["collection_name"], "SPIDERMAN")
        self.assertEqual(result["collection_number"], "39")
        self.assertEqual(result["publisher"], "Panini Comics")
        self.assertEqual(result["year"], 2016)


class EditorialCollectionViewsTests(TestCase):
    """Manual assignment, bulk association, import and collection detail UI."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="editorial-views",
            password="x",
        )
        self.user.comic_physical_enabled = True
        self.user.save(update_fields=["comic_physical_enabled"])
        self.client = Client()
        self.client.force_login(self.user)

    def loose_item(self, title="Daredevil: La caída de Kingpin"):
        return Item.objects.create(
            media_id=f"loose-{title}",
            source=Sources.TEBEOSFERA.value,
            media_type=MediaTypes.COMIC.value,
            library_media_type=MediaTypes.COMIC.value,
            title=title,
            image="https://example.com/daredevil.jpg",
        )

    def test_manual_assign_endpoint_creates_collection_and_unassign_removes_it(self):
        item = self.loose_item()
        response = self.client.post(
            reverse("editorial_collection_assign"),
            {
                "item_id": item.pk,
                "collection_title": "Libros Grandes Sagas Marvel",
                "publisher": "Forum",
                "start_year": "1994",
                "number": "8",
                "legal_deposit": "M-12345-1994",
                "next": "/",
            },
        )
        self.assertEqual(response.status_code, 302)
        collection = EditorialCollection.objects.get(title="Libros Grandes Sagas Marvel")
        issue = collection.issues.get(number="8")
        self.assertEqual(issue.item_id, item.pk)
        item.refresh_from_db()
        self.assertEqual(item.legal_deposit, "M123451994")

        response = self.client.post(
            reverse("editorial_collection_assign"),
            {
                "item_id": item.pk,
                "collection_id": collection.pk,
                "action": "unassign",
                "next": "/",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(collection.issues.count(), 0)

    def test_refresh_endpoint_updates_collection_and_redirects(self):
        collection = editorial_collections.find_or_create_collection(
            title="Ongoing Line",
            source="whakoom",
            source_id="800",
            source_url="https://www.whakoom.com/ediciones/800/x",
        )
        with patch(
            "app.services.editorial_collections.refresh_editorial_collection",
            return_value={
                "collection": collection,
                "new_issues": 1,
                "imported": 1,
                "linked": 0,
                "owned": 0,
            },
        ) as refresh:
            response = self.client.post(
                reverse("editorial_collection_refresh"),
                {
                    "collection_id": collection.pk,
                    "next": reverse("editorial_collections"),
                },
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        refresh.assert_called_once()
        self.assertContains(response, "Ongoing Line")

    def test_collections_list_offers_update_for_whakoom_collection(self):
        collection = editorial_collections.find_or_create_collection(
            title="Ongoing Line",
            source="whakoom",
            source_id="801",
            source_url="https://www.whakoom.com/ediciones/801/x",
        )
        response = self.client.get(reverse("editorial_collections"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("editorial_collection_refresh"))
        self.assertContains(response, f'name="collection_id" value="{collection.pk}"')

    def test_bulk_assign_endpoint_sets_numbers_and_returns_json(self):
        items = [self.loose_item(f"Tomo {n}") for n in (1, 2)]
        collection = editorial_collections.find_or_create_collection(
            title="Bulk Line",
            publisher="Forum",
        )
        response = self.client.post(
            reverse("bulk_editorial_collection_assign"),
            {
                "item_ids": ",".join(str(item.pk) for item in items),
                "collection_id": collection.pk,
                "start_number": "4",
                "step": "1",
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["updated"], 2)
        self.assertEqual(
            list(collection.issues.order_by("sort_order").values_list("number", flat=True)),
            ["4", "5"],
        )

    def test_import_endpoint_uses_whakoom_service_and_reports_success(self):
        parsed = {
            "source": "whakoom",
            "source_id": "4034",
            "source_url": "https://www.whakoom.com/ediciones/4034/x",
            "title": "Libros Grandes Sagas Marvel (1994-1995)",
            "publisher": "Forum",
            "total_issues": 1,
            "issues": [
                {
                    "source": "whakoom",
                    "source_id": "x:1",
                    "number": "1",
                    "title": "Los Vengadores",
                    "image": "",
                    "source_url": "",
                },
            ],
        }
        with patch("app.providers.whakoom.fetch_edition", return_value=parsed):
            response = self.client.post(
                reverse("editorial_collection_import"),
                {"url": "https://www.whakoom.com/ediciones/4034/x"},
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        collection = EditorialCollection.objects.get(source_id="4034")
        self.assertEqual(collection.issues.count(), 1)

    def test_collection_detail_page_serves_stored_deliveries_and_ownership(self):
        collection = editorial_collections.find_or_create_collection(
            title="Libros Grandes Sagas Marvel",
            publisher="Forum",
        )
        item = self.loose_item()
        issue = editorial_collections.assign_item_to_collection(
            item,
            collection,
            "8",
            legal_deposit="M-12345-1994",
        )
        response = self.client.get(
            editorial_collections.collection_detail_url(collection),
            {"fragment": "secondary"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Libros Grandes Sagas Marvel")
        self.assertContains(response, "Daredevil: La caída de Kingpin")
        self.assertContains(response, f'name="collection_issue_id" value="{issue.pk}"')

        toggle = self.client.post(
            reverse("toggle_comic_issue_ownership") + "?next=/",
            {
                "media_id": collection.item.media_id,
                "source": collection.item.source,
                "media_title": collection.title,
                "media_image": collection.image,
                "issue_media_id": issue.ownership_key,
                "issue_number": issue.number,
                "title": issue.title,
                "image": issue.image,
                "collection_issue_id": issue.pk,
                "physical_owned": "1",
            },
        )
        self.assertEqual(toggle.status_code, 302)
        ownership = ComicIssueOwnership.objects.get(collection_issue=issue)
        self.assertTrue(ownership.physical_owned)
        self.assertEqual(ownership.comic_item_id, collection.item_id)

    def test_collection_detail_page_renders_every_issue_without_pagination(self):
        collection = editorial_collections.find_or_create_collection(
            title="Long Collection",
            publisher="Panini Comics",
        )
        for number in range(1, 61):
            editorial_collections.upsert_collection_issue(
                collection,
                str(number),
                title=f"Tomo {number}",
                image=f"https://example.com/{number}.jpg",
            )
        response = self.client.get(
            editorial_collections.collection_detail_url(collection),
            {"fragment": "secondary"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["media"]["episodes"]), 60)
        self.assertIsNone(response.context["episode_load_more"])
        self.assertNotContains(response, "Show Episodes")
        self.assertContains(response, "Tomo 1")
        self.assertContains(response, "Tomo 60")

    def test_loose_item_detail_shows_collection_assign_panel(self):
        collection = editorial_collections.find_or_create_collection(
            title="Libros Grandes Sagas Marvel",
            publisher="Forum",
        )
        item = self.loose_item()
        response = self.client.get(
            reverse(
                "media_details",
                kwargs={
                    "source": item.source,
                    "media_type": item.media_type,
                    "media_id": item.media_id,
                    "title": "daredevil",
                },
            ),
            {"fragment": "secondary"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Editorial collection")
        self.assertContains(response, collection.title)
        self.assertContains(response, reverse("editorial_collection_assign"))


class EditorialCollectionSearchTests(TestCase):
    """Local search finds collections and legal deposits, and cards show context."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="editorial-search",
            password="x",
        )
        self.client = Client()
        self.client.force_login(self.user)

    def test_local_search_finds_collection_by_title_publisher_and_number(self):
        collection = editorial_collections.find_or_create_collection(
            title="Libros Grandes Sagas Marvel",
            publisher="Forum",
            start_year=1994,
        )
        editorial_collections.upsert_collection_issue(
            collection,
            "8",
            title="Daredevil: La caída de Kingpin",
        )
        from app.search_views import _local_media_results

        results, total = _local_media_results(
            self.user,
            MediaTypes.COMIC.value,
            'editorial:Forum coleccion:"Libros Grandes Sagas Marvel" year:1994 number:8',
            12,
        )
        self.assertEqual(total, 1)
        self.assertEqual(results[0]["item"].pk, collection.item_id)
        self.assertEqual(
            results[0]["editorial_collection"]["title"],
            "Libros Grandes Sagas Marvel",
        )

    def test_local_search_finds_item_by_legal_deposit(self):
        item = Item.objects.create(
            media_id="legal-item",
            source=Sources.TEBEOSFERA.value,
            media_type=MediaTypes.COMIC.value,
            library_media_type=MediaTypes.COMIC.value,
            title="Daredevil: Justicia ciega",
            legal_deposit="M123451994",
        )
        from app.search_views import _barcode_owned_items

        matches = _barcode_owned_items(
            self.user,
            MediaTypes.COMIC.value,
            "M-12345-1994",
        )
        self.assertEqual([match.pk for match in matches], [item.pk])

    def test_provider_result_card_shows_collection_badge(self):
        from types import SimpleNamespace
        from django.test import RequestFactory
        from app.search_views import _search_card

        request = RequestFactory().get("/search")
        request.user = self.user
        result = {
            "item": {
                "media_id": "8",
                "source": Sources.TEBEOSFERA.value,
                "media_type": MediaTypes.COMIC.value,
                "title": "Daredevil: La caída de Kingpin",
                "image": "https://example.com/8.jpg",
                "collection_name": "Libros Grandes Sagas Marvel",
                "collection_number": "8",
                "publisher": "Forum",
                "year": 1994,
            },
            "media": None,
            "matched_title": None,
        }
        with patch(
            "app.providers.services.get_media_metadata",
            side_effect=lambda *a, **k: {
                "media_id": "8",
                "source": Sources.TEBEOSFERA.value,
                "media_type": MediaTypes.COMIC.value,
                "title": "Daredevil: La caída de Kingpin",
                "image": "https://example.com/8.jpg",
            },
        ):
            card = _search_card(result, user=self.user, request=request, layout="grid")
        text = str(card)
        self.assertIn("Libros Grandes Sagas Marvel", text)
        self.assertIn("#8", text)
        self.assertIn("Forum", text)
