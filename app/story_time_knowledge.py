"""Read-only, direct calendar links for the report's saved knowledge rows."""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import re

from sqlalchemy import func, select

from .config import NARRATIVE_TIME_SCOPE_POLICY_V1
from .db import AnalysisRunInputNarrativeContextRow, AnalysisRunInputRow
from .item_journey import _Snapshot
from .narrative_context import canonical_scope_payload, payload_sha256
from .narrative_relations import _absolute, _clock, compare_time_points
from .narrative_time_scope import member_matches, scope_comparison
from .semantic_quality import (
    _HYPOTHETICAL_MARKERS, _QUESTION_MARKERS, _UNCERTAIN_MARKERS, _source_scope,
)

_KNOWLEDGE = {"knows", "claims_knows", "knowledge_constraint"}
_TEMPORAL = {"narrative_time_scope", "narrative_time_relation"}
_SAME_DAY = {"same_day", "same_day_ordered"}
_MAX_CANDIDATES = 32
_MAX_SCOPES = 24
_MAX_MATCHES_PER_SCOPE = 96
_MAX_DOCUMENTS = 64
_MAX_SOURCE_CHARS = 2_000_000
_DATE = re.compile(r"(?<![0-9])([0-9]{4})[-年]([0-9]{1,2})[-月]([0-9]{1,2})(?![0-9])")
_DIFFERENT_DAY = re.compile(r"(?:不同|并非同一|不是同一|不在同一)(?:个)?(?:天|日|日期)|隔天|隔日|翌日|次日|前一天")


def _clock_point(value):
    if not isinstance(value, str) or value != value.strip():
        return None
    absolute = _absolute(value)
    if absolute is not None:
        return absolute.hour * 3600 + absolute.minute * 60 + absolute.second, absolute.date()
    clock = _clock(value)
    return None if clock is None else (clock, None)


def _dates(text):
    return {tuple(int(part) for part in match.groups()) for match in _DATE.finditer(text)}


def _frozen_scope(snapshot, narrative, doc_id):
    source = snapshot.sources.get(doc_id)
    if source is None or source.document_version < 1:
        return None
    context, pinned = snapshot.contexts.get(source.id), narrative.get(source.id)
    if context is None or pinned is None or not isinstance(pinned.payload, dict):
        return None
    p = pinned.payload
    if (pinned.schema_version != 1 or p.get("schema_version") != 1
            or type(p.get("context_revision")) is not int or p["context_revision"] < 1
            or not p.get("context_revision_id") or p["context_revision_id"] != pinned.context_revision_id
            or p.get("resolution_state") != "confirmed" or payload_sha256(p) != pinned.payload_sha256
            or not context.story_scope or context.story_scope != p.get("legacy_story_scope")
            or context.document_role != p.get("legacy_document_role")):
        return None
    role, status, authority = context.document_role, p.get("publication_status"), p.get("authority_tier")
    if not ((context.batch_role == "target" and role == "chapter" and authority == "draft"
             and status in ("draft", "in_review"))
            or (context.batch_role == "background" and role == "chapter" and authority == "formal_record"
                and status == "published")
            or (context.batch_role == "background" and status in ("published", "unknown")
                and (role, authority) in (("canon", "core_canon"), ("character_profile", "formal_record")))):
        return None
    scope = canonical_scope_payload(p.get("scope"))
    if scope != p.get("scope") or p.get("scope_sha256") != payload_sha256(scope):
        return None
    branch = scope.get("branch", {})
    return (context.story_scope, scope["timeline_key"], scope.get("activity_key"),
            tuple(branch.get("path", ())), branch.get("exclusive_group"))


def _admitted_endpoint(row, point):
    a, text = row.attrs, row.evidence.text
    if (row.noncanonical_frame or a.get("repair_status") == "failed" or a.get("certainty") != "certain"
            or any(pattern.search(text) for pattern in (_HYPOTHETICAL_MARKERS, _QUESTION_MARKERS, _UNCERTAIN_MARKERS))
            or _DIFFERENT_DAY.search(text)):
        return False
    dates = _dates(text)
    if dates and (point[1] is None or dates != {(point[1].year, point[1].month, point[1].day)}):
        # Do not salvage a calendar timestamp cropped down to an apparently
        # bare clock, or ignore competing dates in the cited evidence.
        return False
    attributed = _source_scope(text, row).value
    if row.kind == "claims_knows":
        return (a.get("modality"), a.get("source_scope"), attributed) == (
            "reported", "character_dialogue", "character_dialogue",
        )
    if (a.get("modality") != "asserted" or a.get("source_scope") not in ("narrator", "world_rule")
            or attributed not in ("narrator", "world_rule")):
        return False
    # This qualifies a stored constraint's time anchor only. It does not
    # recertify absent narrative-relation sidecars or change its label/meaning.
    return row.kind == "knows" or (
        a.get("relation") in ("known_by", "unknown_before", "unknown_through")
        and a.get("knowledge_scope") in ("whole_content", "channel_only")
        and a.get("basis") in ("explicit", "supported_inference")
    )


def _unique_clock_member(members, row, point):
    matches = [(index, member) for index, member in enumerate(members) if member_matches(member, row)]
    if len(matches) != 1:
        return None
    index, member = matches[0]
    if (member["clock_relation"] not in ("same", "equivalent") or member["clock"] is None
            or _clock(member["clock"]) != point[0]):
        return None
    occurrences = list(re.finditer(r"(?<![0-9:])" + re.escape(row.attrs["time"]) + r"(?![0-9:])", row.evidence.text))
    ref = member["time_ref"]
    if (len(occurrences) == 1
            and ref["start"] <= occurrences[0].start() < occurrences[0].end() <= ref["end"]):
        return index
    return None


def _links(db, run, records):
    if (run.status != "completed" or not isinstance(run.batch_coverage, dict)
            or run.batch_coverage.get("narrative_time_scope_policy") != NARRATIVE_TIME_SCOPE_POLICY_V1):
        return []
    raw_groups = defaultdict(list)
    for record in records:
        if record.kind not in _KNOWLEDGE or not isinstance(record.attrs, dict):
            continue
        character, fact = (record.attrs.get(key) for key in ("character", "fact"))
        point = _clock_point(record.attrs.get("time"))
        if point is not None and all(isinstance(v, str) and v and v == v.strip() for v in (character, fact)):
            raw_groups[character, fact].append((record, point))
    groups = [group for group in raw_groups.values() if len(group) >= 2 and any(p[1] is None for _, p in group)]
    candidates = [r for group in groups for r, _ in group]
    if not 2 <= len(candidates) <= _MAX_CANDIDATES:
        return []
    temporal = [r for r in records if r.kind in _TEMPORAL]
    if not 1 <= len(temporal) <= _MAX_SCOPES or not any(r.kind == "narrative_time_scope" for r in temporal):
        return []
    size, chars = db.execute(select(func.count(), func.sum(func.length(AnalysisRunInputRow.content))).where(
        AnalysisRunInputRow.run_id == run.id)).one()
    if not size or size > _MAX_DOCUMENTS or chars is None or chars > _MAX_SOURCE_CHARS:
        return []
    snapshot = _Snapshot(db, run)
    if not snapshot.scope_refs or len(snapshot.scope_refs) > _MAX_SCOPES:
        return []
    # The item's validator already checks record membership, but has a higher
    # catalog bound. Stay small before rebuilding any of this optional index.
    for receipt in snapshot.scope_refs.values():
        members = receipt["members"]
        if not 2 <= len(members) <= 16 or sum(len(member["matched_record_ids"]) for member in members) > _MAX_MATCHES_PER_SCOPE:
            return []
    source_ids = [source.id for source in snapshot.sources.values()]
    narrative = {p.input_id:p for p in db.scalars(select(AnalysisRunInputNarrativeContextRow).where(
        AnalysisRunInputNarrativeContextRow.input_id.in_(source_ids))).all()}
    known = {o:_frozen_scope(snapshot, narrative, o) for o in snapshot.sources}
    endpoints = {}
    for group in groups:
        for record, point in group:
            row, source, _ = snapshot.load(record)
            ctx = known.get(source.document_id) if source is not None else None
            if row is not None and ctx is not None and _admitted_endpoint(row, point):
                endpoints[record.id] = (row, ctx, point)
    pairs = [(left, right) for group in groups for (left, _), (right, _) in combinations(group, 2)
             if left.id in endpoints and right.id in endpoints and endpoints[left.id][1] == endpoints[right.id][1]
             and (endpoints[left.id][2][1] is None or endpoints[right.id][2][1] is None)]
    if not pairs:
        return []
    scoped, _ = snapshot.scopes(candidates)
    results = []
    for left, right in pairs:
        if frozenset((left.id, right.id)) in snapshot.blocked_pairs:
            continue
        a, ctx, pa = endpoints[left.id]
        b, _, pb = endpoints[right.id]
        applicable = [(record, scope) for record, scope, _ in scoped if scope_comparison(scope, a, b)[0]]
        if not applicable:
            continue
        admitted = []
        known_date = pa[1] or pb[1]
        valid_dates = {(known_date.year, known_date.month, known_date.day)} if known_date else set()
        for record, scope in applicable:
            binding = scope.narrative_time_scope
            members = binding["members"]
            dates = _dates(scope.evidence.text)
            i, j = _unique_clock_member(members, a, pa), _unique_clock_member(members, b, pb)
            if (scope.attrs.get("relation") not in _SAME_DAY or known.get(scope.evidence.document_id) != ctx
                    or any(known.get(member["document_id"]) != ctx for member in members)
                    or _DIFFERENT_DAY.search(scope.evidence.text) or len(dates) > 1
                    or (known_date is not None and dates and dates != valid_dates)
                    or i is None or j is None or i == j):
                break
            admitted.append((record, scope))
        if len(admitted) != len(applicable):
            continue
        order, evidence = compare_time_points(a, b, [scope for _, scope in admitted])
        relation_ids = sorted({record.id for record, scope in admitted if scope.evidence in evidence})
        if order is not None and relation_ids:
            results.append({"left_id":left.id, "right_id":right.id, "order":order, "relation_ids":relation_ids})
    return results


def story_time_links(db, run, records):
    """An optional view may fail closed without changing the legacy records read."""
    try:
        return _links(db, run, records)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return []  # Bad or older frozen sidecars cannot provide a time assertion.
