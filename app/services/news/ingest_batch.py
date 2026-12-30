"""Only committed and read-back article IDs can enter downstream workflows."""

from collections import Counter, defaultdict

from sqlalchemy import select

from app.services.news._model_loader import NewsArticle
from app.services.news.normalizer import NewsNormalizer


def persist_batch(db, articles, outcomes=None):
    """Own the outer transaction. A failed commit must never publish guessed IDs."""
    counts = defaultdict(Counter)
    staged = {}
    committed = False
    try:
        normalizer = NewsNormalizer(db)
        for raw in articles:
            row, reason = normalizer.normalize_with_reason(raw)
            if row is None:
                counts[raw.source][reason] += 1
            else:
                staged[row.id] = (row.source, row.source_id, row.url_hash)
        db.commit()
        committed = True
        if not staged:
            return {}
        keys = db.execute(
            select(
                NewsArticle.id, NewsArticle.source, NewsArticle.source_id, NewsArticle.url_hash
            ).where(NewsArticle.id.in_(staged))
        )
        persisted = {
            key
            for key, source, native_id, digest in keys
            if staged[key] == (source, native_id, digest)
        }
        for key, (source, _, _) in staged.items():
            counts[source]["written" if key in persisted else "unverified"] += 1
        return {key: values[0] for key, values in staged.items() if key in persisted}
    except Exception:
        for source, _, _ in staged.values():
            counts[source]["unverified" if committed else "rollback"] += 1
        db.rollback()
        raise
    finally:
        if outcomes is not None:
            for source, tally in counts.items():
                outcomes.setdefault(source, {}).update(tally)
