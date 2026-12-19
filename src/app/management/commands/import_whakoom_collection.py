"""Import a public Whakoom edition URL into an editorial collection."""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from app.services import editorial_collections


class Command(BaseCommand):
    """Import one Whakoom edition page as a shared collection."""

    help = "Import a Whakoom edition URL (or numeric edition id) into Floppy."

    def add_arguments(self, parser):
        """Register the edition URL/id and optional owner username."""
        parser.add_argument("url", help="Whakoom edition URL or numeric id")
        parser.add_argument(
            "--username",
            default="",
            help="User recorded as creator/owner for matched items",
        )

    def handle(self, *args, **options):
        """Run the importer and report counts."""
        user = None
        if options["username"]:
            try:
                user = get_user_model().objects.get(username=options["username"])
            except get_user_model().DoesNotExist as error:
                raise CommandError("Unknown user.") from error
        try:
            result = editorial_collections.import_whakoom_collection(
                user,
                options["url"],
            )
        except Exception as error:
            raise CommandError(str(error)) from error
        collection = result["collection"]
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {collection.title}: {result['imported']} issues, "
                f"{result['linked']} linked, {result['owned']} marked owned.",
            ),
        )
