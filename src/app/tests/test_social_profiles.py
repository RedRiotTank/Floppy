"""Social profiles, follows, public links, showcase and per-item privacy."""

from datetime import timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from app import local_covers
from app.models import (
    Book,
    Game,
    GameCategoryChoices,
    Item,
    Manga,
    MediaTypes,
    Movie,
    Sources,
    Status,
)
from app.services import reviews as review_service
from users import social
from users.models import (
    Follow,
    ItemPrivacy,
    ProfileShowcaseItem,
    ProfileVisibility,
    User,
)


def _png_upload(name="avatar.png"):
    output = BytesIO()
    Image.new("RGB", (8, 8), "blue").save(output, format="PNG")
    return SimpleUploadedFile(name, output.getvalue(), content_type="image/png")


class SocialProfileTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username="alice",
            password="test-pass-123",
        )
        self.viewer = User.objects.create_user(
            username="bob",
            password="test-pass-123",
        )
        self.movies = []
        for number, title in enumerate(
            ["First Movie", "Second Movie", "Third Movie", "Fourth Movie", "Fifth Movie"],
            start=1,
        ):
            item = Item.objects.create(
                media_id=f"movie-{number}",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.MOVIE.value,
                title=title,
                image="https://image.tmdb.org/t/p/w500/poster.jpg",
            )
            Movie.objects.create(
                item=item,
                user=self.owner,
                status=Status.COMPLETED.value,
                score=9 - number * 0.5 if number < 5 else 5,
                end_date=timezone.now(),
                notes=f"Public review of {title}" if number == 1 else "",
            )
            self.movies.append(item)
        self.movie_row = Movie.objects.get(item=self.movies[0], user=self.owner)
        review_service.set_review_publication(self.movie_row, "public", False)

    def test_profile_shows_bio_avatar_showcase_and_library(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("profile_settings"),
            {
                "bio": "I love movies and comics.",
                "profile_visibility": ProfileVisibility.PUBLIC,
                "avatar": _png_upload(),
                "showcase_present_movie": "1",
                "showcase_movie": [str(item.pk) for item in self.movies],
            },
        )
        self.assertEqual(response.status_code, 302)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.bio, "I love movies and comics.")
        self.assertTrue(local_covers.is_local(self.owner.avatar))
        self.assertEqual(
            ProfileShowcaseItem.objects.filter(user=self.owner).count(),
            4,
        )
        profile = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        self.assertEqual(profile.status_code, 200)
        self.assertContains(profile, "I love movies and comics.")
        self.assertContains(profile, self.owner.avatar)
        self.assertContains(profile, "First Movie")
        self.assertContains(profile, "Fourth Movie")
        self.assertContains(profile, "Public profile link")
        self.assertContains(profile, "<blockquote")
        self.assertContains(profile, "“")
        entries = social.build_library_entries(self.owner, for_owner=True)
        showcase = social.showcase_groups(self.owner, entries)
        self.assertEqual(len(showcase), 1)
        self.assertEqual(
            [entry["title"] for entry in showcase[0]["entries"]],
            ["First Movie", "Second Movie", "Third Movie", "Fourth Movie"],
        )

    def test_profile_settings_has_showcase_search_island(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("profile_settings"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-profile-showcase-search-root")
        self.assertContains(response, 'id="profile-showcase-search-props"')
        self.assertContains(response, "data-showcase-entry")
        self.assertContains(response, 'data-showcase-title="First Movie"')
        self.assertContains(response, "No items match your search.")
        self.assertEqual(
            response.context["showcase_search_props"]["placeholder"],
            "Search showcase...",
        )

    def test_public_profile_link_works_anonymously_and_only_while_public(self):
        path = social.public_profile_path(self.owner)
        self.assertTrue(path.startswith("/u/"))
        self.client.logout()
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "alice")
        self.assertContains(response, "First Movie")
        self.assertContains(response, "Public review of First Movie")

        self.owner.profile_visibility = ProfileVisibility.PRIVATE
        self.owner.save(update_fields=["profile_visibility"])
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_favourites_open_popup_props_and_owner_share_link_notes(self):
        ProfileShowcaseItem.objects.create(
            user=self.owner,
            media_type="movie",
            item=self.movies[0],
            position=0,
        )
        self.movie_row.notes = "Vampiro esiten"
        self.movie_row.review_visibility = "private"
        self.movie_row.save(
            update_fields=["notes", "review_visibility"],
        )
        self.client.force_login(self.owner)
        own = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        self.assertContains(own, "data-profile-favourites-root")
        fav = own.context["favourites_props"]["sections"][0]["entries"][0]
        self.assertEqual(fav["review"], "Vampiro esiten")
        self.assertTrue(fav["href"].startswith("/details/manual/movie/movie-1/"))

        share_path = social.public_profile_path(self.owner)
        owner_share = self.client.get(share_path)
        share_props = owner_share.context["library_props"]
        share_entry = next(
            entry
            for section in share_props["sections"]
            for group in section["statuses"]
            for entry in group["entries"]
            if entry["title"] == "First Movie"
        )
        self.assertEqual(share_entry["review"], "Vampiro esiten")

        self.client.logout()
        anon_share = self.client.get(share_path)
        anon_props = anon_share.context["library_props"]
        anon_entry = next(
            entry
            for section in anon_props["sections"]
            for group in section["statuses"]
            for entry in group["entries"]
            if entry["title"] == "First Movie"
        )
        self.assertEqual(anon_entry["review"], "")
        anon_fav = anon_share.context["favourites_props"]["sections"][0]["entries"][0]
        self.assertEqual(anon_fav["review"], "")
        self.assertEqual(anon_fav["href"], "")

    def test_private_profile_hides_reviews_board_and_review_detail(self):
        self.owner.profile_visibility = ProfileVisibility.PRIVATE
        self.owner.save(update_fields=["profile_visibility"])
        self.client.logout()
        board = self.client.get(
            reverse("user_reviews", kwargs={"username": self.owner.username}),
        )
        self.assertEqual(board.status_code, 302)
        self.assertEqual(
            board["Location"],
            reverse("user_profile", args=[self.owner.username]),
        )
        detail = self.client.get(
            reverse(
                "review_detail",
                kwargs={"review_uuid": self.movie_row.review_uuid},
            ),
        )
        self.assertEqual(detail.status_code, 404)

        Follow.objects.create(
            follower=self.viewer,
            following=self.owner,
            status=Follow.Status.ACCEPTED,
        )
        self.client.force_login(self.viewer)
        self.assertEqual(
            self.client.get(
                reverse("user_reviews", kwargs={"username": self.owner.username}),
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "review_detail",
                    kwargs={"review_uuid": self.movie_row.review_uuid},
                ),
            ).status_code,
            200,
        )

    def test_regenerate_link_rotates_token(self):
        old_path = social.public_profile_path(self.owner)
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("profile_settings"),
            {"action": "regenerate_link"},
        )
        self.assertEqual(response.status_code, 302)
        self.owner.refresh_from_db()
        new_path = social.public_profile_path(self.owner)
        self.assertNotEqual(old_path, new_path)
        self.assertEqual(self.client_class().get(old_path).status_code, 404)
        self.assertEqual(self.client_class().get(new_path).status_code, 200)

    def test_public_follow_auto_accepts_and_unfollow_removes(self):
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse("follow_user", args=[self.owner.username]),
        )
        self.assertEqual(response.status_code, 302)
        relation = Follow.objects.get(follower=self.viewer, following=self.owner)
        self.assertEqual(relation.status, Follow.Status.ACCEPTED)
        self.assertContains(
            self.client.get(reverse("user_profile", args=[self.owner.username])),
            "Unfollow",
        )
        self.client.post(reverse("unfollow_user", args=[self.owner.username]))
        self.assertFalse(
            Follow.objects.filter(follower=self.viewer, following=self.owner).exists(),
        )

    def test_private_profile_requires_acceptance(self):
        self.owner.profile_visibility = ProfileVisibility.PRIVATE
        self.owner.save(update_fields=["profile_visibility"])
        self.client.force_login(self.viewer)

        locked = self.client.get(reverse("user_profile", args=[self.owner.username]))
        self.assertEqual(locked.status_code, 200)
        self.assertContains(locked, "This profile is private")
        self.assertNotContains(locked, "First Movie")

        self.client.post(reverse("follow_user", args=[self.owner.username]))
        relation = Follow.objects.get(follower=self.viewer, following=self.owner)
        self.assertEqual(relation.status, Follow.Status.PENDING)
        pending = self.client.get(reverse("user_profile", args=[self.owner.username]))
        self.assertNotContains(pending, "First Movie")
        self.assertContains(pending, "Follow request pending")

        self.client.force_login(self.owner)
        own = self.client.get(reverse("user_profile", args=[self.owner.username]))
        self.assertContains(own, "Follow requests")
        self.assertContains(own, "bob")
        accepted = self.client.post(
            reverse("accept_follow_request", args=[relation.pk]),
        )
        self.assertEqual(accepted.status_code, 302)
        relation.refresh_from_db()
        self.assertEqual(relation.status, Follow.Status.ACCEPTED)

        self.client.force_login(self.viewer)
        unlocked = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        self.assertContains(unlocked, "First Movie")
        self.assertNotContains(unlocked, "This profile is private")

    def test_followers_and_following_pages(self):
        Follow.objects.create(
            follower=self.viewer,
            following=self.owner,
            status=Follow.Status.ACCEPTED,
        )
        self.client.force_login(self.owner)
        followers = self.client.get(
            reverse("profile_followers", args=[self.owner.username]),
        )
        self.assertEqual(followers.status_code, 200)
        self.assertContains(followers, "bob")
        following = self.client.get(
            reverse("profile_following", args=[self.owner.username]),
        )
        self.assertEqual(following.status_code, 200)
        self.assertContains(following, "This user isn't following anyone yet.")

    def test_item_privacy_hides_library_watched_rating_and_review(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("item_privacy") + "?next=/",
            {
                "item_id": self.movies[0].pk,
                "hide_in_library": "1",
                "hide_watched": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        privacy = ItemPrivacy.objects.get(user=self.owner, item=self.movies[0])
        self.assertTrue(privacy.hide_in_library)
        self.assertTrue(privacy.hide_watched)

        self.client.logout()
        profile = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        self.assertEqual(profile.status_code, 200)
        self.assertNotContains(profile, "First Movie")
        self.assertNotContains(profile, "Public review of First Movie")
        detail = self.client.get(
            reverse(
                "review_detail",
                kwargs={"review_uuid": self.movie_row.review_uuid},
            ),
        )
        self.assertEqual(detail.status_code, 404)

        self.client.force_login(self.owner)
        own = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        self.assertContains(own, "First Movie")

    def test_hide_watched_only_keeps_item_but_hides_status_score_and_review(self):
        self.client.force_login(self.owner)
        self.client.post(
            reverse("item_privacy") + "?next=/",
            {"item_id": self.movies[0].pk, "hide_watched": "1"},
        )
        self.client.logout()
        profile = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        self.assertNotContains(profile, "First Movie")
        self.assertNotContains(profile, "Public review of First Movie")
        entries = social.build_library_entries(self.owner)
        first = next(
            entry
            for entry in entries["movie"]
            if entry["item_id"] == self.movies[0].pk
        )
        self.assertEqual(first["status_label"], "")
        self.assertEqual(first["score_display"], "")
        self.assertFalse(first["completed"])
        self.assertEqual(first["review_text"], "")
        self.assertFalse(first["has_review"])

    def _create_tracker(self, model, media_type, title, **fields):
        item = Item.objects.create(
            media_id=f"{media_type}-{title.lower().replace(' ', '-')}",
            source=Sources.MANUAL.value,
            media_type=media_type,
            title=title,
            image="https://image.tmdb.org/t/p/w500/poster.jpg",
        )
        return model.objects.create(item=item, user=self.owner, **fields)

    def test_profile_favourites_currently_and_unified_activity(self):
        now = timezone.now()
        ProfileShowcaseItem.objects.create(
            user=self.owner,
            media_type="movie",
            item=self.movies[0],
            position=0,
        )
        self._create_tracker(
            Movie,
            MediaTypes.MOVIE.value,
            "Current Movie",
            status=Status.IN_PROGRESS.value,
        )
        self._create_tracker(
            Book,
            MediaTypes.BOOK.value,
            "Current Book",
            status=Status.IN_PROGRESS.value,
            progress=120,
        )
        self._create_tracker(
            Game,
            MediaTypes.GAME.value,
            "Current Game",
            status=Status.IN_PROGRESS.value,
            progress=90,
        )
        self._create_tracker(
            Manga,
            MediaTypes.MANGA.value,
            "Mixed Manga",
            status=Status.COMPLETED.value,
            score=9,
            end_date=now + timedelta(hours=3),
            notes="Manga review",
            review_visibility="public",
        )
        self._create_tracker(
            Book,
            MediaTypes.BOOK.value,
            "Mixed Book",
            status=Status.COMPLETED.value,
            score=8,
            end_date=now + timedelta(hours=2),
        )
        self._create_tracker(
            Game,
            MediaTypes.GAME.value,
            "Mixed Game",
            status=Status.COMPLETED.value,
            score=7,
            end_date=now + timedelta(hours=1),
            notes="Game review",
            review_visibility="public",
        )
        self._create_tracker(
            Manga,
            MediaTypes.MANGA.value,
            "Planned Manga",
            status=Status.PLANNING.value,
            score=10,
            notes="Should not be in activity",
            review_visibility="public",
        )

        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Favourites")
        self.assertContains(response, "Currently")
        self.assertContains(response, "Ratings & Reviews")
        self.assertContains(response, "See all")
        currently = response.context["currently_entries"]
        self.assertEqual(
            {entry["title"] for entry in currently},
            {"Current Movie", "Current Book", "Current Game"},
        )
        activity = response.context["activity_entries"]
        self.assertEqual(len(activity), 5)
        self.assertEqual(
            [entry["title"] for entry in activity[:3]],
            ["Mixed Manga", "Mixed Book", "Mixed Game"],
        )
        self.assertEqual(
            {entry["media_type"] for entry in activity},
            {"movie", "book", "game", "manga"},
        )
        self.assertNotIn(
            "Planned Manga",
            [entry["title"] for entry in activity],
        )
        self.assertEqual(response.context["activity_count"], 8)

        see_all = self.client.get(
            reverse("profile_completed", args=[self.owner.username]),
        )
        self.assertEqual(see_all.status_code, 200)
        self.assertEqual(len(see_all.context["entries"]), 8)
        self.assertContains(see_all, "Mixed Manga")
        self.assertContains(see_all, "Manga review")

    def test_activity_feed_uses_latest_rating_or_review_activity(self):
        now = timezone.now()
        rated_late = self._create_tracker(
            Movie,
            MediaTypes.MOVIE.value,
            "Old Watch Rated Today",
            status=Status.COMPLETED.value,
            score=8,
            end_date=now - timedelta(days=10),
        )
        Movie.objects.filter(pk=rated_late.pk).update(
            scored_at=now + timedelta(minutes=5),
            updated_at=now + timedelta(minutes=5),
        )
        reviewed_late = self._create_tracker(
            Movie,
            MediaTypes.MOVIE.value,
            "Old Watch Reviewed Today",
            status=Status.COMPLETED.value,
            end_date=now - timedelta(days=20),
            notes="Reviewed just now",
        )
        Movie.objects.filter(pk=reviewed_late.pk).update(
            updated_at=now + timedelta(minutes=6),
        )

        entries = social.build_library_entries(self.owner, for_owner=True)
        activity = social.activity_entries(entries)

        self.assertEqual(
            [entry["title"] for entry in activity[:2]],
            ["Old Watch Reviewed Today", "Old Watch Rated Today"],
        )
        self.assertIsNotNone(activity[1]["scored_at"])

    def test_library_sections_are_collapsed_and_grouped_by_status(self):
        self._create_tracker(
            Movie,
            MediaTypes.MOVIE.value,
            "Planning Movie",
            status=Status.PLANNING.value,
        )
        self._create_tracker(
            Movie,
            MediaTypes.MOVIE.value,
            "Paused Movie",
            status=Status.PAUSED.value,
        )
        self._create_tracker(
            Movie,
            MediaTypes.MOVIE.value,
            "Dropped Movie",
            status=Status.DROPPED.value,
        )
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        section = next(
            item
            for item in response.context["library_sections"]
            if item["media_type"] == "movie"
        )
        groups = {group["value"]: group for group in section["status_groups"]}
        self.assertEqual(
            set(groups),
            {"Completed", "In progress", "Planning", "Paused", "Dropped"},
        )
        self.assertEqual(len(groups["Completed"]["entries"]), 5)
        self.assertEqual(
            [entry["title"] for entry in groups["Planning"]["entries"]],
            ["Planning Movie"],
        )
        self.assertEqual(
            [entry["title"] for entry in groups["Paused"]["entries"]],
            ["Paused Movie"],
        )
        self.assertEqual(
            [entry["title"] for entry in groups["Dropped"]["entries"]],
            ["Dropped Movie"],
        )
        html = response.content.decode()
        self.assertIn("data-profile-library-root", html)
        self.assertIn("profile-library-props", html)
        self.assertNotIn("<details open", html)
        props = response.context["library_props"]
        movie_section = next(
            item
            for item in props["sections"]
            if item["mediaType"] == "movie"
        )
        completed = next(
            group
            for group in movie_section["statuses"]
            if group["value"] == "Completed"
        )
        first = next(
            entry
            for entry in completed["entries"]
            if entry["title"] == "First Movie"
        )
        self.assertEqual(first["review"], "Public review of First Movie")
        self.assertEqual(first["score"], "8.5")
        self.assertTrue(
            first["href"].startswith("/details/manual/movie/movie-1/"),
        )
        in_progress = next(
            group
            for group in movie_section["statuses"]
            if group["value"] == "In progress"
        )
        self.assertEqual(in_progress["entries"], [])
        self.assertIn("No In Progress items.", in_progress["emptyLabel"])
        planning = next(
            group
            for group in movie_section["statuses"]
            if group["value"] == "Planning"
        )
        self.assertEqual(
            [entry["title"] for entry in planning["entries"]],
            ["Planning Movie"],
        )
        self.assertEqual(props["labels"]["noRating"], "No rating")
        self.assertEqual(props["labels"]["openEntry"], "Open entry")

    def test_game_library_has_online_loop_status_group(self):
        self._create_tracker(
            Game,
            MediaTypes.GAME.value,
            "Loop Game",
            status=Status.IN_PROGRESS.value,
            category=GameCategoryChoices.ENDLESS,
        )
        self._create_tracker(
            Game,
            MediaTypes.GAME.value,
            "Standard Game",
            status=Status.COMPLETED.value,
        )
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        section = next(
            item
            for item in response.context["library_sections"]
            if item["media_type"] == "game"
        )
        groups = {group["value"]: group for group in section["status_groups"]}
        self.assertIn("online_loop", groups)
        self.assertEqual(groups["online_loop"]["label"], "Online/Loop games")
        self.assertEqual(
            [entry["title"] for entry in groups["online_loop"]["entries"]],
            ["Loop Game"],
        )
        self.assertEqual(
            [entry["title"] for entry in groups["Completed"]["entries"]],
            ["Standard Game"],
        )
        self.assertEqual(groups["In progress"]["entries"], [])
        props = next(
            item
            for item in response.context["library_props"]["sections"]
            if item["mediaType"] == "game"
        )
        prop_groups = {group["value"]: group for group in props["statuses"]}
        self.assertEqual(prop_groups["online_loop"]["label"], "Online/Loop games")
        self.assertEqual(
            [entry["title"] for entry in prop_groups["online_loop"]["entries"]],
            ["Loop Game"],
        )

    def test_library_popup_has_no_entry_link_for_anonymous_viewers(self):
        self.movie_row.review_contains_spoilers = True
        self.movie_row.save(update_fields=["review_contains_spoilers"])
        self.client.logout()
        response = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        html = response.content.decode()
        self.assertIn("data-profile-library-root", html)
        props = response.context["library_props"]
        entries = [
            entry
            for section in props["sections"]
            for group in section["statuses"]
            for entry in group["entries"]
        ]
        self.assertTrue(entries)
        self.assertTrue(all(entry["href"] == "" for entry in entries))
        first = next(
            entry for entry in entries if entry["title"] == "First Movie"
        )
        self.assertTrue(first["spoiler"])
        self.assertEqual(first["review"], "")
        self.assertIn("This review contains spoilers.", props["labels"]["spoiler"])
        self.assertNotIn("Public review of First Movie", html)

    def test_private_profile_blocks_completed_activity_page(self):
        self.owner.profile_visibility = ProfileVisibility.PRIVATE
        self.owner.save(update_fields=["profile_visibility"])
        self.client.logout()
        response = self.client.get(
            reverse("profile_completed", args=[self.owner.username]),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"],
            reverse("user_profile", args=[self.owner.username]),
        )
        Follow.objects.create(
            follower=self.viewer,
            following=self.owner,
            status=Follow.Status.ACCEPTED,
        )
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse("profile_completed", args=[self.owner.username]),
        )
        self.assertEqual(response.status_code, 200)

    def test_people_directory_lists_active_users(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse("people_directory"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "alice")
        self.assertEqual(
            [person.username for person in response.context["people"]],
            ["alice"],
        )

    def test_profile_page_has_private_link_disabled(self):
        self.owner.profile_visibility = ProfileVisibility.PRIVATE
        self.owner.save(update_fields=["profile_visibility"])
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("user_profile", args=[self.owner.username]),
        )
        self.assertNotContains(response, "Public profile link")
        self.assertContains(response, "Only accepted followers")
        settings = self.client.get(reverse("profile_settings"))
        self.assertNotContains(settings, "Copy link")
