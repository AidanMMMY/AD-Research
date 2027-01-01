"""Change the shape of an eligible retry without adding a call or storing the text."""

import hashlib
import json
import re

from app.services.news.translation_calendar import calendar_conflict

PREFIX = "news:zh:split:"
MAX_LINES = 5


def fingerprint(key, raw):
    return PREFIX + key + ":" + hashlib.sha256(raw.encode()).hexdigest()


def prepare(material, protected, state, stats):
    """Preserve single-body budgets and whole-field identity. Only split on actual line breaks."""
    wire = {**material, **protected}
    bodies = [k for k, v in material.items() if k.startswith("b") and "\n" in v]
    plans = {}
    if not bodies:
        return wire, plans
    prior = state.mget([fingerprint(k, material[k]) for k in bodies])
    headroom = max(5800, max(map(len, wire.values()))) - sum(map(len, wire.values()))
    for key, flag in zip(bodies, prior, strict=True):
        if not flag:
            continue
        parts = [s for s in wire[key].splitlines() if s.strip()]
        # Do not separate numeric tables, untranslatable lines, or missing wrappers.
        if not 2 <= len(parts) <= min(MAX_LINES, 25 - len(wire)):
            stats["split_overflow"] += 1
            continue
        if any(not re.search(r"[^\W\d_]", part) for part in parts):
            continue
        fields = {f"{key}p{i}": s for i, s in enumerate(parts)}
        delta = len(json.dumps(fields, ensure_ascii=False)) - len(
            json.dumps({key: wire[key]}, ensure_ascii=False)
        )
        if delta > headroom:
            stats["split_overflow"] += 1
            continue
        headroom -= delta
        plans[key] = tuple(fields)
        del wire[key]
        wire.update(fields)
    stats["split_requested"] = len(plans)
    return wire, plans


def assemble(decoded, plans, material, metadata, protected, unprotect, reject, stats):
    """Unsplit complete fields only. Flag cross-line swaps even when digit bags match."""
    bad = set()
    for key, names in plans.items():
        values = [decoded.pop(k, None) for k in names]
        if any(not isinstance(v, str) or not v.strip() or len(v.splitlines()) != 1 for v in values):
            stats["split_incomplete"] += 1
            continue
        src = material[key]
        lines = src.splitlines()
        marked = protected[key].splitlines() if key in protected else [None] * len(lines)
        parts = iter(values)
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            value = next(parts).strip()
            lines[index] = value
            clean = unprotect(marked[index], value)
            # A failed per-line guard goes through the same full strict recovery as a first rejection.
            if (
                clean is None
                or reject(line, clean)
                or calendar_conflict(line, clean, metadata[key][0])
            ):
                bad.add(key)
        decoded[key] = "\n".join(lines)
    return bad
