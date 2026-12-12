from django.db import models


class AISearchRateLimit(models.Model):
    """
    Tracks temporary AI search usage without storing search messages
    or directly identifiable IP addresses.
    """

    ip_hash = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
    )

    window_start = models.DateTimeField()

    request_count = models.PositiveIntegerField(default=0)

    class Meta:
        indexes = [
            models.Index(
                fields=["window_start"],
                name="ai_rate_window_idx",
            ),
        ]
        verbose_name = "AI search rate limit"
        verbose_name_plural = "AI search rate limits"

    def __str__(self):
        return f"AI search rate limit: {self.ip_hash[:12]}"