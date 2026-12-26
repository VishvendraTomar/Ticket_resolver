"""Requester context (SPEC §8). docs/failure-modes/context.md."""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.context.schemas import ContextSource, RequesterContext, RequesterIn
from app.core.errors import Unprocessable
from app.knowledge.jurisdictions import JurisdictionTree
from app.knowledge.models import JurisdictionLevel


def build_context(
    requester: RequesterIn,
    tree: JurisdictionTree,
    scope_fields: dict[str, list[str]],
    *,
    today: date | None = None,
) -> RequesterContext:
    country, state = requester.country, requester.state
    if country is not None and tree.levels.get(country) is not JurisdictionLevel.COUNTRY:
        raise Unprocessable(f"{country!r} is not a country code")
    if state is not None:
        if tree.levels.get(state) is not JurisdictionLevel.STATE:
            raise Unprocessable(f"{state!r} is not a state code")
        parent = tree.parents[state]
        if country is not None and parent != country:
            raise Unprocessable(f"{state} is not in {country}")
        country = parent
    for key, value in requester.scope.items():
        if key not in scope_fields:
            raise Unprocessable(f"Unknown scope field {key!r}")
        if value not in scope_fields[key]:
            raise Unprocessable(
                f"{key}={value!r} is not allowed (allowed: {', '.join(scope_fields[key])})"
            )
    narrowest = state or country
    return RequesterContext(
        country=country,
        state=state,
        chain=tree.chain(narrowest) if narrowest else [],
        scope=requester.scope,
        event_date=requester.event_date or today or datetime.now(UTC).date(),
        event_date_source=(
            ContextSource.REQUEST if requester.event_date else ContextSource.DEFAULT
        ),
    )
