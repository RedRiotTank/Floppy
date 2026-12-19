from django.conf import settings
from django.db import models

from app.identifiers import (
    normalize_collection_title,
    normalize_legal_deposit,
    publisher_key,
)
from app.models.choices import MediaTypes


class EditorialCollection(models.Model):
    """A shared catalog parent for an editorial line or edition."""

    class Kind(models.TextChoices):
        """The kind of parent collection a row describes."""

        EDITORIAL_LINE = "editorial_line", "Editorial line"
        EDITION = "edition", "Edition"
        OMNIBUS = "omnibus", "Omnibus"
        ORIGINAL_SERIES = "original_series", "Original series"

    media_type = models.CharField(
        max_length=10,
        choices=((MediaTypes.COMIC.value, "Comic"), (MediaTypes.BOOK.value, "Book")),
        default=MediaTypes.COMIC.value,
    )
    title = models.CharField(max_length=500)
    normalized_title = models.CharField(max_length=500, blank=True, default="", db_index=True)
    publisher = models.CharField(max_length=255, blank=True, default="")
    normalized_publisher = models.CharField(
        max_length=255,
        blank=True,
        default="",
        db_index=True,
    )
    kind = models.CharField(
        max_length=20,
        choices=Kind.choices,
        default=Kind.EDITORIAL_LINE,
    )
    start_year = models.PositiveSmallIntegerField(null=True, blank=True)
    end_year = models.PositiveSmallIntegerField(null=True, blank=True)
    total_issues = models.PositiveIntegerField(null=True, blank=True)
    language = models.CharField(max_length=20, blank=True, default="es")
    country = models.CharField(max_length=100, blank=True, default="")
    format = models.CharField(max_length=100, blank=True, default="")
    binding = models.CharField(max_length=100, blank=True, default="")
    description = models.TextField(blank=True, default="")
    image = models.TextField(blank=True, default="")
    source = models.CharField(max_length=20, blank=True, default="manual")
    source_id = models.CharField(max_length=100, blank=True, default="")
    source_url = models.TextField(blank=True, default="")
    external_ids = models.JSONField(default=dict, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    item = models.OneToOneField(
        "app.Item",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="editorial_collection",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    last_synced_at = models.DateTimeField(null=True, blank=True)
    sync_enabled = models.BooleanField(default=True)
    sync_error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Catalog constraints and lookup indexes."""

        ordering = ["normalized_title", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "source_id"],
                condition=~models.Q(source_id=""),
                name="app_editorialcollection_source_unique",
            ),
        ]
        indexes = [
            models.Index(
                fields=["normalized_publisher", "normalized_title"],
                name="app_editcoll_pub_title_idx",
            ),
            models.Index(
                fields=["media_type", "normalized_title"],
                name="app_editcoll_type_title_idx",
            ),
        ]

    def save(self, *args, **kwargs):
        """Keep normalized lookup keys in step with the display values."""
        self.normalized_title = normalize_collection_title(self.title)
        self.normalized_publisher = publisher_key(self.publisher)
        super().save(*args, **kwargs)

    def __str__(self):
        """Return the collection title."""
        return self.title


class EditorialCollectionIssue(models.Model):
    """One numbered delivery/tomo inside an editorial collection."""

    collection = models.ForeignKey(
        EditorialCollection,
        on_delete=models.CASCADE,
        related_name="issues",
    )
    number = models.CharField(max_length=50)
    sort_order = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    title = models.CharField(max_length=500, blank=True, default="")
    subtitle = models.CharField(max_length=500, blank=True, default="")
    image = models.TextField(blank=True, default="")
    published_at = models.DateField(null=True, blank=True)
    publisher = models.CharField(max_length=255, blank=True, default="")
    isbn = models.JSONField(default=list, blank=True)
    legal_deposit = models.CharField(max_length=100, blank=True, default="", db_index=True)
    barcode = models.CharField(max_length=100, blank=True, default="")
    source = models.CharField(max_length=20, blank=True, default="manual")
    source_id = models.CharField(max_length=100, blank=True, default="")
    source_url = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    item = models.ForeignKey(
        "app.Item",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="editorial_collection_issues",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """One numbered slot per collection, with fast item lookups."""

        ordering = ["collection_id", "sort_order", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["collection", "number"],
                name="app_editorialcollectionissue_unique_number",
            ),
        ]
        indexes = [
            models.Index(
                fields=["collection", "sort_order"],
                name="app_editcollissue_order_idx",
            ),
            models.Index(fields=["item"], name="app_editcollissue_item_idx"),
        ]

    def save(self, *args, **kwargs):
        """Normalize stored legal deposit text."""
        self.legal_deposit = normalize_legal_deposit(self.legal_deposit)
        if not self.sort_order:
            from app.identifiers import issue_sort_order

            self.sort_order = issue_sort_order(self.number)
        super().save(*args, **kwargs)

    @property
    def display_number(self):
        """Return the delivery number as it should be shown."""
        return f"#{self.number}" if self.number else ""

    @property
    def ownership_key(self):
        """Return the stable key used by ComicIssueOwnership rows."""
        return f"collection-issue-{self.pk}" if self.pk else ""

    def __str__(self):
        """Return collection and delivery number."""
        return f"{self.collection.title} #{self.number}"

    def as_issue_dict(self):
        """Return the metadata shape comic detail pages consume."""
        return {
            "media_id": self.ownership_key,
            "source": self.source or self.collection.source or "manual",
            "media_type": MediaTypes.COMIC_ISSUE.value,
            "title": self.title or f"{self.collection.title} #{self.number}",
            "issue_number": self.number,
            "cover_date": self.published_at.isoformat() if self.published_at else "",
            "image": self.image or "",
            "image_large": self.image or "",
            "isbn": next(iter(self.isbn or []), ""),
            "legal_deposit": self.legal_deposit or "",
            "collection_issue_id": self.pk,
            "collection_number": self.number,
            "history": [],
        }
