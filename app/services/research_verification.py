"""Offline checks against analyst-supplied facts. No model or network access."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True)
class Source:
    published: date
    url: str
    locator: str


@dataclass(frozen=True)
class Fact:
    expected: Decimal | str | bool | None
    refs: tuple[str, ...]
    as_of: date


def yoy(current: Decimal, previous: Decimal) -> Decimal:
    if previous <= 0:
        raise ValueError("Use directional comparisons for nonpositive bases")
    return (current - previous) * 100 / previous


def two_places(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def matches(expected, value):
    if isinstance(expected, Decimal):
        if type(value) not in (Decimal, int, float):
            return False
        actual = Decimal(str(value))
        return actual.is_finite() and actual == expected
    return type(expected) is type(value) and expected == value


def verify(
    facts: dict[str, Fact], sources: dict[str, Source], checks: dict
) -> dict[str, list[str]]:
    """Return all failures by claim. Missing values are distinct from explicit nulls."""
    if not facts or not isinstance(checks, dict):
        raise ValueError("A nonempty reference set and response object are required")
    failures = {key: ["unexpected"] for key in checks.keys() - facts.keys()}
    for key, fact in facts.items():
        if (
            not fact.refs
            or len(set(fact.refs)) != len(fact.refs)
            or any(
                ref not in sources
                or sources[ref].published > fact.as_of
                or not sources[ref].url
                or not sources[ref].locator
                for ref in fact.refs
            )
        ):
            raise ValueError(f"Invalid evidence in reference set: {key}")
        item = checks.get(key)
        if not isinstance(item, dict) or set(item) != {"v", "refs"}:
            failures[key] = ["missing_or_malformed"]
            continue
        errors = []
        if not matches(fact.expected, item["v"]):
            errors.append("value")
        refs = item["refs"]
        if refs != list(fact.refs):
            errors.append("refs")
        if isinstance(refs, list) and any(
            isinstance(ref, str) and ref in sources and sources[ref].published > fact.as_of
            for ref in refs
        ):
            errors.append("future_source")
        if errors:
            failures[key] = errors
    return failures
