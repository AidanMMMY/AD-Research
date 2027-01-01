"""Positive full-text input for tests of downstream consumers."""

from app.services.news.acceptance import stamp


def checked_story(row):
    row.full_content = (
        (row.body or row.title or "")
        + "\n"
        + "A complete article with context and a closing paragraph. " * 6
    )
    row.full_content_fetched_at = row.published_at
    row.ai_cleanup_status = "cleaned"
    stamp(row, "fetch")
    digest = row.engagement["reading_check"]["sha256"]
    row.engagement = {
        **row.engagement,
        "rating_input_sha256": digest,
        "summary_input_sha256": digest,
    }
    return row
