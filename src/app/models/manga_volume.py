from django.db import models

from app.models.choices import Status


class MangaVolume(models.Model):
    """A tracked manga volume for a specific edition."""

    manga = models.ForeignKey(
        "app.Manga",
        on_delete=models.CASCADE,
        related_name="volumes",
    )
    edition = models.CharField(max_length=64)
    edition_label = models.CharField(max_length=255, blank=True, default="")
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=500)
    image = models.URLField(max_length=500, blank=True, default="")
    image_override = models.URLField(max_length=500, blank=True, default="")
    publisher = models.CharField(max_length=255, blank=True, default="")
    isbn = models.CharField(max_length=32, blank=True, default="")
    physical_owned = models.BooleanField(default=False)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        null=True,
        blank=True,
        default=None,
    )
    score = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
    )
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Meta options for the model."""

        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(
                fields=["manga", "edition", "number"],
                name="app_mangavolume_unique_edition_number",
            ),
        ]

    def __str__(self):
        """Return the edition and volume number."""
        return f"{self.edition_label or self.edition} #{self.number}"
