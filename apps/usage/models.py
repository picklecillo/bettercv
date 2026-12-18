from django.db import models


class DailyUsage(models.Model):
    """
    How many Claude-backed tool runs a key has used on a given day.

    Keys are either SITE_KEY (all visitors combined) or "session:<hash>"
    (one visitor's session). Rows are tiny and never read after their day.
    """
    day = models.DateField()
    key = models.CharField(max_length=80)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['day', 'key'], name='usage_unique_day_key'),
        ]

    def __str__(self):
        return f"{self.day} {self.key}: {self.count}"
