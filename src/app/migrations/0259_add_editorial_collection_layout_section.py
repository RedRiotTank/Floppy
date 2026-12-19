# Add the new sidebar section to users who already saved detail layouts.

from django.conf import settings
from django.db import migrations


FAMILIES = ("media", "comic", "comic_issue")
SECTION = "editorial_collection"


def add_section(layouts):
    if not isinstance(layouts, dict):
        return layouts
    updated = dict(layouts)
    changed = False
    for family in FAMILIES:
        family_layout = updated.get(family)
        if not isinstance(family_layout, dict):
            continue
        sidebar = family_layout.get("sidebar")
        if not isinstance(sidebar, list) or SECTION in sidebar:
            continue
        next_sidebar = list(sidebar)
        if "details" in next_sidebar:
            next_sidebar.insert(next_sidebar.index("details") + 1, SECTION)
        else:
            next_sidebar.append(SECTION)
        next_family = dict(family_layout)
        next_family["sidebar"] = next_sidebar
        updated[family] = next_family
        changed = True
    return updated if changed else layouts


def forwards(apps, schema_editor):
    User = apps.get_model("users", "User")
    for user in User.objects.exclude(detail_page_layouts={}).iterator():
        layouts = user.detail_page_layouts
        updated = add_section(layouts)
        if updated != layouts:
            user.detail_page_layouts = updated
            user.save(update_fields=["detail_page_layouts"])


def backwards(apps, schema_editor):
    User = apps.get_model("users", "User")
    for user in User.objects.exclude(detail_page_layouts={}).iterator():
        layouts = user.detail_page_layouts
        if not isinstance(layouts, dict):
            continue
        updated = dict(layouts)
        changed = False
        for family in FAMILIES:
            family_layout = updated.get(family)
            if not isinstance(family_layout, dict):
                continue
            sidebar = family_layout.get("sidebar")
            if not isinstance(sidebar, list) or SECTION not in sidebar:
                continue
            next_family = dict(family_layout)
            next_family["sidebar"] = [key for key in sidebar if key != SECTION]
            updated[family] = next_family
            changed = True
        if changed:
            user.detail_page_layouts = updated
            user.save(update_fields=["detail_page_layouts"])


class Migration(migrations.Migration):

    dependencies = [
        ("app", "0258_editorialcollection_editorialcollectionissue_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
