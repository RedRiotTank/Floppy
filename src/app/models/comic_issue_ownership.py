from django.conf import settings
from django.db import models


class ComicIssueOwnership(models.Model):
    """Physical ownership of one issue/tomo inside a comic volume."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="comic_issue_ownerships",
    )
    comic_item = models.ForeignKey(
        "app.Item",
        on_delete=models.CASCADE,
        related_name="comic_issue_ownerships",
    )
    collection_issue = models.ForeignKey(
        "app.EditorialCollectionIssue",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="ownerships",
    )
    issue_media_id = models.CharField(max_length=100)
    issue_number = models.CharField(max_length=50, blank=True, default="")
    title = models.CharField(max_length=500, blank=True, default="")
    image = models.URLField(max_length=500, blank=True, default="")
    physical_owned = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """One ownership row per user, comic volume and source issue."""

        ordering = ["issue_number", "issue_media_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "comic_item", "issue_media_id"],
                name="app_comicissueownership_unique_issue",
            ),
            models.UniqueConstraint(
                fields=["user", "collection_issue"],
                condition=models.Q(collection_issue__isnull=False),
                name="app_comicissueownership_unique_collection_issue",
            ),
        ]

    def __str__(self):
        """Return the issue label and ownership state."""
        label = self.title or f"Issue {self.issue_number}" or self.issue_media_id
        return f"{self.comic_item.title} — {label}"
