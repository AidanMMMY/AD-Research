"""Extractive candidate only after confirmed truncation. No model text is inserted."""

import re
from collections import defaultdict

# References in the objections must identify an unambiguous original sentence.
# The first two types refer to the same clock/date literal in the *draft*;
# reviewer-provided corrections are never copied into the candidate.
_LITERAL = re.compile(r"(?<!\d)(?:\d{1,2}:\d{2}|\d{1,2}月\d{1,2}日|\d+\.\d+)(?!\d)")
_METRIC = re.compile(r"(?<![A-Za-z])(?:CPI|PPI|GDP|PMI|PCE|EPS|EBITDA)(?![A-Za-z])")
_RANK = re.compile(r"(?:排名|名次)\s*第?\s*(\d+(?:[、,，和及]\d+)*)")
_UNIT = re.compile(r"[^。！？\n]+[。！？]")
_UNSAFE = re.compile(
    r"[*#<>\[\]`|“”‘’]|https?:|(?:^|[。！？])\s*[-+]|"
    r"^\s*(?:但|然而|仅|不|除非|若|如果|假如|否则|缺少|尚无|未能|无法|相反|并非|风险)"
)
_CONTINUATION = re.compile(r"\s*(?:因此|由此|上述|这[一意味着表说]|其[中余]|从而|所以|也就是|故而)")


def _targets(reason, spans):
    """Every anchor that appears must resolve uniquely. Single metric names are weak."""
    found = set()
    terms = set(_LITERAL.findall(reason))
    ranks = {n for group in _RANK.findall(reason) for n in re.findall(r"\d+", group)}
    for term in terms:
        hits = [k for k, line in spans.items() if term in _LITERAL.findall(line)]
        if len(hits) > 1:
            return None
        found.update(hits)
    for rank in ranks:
        hits = [k for k, line in spans.items() if rank in _RANK.findall(line)]
        if len(hits) != 1:
            return None
        found.update(hits)
    if not found:
        metrics = set(_METRIC.findall(reason))
        if len(metrics) < 2:
            return None
        hits = [k for k, line in spans.items() if metrics <= set(_METRIC.findall(line))]
        if len(hits) != 1:
            return None
        found.update(hits)
    return found


def omit(tasks):
    """Return a deletion-only patch and offsets or decline the whole candidate."""
    patches = {}
    offsets = {}
    removed = 0
    for key, task in tasks.items():
        pieces = task["原段落"]
        spans = {
            (n, m.start(), m.end()): m.group()
            for n, line in pieces.items()
            for m in _UNIT.finditer(line)
        }
        chosen = set()
        for objection in task["异议"]:
            matches = _targets(objection["reason"], spans)
            if not matches:
                return None
            chosen.update(matches)
        removed += len(chosen)
        if not chosen or removed > 8:
            return None
        changes = {}
        coords = defaultdict(list)
        for n, start, end in sorted(chosen, reverse=True):
            line = changes.get(n, pieces[n])
            if (
                _UNSAFE.search(line[start:end])
                or _CONTINUATION.match(line[end:])
                or (start and line[start - 1] not in "。！？\n")
            ):
                return None
            # Keep list indentation and the exact whitespace of the surviving text.
            start += len(line[start:end]) - len(line[start:end].lstrip(" \t"))
            changes[n] = line[:start] + line[end:]
            coords[n].append([start, end])
        for n, after in changes.items():
            before = pieces[n]
            if (
                len(after.strip()) < max(30, len(before) * 0.55)
                or len(after) >= len(before)
                or len(after.splitlines()) != len(before.splitlines())
                or any(not line.strip() for line in after.splitlines())
                or after.count("**") % 2
            ):
                return None
        patches[key] = changes
        offsets[key] = dict(coords)
    return patches, offsets
