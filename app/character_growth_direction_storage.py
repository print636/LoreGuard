"""Expose only per-behavior directions whose three frozen sources can be verified."""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from .character_explanation_assertion_storage import _source_span
from .character_explanation_assertions import (
    ExplanationAssertionBinding, payload_sha256, valid_assertion_binding,
)
from .character_explanation_review import ExplanationBaselineSummary
from .db import AnalysisDiagnosticRow, AnalysisRunInputNarrativeContextRow, AnalysisRunInputRow
from .domain import EvidenceSpan
from .narrative_context import classify_character_source_kind, scope_relation

GROWTH_DIRECTION_REFS_KEY = "growth_direction_refs_v1"
_MAX_RECEIPTS = 24
_MAX_DISPLAY_PER_MATCH = 4


class _Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    case_id: str = Field(pattern=r"^cdc_[A-Za-z0-9_-]{1,80}$")
    confirmed_candidate_id: str = Field(min_length=1, max_length=200)
    baseline_payload_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    direction: Literal["supports", "opposes", "unclear"]
    binding: ExplanationAssertionBinding


class _Sidecar(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["growth-direction-refs-v1"]
    receipts: list[_Receipt] = Field(max_length=_MAX_RECEIPTS)
    omitted_count: int = Field(ge=0, le=100_000)
    payload_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def _history_matches_current(history, current):
    if history is None or current is None:
        return False
    left = history.payload
    right = current.payload
    if (not isinstance(left, dict) or not isinstance(right, dict)
            or payload_sha256(left) != history.payload_sha256
            or payload_sha256(right) != current.payload_sha256):
        return False
    if classify_character_source_kind(left.get("legacy_document_role"), left.get("resolution_state"),
                                       left.get("publication_status")) != "published_history":
        return False
    if classify_character_source_kind(right.get("legacy_document_role"), right.get("resolution_state"),
                                       right.get("publication_status")) != "draft":
        return False
    return scope_relation(left.get("scope"), right.get("scope"), first_resolution="confirmed",
                          second_resolution="confirmed") == "compatible"


def project_growth_directions(db, run, rows, baselines) -> dict:
    """Return optional context for existing observations, never a finding."""
    if not rows or run.status != "completed" or not isinstance(run.batch_coverage, dict):
        return {}
    if (run.batch_coverage.get("growth_direction_policy") != "growth-direction-v1"
            or run.batch_coverage.get("explanation_assertions_policy") != "explanation-assertions-v1"):
        return {}
    diagnostic = db.get(AnalysisDiagnosticRow, run.id)
    if diagnostic is None or not isinstance(diagnostic.payload, dict):
        return {}
    stage = diagnostic.payload.get("character_consistency")
    raw = stage.get(GROWTH_DIRECTION_REFS_KEY) if isinstance(stage, dict) else None
    if not isinstance(raw, dict):
        return {}
    try:
        parsed = _Sidecar.model_validate_json(json.dumps(raw), strict=True)
        if payload_sha256({k: v for k, v in raw.items() if k != "payload_sha256"}) != parsed.payload_sha256:
            return {}
    except (ValidationError, TypeError, ValueError):
        return {}

    by_id = {row.observation_id: row for row in rows}
    relevant = [item for item in parsed.receipts if len(item.binding.links) == 1
                and item.binding.links[0].observation_id in by_id]
    if not relevant:
        return {}
    doc_ids = {ref.document_id for item in relevant for link in item.binding.links
               for ref in (link.explanation, link.observation)}
    sources = {row.document_id: row for row in db.scalars(select(AnalysisRunInputRow).where(
        AnalysisRunInputRow.run_id == run.id, AnalysisRunInputRow.document_id.in_(doc_ids),
    ))}
    contexts = {row.input_id: row for row in db.scalars(select(AnalysisRunInputNarrativeContextRow).where(
        AnalysisRunInputNarrativeContextRow.input_id.in_([row.id for row in sources.values()]),
    ))}
    grouped: dict = {}
    for item in relevant:
        try:
            link = item.binding.links[0]
            observed = by_id[link.observation_id]
            if observed.source_run_input_id != sources[link.observation.document_id].id:
                continue
            if payload_sha256(observed.payload) != observed.payload_sha256:
                continue
            match_ids = {m["baseline"]["input_id"] for m in observed.payload["matches"]
                         if m.get("status") == "matched" and m.get("identity_match") is True
                         and isinstance(m.get("baseline"), dict)
                         and m["baseline"].get("candidate_id") == item.confirmed_candidate_id
                         and m["baseline"].get("payload_sha256") == item.baseline_payload_sha256}
            if len(match_ids) != 1:
                continue
            baseline_id, = match_ids
            baseline = baselines.get(baseline_id)
            if (baseline is None or baseline.run_id != run.id or baseline.project_id != run.project_id
                    or baseline.candidate_id != item.confirmed_candidate_id
                    or payload_sha256(baseline.payload) != item.baseline_payload_sha256
                    or baseline.payload_sha256 != item.baseline_payload_sha256):
                continue
            b = baseline.payload
            summary = ExplanationBaselineSummary(
                character=b.get("character_display_name"), dimension=b.get("trait_type"),
                trait_key=b.get("trait_key"), key_object=b.get("key_object", ""),
                statement=b.get("value"), approved_axis_definition=b.get("approved_axis_definition"),
                axis_positive_proposition=b.get("axis_positive_proposition"),
            )
            if payload_sha256(summary.model_dump(mode="json")) != item.binding.baseline_sha256:
                continue
            growth_source, behavior_source = sources[link.explanation.document_id], sources[link.observation.document_id]
            if growth_source.id == behavior_source.id or not _history_matches_current(
                    contexts.get(growth_source.id), contexts.get(behavior_source.id)):
                continue
            current = _source_span(link.observation, sources)
            growth = _source_span(link.explanation, sources)
            if (observed.payload.get("source", {}).get("run_input_id") != behavior_source.id
                    or observed.payload.get("observation_id") != link.observation_id
                    or observed.payload.get("source", {}).get("content_sha256") != behavior_source.content_sha256
                    or EvidenceSpan.model_validate(observed.payload.get("evidence")) != current
                    or not valid_assertion_binding(item.binding.model_dump(mode="json"), growth,
                                                    {link.observation_id: current})):
                continue
            source = {"document_name": growth_source.document_name,
                      "document_version": growth_source.document_version,
                      "line_start": growth.line_start,
                      "line_end": growth.line_end, "text": growth.text}
            key = (link.observation_id, baseline_id)
            origin = (growth_source.id, growth.line_start, growth.line_end)
            entry = grouped.setdefault(key, {}).setdefault(origin, (source, set()))
            entry[1].add(item.direction)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            # An old or inconsistent receipt cannot override even one source;
            # the already verified ordinary observation remains readable.
            continue
    return {key: [{"source": source, "direction": next(iter(directions))}
                  for source, directions in origins.values() if len(directions) == 1][:_MAX_DISPLAY_PER_MATCH]
            for key, origins in grouped.items()}
