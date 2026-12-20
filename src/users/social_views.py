"""Social profile pages, editing, follow actions and item privacy."""

from __future__ import annotations

from contextlib import suppress

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required, login_required
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.utils.translation import gettext as _

from app import helpers, image_cache, local_covers
from app.models import Item
from app.models.choices import ReviewVisibility
from app.services import reviews as review_service
from lists.models import CustomList, CustomListItem
from users import social
from users.models import ProfileVisibility, User

PROFILE_SETTINGS_LABEL = "Profile"


def _attach_cached_covers(custom_lists):
    """Use the list browser's cached-cover helper without duplicating it."""
    from lists.views_list_browse import _attach_cached_covers as attach

    return attach(custom_lists)


def _public_lists_for(profile_user):
    public_lists = list(
        CustomList.objects.filter(
            owner=profile_user,
            visibility="public",
        )
        .select_related("owner")
        .annotate(items_count=Count("items", distinct=True))
        .prefetch_related("collaborators", "items")
        .order_by("-id"),
    )
    _attach_cached_covers(public_lists)
    tag_map = {}
    for custom_list in public_lists:
        tags = [
            tag.strip()
            for tag in (custom_list.tags or [])
            if isinstance(tag, str) and tag.strip()
        ]
        if not tags:
            tag_map.setdefault("Untagged", []).append(custom_list)
            continue
        for tag in tags:
            tag_map.setdefault(tag, []).append(custom_list)

    def _tag_sort_key(tag_name):
        return (tag_name == "Untagged", tag_name.lower())

    tag_sections = [
        {"tag": tag_name, "lists": tag_map[tag_name]}
        for tag_name in sorted(tag_map, key=_tag_sort_key)
    ]
    return public_lists, tag_sections


def _avatar_url(profile_user):
    avatar = (profile_user.avatar or "").strip()
    if avatar:
        return avatar
    return ""


def _profile_popup_labels():
    return {
        "rating": _("Rating"),
        "review": _("Review"),
        "noRating": _("No rating"),
        "noReview": _("No review"),
        "spoiler": _("This review contains spoilers."),
        "openEntry": _("Open entry"),
        "close": _("Close"),
        "expand": _("Expand section"),
        "collapse": _("Collapse section"),
    }


def _profile_entry_props(entry, *, viewer_authenticated):
    image = entry.get("image") or ""
    return {
        "id": entry["item_id"],
        "title": entry["title"],
        "image": image_cache.rewrite_image_url(image) if image else "",
        "mediaType": entry["media_type_label"],
        "statusLabel": entry.get("status_label", ""),
        "score": entry["score_display"],
        "review": entry["review_text"],
        "spoiler": bool(entry["review_spoiler"]),
        "href": entry["href"] if viewer_authenticated else "",
    }


def _profile_library_props(sections, *, viewer_authenticated):
    """Return JSON-safe props for the shared profile library island."""
    payload_sections = []
    for section in sections:
        statuses = []
        for group in section["status_groups"]:
            entries = [
                _profile_entry_props(entry, viewer_authenticated=viewer_authenticated)
                for entry in group["entries"]
            ]
            if group["value"] == "online_loop":
                empty_label = _("No online/loop games.")
            else:
                empty_label = _("No %(status)s items.") % {
                    "status": group["label"],
                }
            statuses.append(
                {
                    "value": group["value"],
                    "label": group["label"],
                    "emptyLabel": empty_label,
                    "entries": entries,
                },
            )
        payload_sections.append(
            {
                "mediaType": section["media_type"],
                "label": section["label"],
                "count": len(section["entries"]),
                "statuses": statuses,
            },
        )
    return {
        "sections": payload_sections,
        "labels": _profile_popup_labels(),
    }


def _profile_favourites_props(sections, *, viewer_authenticated):
    """Return JSON-safe props for the Favourites popup island."""
    return {
        "sections": [
            {
                "mediaType": section["media_type"],
                "label": section["label"],
                "entries": [
                    _profile_entry_props(
                        entry,
                        viewer_authenticated=viewer_authenticated,
                    )
                    for entry in section["entries"]
                ],
            }
            for section in sections
        ],
        "labels": _profile_popup_labels(),
    }


def _redirect_safe(request, fallback):
    next_url = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect(fallback)


def _build_profile_context(request, profile_user, *, public_link_access=False):
    viewer = request.user
    access = (
        "public_link"
        if public_link_access
        else social.profile_access(viewer, profile_user)
    )
    viewer_is_profile_owner = bool(
        viewer.is_authenticated and viewer.pk == profile_user.pk
    )
    is_own = bool(not public_link_access and viewer_is_profile_owner)
    # The owner keeps their private notes when opening their own share link;
    # everyone else still gets the public view.
    is_owner_view = viewer_is_profile_owner
    allowed = access in {"owner", "public", "follower", "public_link"}
    public_profile = profile_user.profile_visibility == ProfileVisibility.PUBLIC
    follow = social.follow_state(viewer, profile_user)
    public_link_path = ""
    public_link_url = ""
    if is_own and public_profile:
        public_link_path = social.public_profile_path(profile_user)
        if public_link_path:
            public_link_url = request.build_absolute_uri(public_link_path)

    base_template = (
        "base_public.html"
        if not viewer.is_authenticated
        else "base.html"
    )
    context = {
        "user": viewer,
        "profile_user": profile_user,
        "profile_avatar": _avatar_url(profile_user),
        "profile_avatar_initial": (profile_user.username[:1] or "?").upper(),
        "profile_bio": profile_user.bio or "",
        "profile_visibility": profile_user.profile_visibility,
        "is_profile_public": public_profile,
        "is_own_profile": is_own,
        "public_view": not viewer.is_authenticated,
        "public_link_access": public_link_access,
        "base_template": base_template,
        "profile_access": access,
        "profile_locked": not allowed,
        "profile_username": profile_user.username,
        "follow_state": follow,
        "followers_count": social.followers_count(profile_user),
        "following_count": social.following_count(profile_user),
        "pending_requests": (
            social.pending_follow_requests(profile_user) if is_own else []
        ),
        "profile_public_link": public_link_url,
        "profile_settings_url": reverse("profile_settings"),
        "profile_url": reverse("user_profile", args=[profile_user.username]),
        "people_url": reverse("people_directory"),
        "custom_lists": [],
        "tag_sections": [],
        "showcase_sections": [],
        "favourites_props": None,
        "currently_entries": [],
        "activity_entries": [],
        "activity_count": 0,
        "library_sections": [],
        "library_total": 0,
        "activity_url": reverse(
            "profile_completed",
            args=[profile_user.username],
        ),
        "library_props": None,
    }
    if not allowed:
        return context

    entries_by_type = social.build_library_entries(
        profile_user,
        for_owner=is_owner_view,
    )
    context["showcase_sections"] = social.showcase_groups(
        profile_user,
        entries_by_type,
        for_owner=is_owner_view,
    )
    context["favourites_props"] = _profile_favourites_props(
        context["showcase_sections"],
        viewer_authenticated=viewer.is_authenticated,
    )
    context["currently_entries"] = social.currently_entries(entries_by_type)
    all_activity = social.activity_entries(entries_by_type)
    context["activity_entries"] = all_activity[:5]
    context["activity_count"] = len(all_activity)
    library_sections = social.library_sections(entries_by_type)
    context["library_sections"] = library_sections
    context["library_total"] = sum(
        len(section["entries"]) for section in library_sections
    )
    context["library_props"] = _profile_library_props(
        library_sections,
        viewer_authenticated=viewer.is_authenticated,
    )

    public_lists, tag_sections = _public_lists_for(profile_user)
    context["custom_lists"] = public_lists
    context["tag_sections"] = tag_sections
    return context


@login_not_required
@never_cache
@require_GET
def profile_view(request, username):
    """Return a user's social profile, respecting its visibility settings."""
    profile_user = get_object_or_404(User, username=username)
    return render(
        request,
        "lists/user_profile.html",
        _build_profile_context(request, profile_user),
    )


@login_not_required
@never_cache
@require_GET
def public_profile_view(request, token):
    """Return a public profile through its shareable link."""
    profile_user = social.user_for_public_token(token)
    if profile_user is None:
        raise Http404
    return render(
        request,
        "lists/user_profile.html",
        _build_profile_context(
            request,
            profile_user,
            public_link_access=True,
        ),
    )


def _discard_avatar_file(old_value):
    if not old_value or not local_covers.is_local(old_value):
        return
    if User.objects.filter(avatar=old_value).exists():
        return
    name = old_value.removeprefix(local_covers.COVER_URL_PREFIX)
    path = local_covers.path_for(name)
    if path is not None:
        with suppress(OSError):
            path.unlink()


@login_not_required
@never_cache
@require_GET
def profile_completed_view(request, username):
    """Show every completed rating/review entry for one profile."""
    profile_user = get_object_or_404(User, username=username)
    if not social.is_profile_visible_to(request.user, profile_user):
        return redirect("user_profile", username=profile_user.username)
    is_owner_view = bool(
        request.user.is_authenticated
        and request.user.pk == profile_user.pk
    )
    entries_by_type = social.build_library_entries(
        profile_user,
        for_owner=is_owner_view,
    )
    entries = social.activity_entries(entries_by_type)
    page = Paginator(entries, 50).get_page(request.GET.get("page"))
    base_template = (
        "base_public.html"
        if not request.user.is_authenticated
        else "base.html"
    )
    return render(
        request,
        "users/profile_completed.html",
        {
            "user": request.user,
            "profile_user": profile_user,
            "entries": page.object_list,
            "page_obj": page,
            "base_template": base_template,
            "public_view": not request.user.is_authenticated,
            "profile_username": profile_user.username,
            "profile_url": reverse(
                "user_profile",
                args=[profile_user.username],
            ),
        },
    )


@login_required
@require_GET
def my_profile(request):
    """Open the signed-in user's own profile."""
    return redirect("user_profile", username=request.user.username)


@login_required
@require_http_methods(["GET", "POST"])
def profile_settings(request):
    """Edit bio, avatar, visibility and showcase picks for the current user."""
    user = request.user
    errors = []
    if request.method == "POST":
        action = request.POST.get("action", "save")
        if action == "regenerate_link":
            if user.profile_visibility == ProfileVisibility.PUBLIC:
                social.regenerate_profile_share_token(user)
                messages.success(request, _("Public profile link regenerated."))
            else:
                messages.error(
                    request,
                    _("Set your profile to public before generating a public link."),
                )
            return redirect("profile_settings")

        bio = (request.POST.get("bio") or "").strip()
        if len(bio) > 2000:
            errors.append(_("Your bio must be 2000 characters or fewer."))
        visibility = (request.POST.get("profile_visibility") or "").strip()
        if visibility not in ProfileVisibility.values:
            visibility = ProfileVisibility.PUBLIC
        avatar_upload = request.FILES.get("avatar")
        remove_avatar = request.POST.get("remove_avatar") == "1"
        new_avatar = ""
        if avatar_upload is not None:
            if avatar_upload.size > local_covers.MAX_COVER_BYTES:
                errors.append(_("That image is larger than 10 MB."))
            else:
                try:
                    new_avatar = local_covers.store_bytes(avatar_upload.read())
                except local_covers.CoverError as error:
                    errors.append(str(error))
        if not errors:
            old_avatar = user.avatar
            update_fields = ["bio", "profile_visibility"]
            user.bio = bio
            user.profile_visibility = visibility
            if new_avatar:
                user.avatar = new_avatar
                update_fields.append("avatar")
            elif remove_avatar:
                user.avatar = ""
                update_fields.append("avatar")
            if visibility == ProfileVisibility.PUBLIC:
                social.ensure_profile_share_token(user)
            user.save(update_fields=update_fields)
            if old_avatar and old_avatar != user.avatar:
                _discard_avatar_file(old_avatar)

            selection = {}
            for media_type in social.PROFILE_MEDIA_TYPES:
                marker = f"showcase_present_{media_type}"
                if marker in request.POST:
                    selection[media_type] = request.POST.getlist(
                        f"showcase_{media_type}",
                    )
            social.save_showcase(user, selection)
            messages.success(request, _("Profile updated."))
            return redirect("user_profile", username=user.username)

    entries_by_type = social.build_library_entries(user, for_owner=True)
    categories = social.grouped_sections(entries_by_type)
    selected = social.selected_showcase_item_ids(user)
    for category in categories:
        media_type = category["media_type"]
        category["selected_ids"] = selected.get(media_type, set())
        category["selected_count"] = len(category["selected_ids"])
    public_link_url = ""
    if user.profile_visibility == ProfileVisibility.PUBLIC:
        path = social.public_profile_path(user)
        if path:
            public_link_url = request.build_absolute_uri(path)
    return render(
        request,
        "users/profile_settings.html",
        {
            "user": user,
            "errors": errors,
            "showcase_categories": categories,
            "profile_visibility": user.profile_visibility,
            "profile_avatar": user.avatar or "",
            "profile_bio": user.bio or "",
            "public_link_url": public_link_url,
            "showcase_limit": social.SHOWCASE_LIMIT,
            "showcase_search_props": {
                "label": _("Search showcase"),
                "placeholder": _("Search showcase..."),
                "clearLabel": _("Clear search"),
            },
        },
    )


@login_required
@require_POST
def follow_view(request, username):
    target = get_object_or_404(User, username=username)
    if not social.can_follow_target(request.user, target):
        messages.error(request, _("You cannot follow this account."))
        return _redirect_safe(request, reverse("user_profile", args=[target.username]))
    status = social.follow_user(request.user, target)
    if status == "accepted":
        messages.success(request, _("You are now following %(username)s.") % {"username": target.username})
    else:
        messages.success(request, _("Follow request sent to %(username)s.") % {"username": target.username})
    return _redirect_safe(request, reverse("user_profile", args=[target.username]))


@login_required
@require_POST
def unfollow_view(request, username):
    target = get_object_or_404(User, username=username)
    social.unfollow_user(request.user, target)
    messages.success(request, _("You are no longer following %(username)s.") % {"username": target.username})
    return _redirect_safe(request, reverse("user_profile", args=[target.username]))


@login_required
@require_POST
def accept_follow_request_view(request, request_id):
    if not social.accept_follow_request(request.user, request_id):
        raise Http404
    messages.success(request, _("Follow request accepted."))
    return _redirect_safe(request, reverse("user_profile", args=[request.user.username]))


@login_required
@require_POST
def reject_follow_request_view(request, request_id):
    if not social.reject_follow_request(request.user, request_id):
        raise Http404
    messages.success(request, _("Follow request declined."))
    return _redirect_safe(request, reverse("user_profile", args=[request.user.username]))


def _connections_context(request, username, *, mode):
    profile_user = get_object_or_404(User, username=username)
    if not social.is_profile_visible_to(request.user, profile_user):
        return None
    if mode == "followers":
        connections = social.followers_for(profile_user)
        title = _("Followers")
    else:
        connections = social.following_for(profile_user)
        title = _("Following")
    base_template = (
        "base_public.html"
        if not request.user.is_authenticated
        else "base.html"
    )
    return {
        "user": request.user,
        "profile_user": profile_user,
        "profile_avatar": profile_user.avatar or "",
        "profile_avatar_initial": (profile_user.username[:1] or "?").upper(),
        "connections": connections,
        "connections_title": title,
        "profile_username": profile_user.username,
        "public_view": not request.user.is_authenticated,
        "base_template": base_template,
        "profile_url": reverse("user_profile", args=[profile_user.username]),
    }


@login_not_required
@never_cache
@require_GET
def followers_view(request, username):
    context = _connections_context(request, username, mode="followers")
    if context is None:
        return redirect("user_profile", username=username)
    return render(request, "users/profile_connections.html", context)


@login_not_required
@never_cache
@require_GET
def following_view(request, username):
    context = _connections_context(request, username, mode="following")
    if context is None:
        return redirect("user_profile", username=username)
    return render(request, "users/profile_connections.html", context)


@login_required
@never_cache
@require_GET
def people_directory(request):
    """Browse active people on the instance and open their profiles."""
    users = (
        User.objects.filter(
            is_active=True,
            is_test_account=False,
            is_demo=False,
        )
        .exclude(pk=request.user.pk)
        .order_by("username")
    )
    search = (request.GET.get("q") or "").strip()
    if search:
        users = users.filter(
            Q(username__icontains=search) | Q(bio__icontains=search),
        )
    page = Paginator(users, 24).get_page(request.GET.get("page"))
    return render(
        request,
        "users/people_directory.html",
        {
            "user": request.user,
            "page_obj": page,
            "people": page.object_list,
            "search": search,
            "profile_username": "",
        },
    )


@login_required
@require_POST
def item_privacy_view(request):
    """Save the per-item visibility switches from a detail page."""
    item_id = (request.POST.get("item_id") or "").strip()
    if not item_id.isdigit():
        raise Http404
    item = get_object_or_404(Item, pk=int(item_id))
    hide_in_library = request.POST.get("hide_in_library") == "1"
    hide_watched = request.POST.get("hide_watched") == "1"
    social.set_item_privacy(
        request.user,
        item,
        hide_in_library=hide_in_library,
        hide_watched=hide_watched,
    )
    messages.success(request, _("Item privacy updated."))
    return helpers.redirect_back(request)
