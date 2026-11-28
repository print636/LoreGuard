from __future__ import annotations

import hashlib
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

from .character_explanation_assertions import payload_sha256
from .config import HABIT_PRIOR_SCENE_POLICY_V1
from .db import AnalysisDiagnosticRow, AnalysisRunInputRow

HABIT_PRIOR_SCENE_REFS_KEY = "habit_prior_scene_refs_v1"
MAX_HABIT_PRIOR_SCENE_REFS = 48
_DIGEST = r"^[a-f0-9]{64}$"


class _SceneReference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    observation_id: str = Field(pattern=r"^cs_[a-f0-9]{32}$")
    baseline_input_id: str = Field(min_length=1, max_length=36)
    baseline_sha256: str = Field(pattern=_DIGEST)
    input_id: str = Field(min_length=1, max_length=36)
    content_sha256: str = Field(pattern=_DIGEST)
    action_sha256: str = Field(pattern=_DIGEST)
    scene_line: int = Field(ge=1, le=100_000_000)
    scene_sha256: str = Field(pattern=_DIGEST)
    relation: Literal["same", "different"]


class _SceneReferences(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["habit-prior-scene-refs-v1"]
    references: list[_SceneReference] = Field(max_length=MAX_HABIT_PRIOR_SCENE_REFS)
    payload_sha256: str = Field(pattern=_DIGEST)


def habit_prior_scene_receipt_payload(references):
    data = {
        "schema_version": "habit-prior-scene-refs-v1",
        "references": [_SceneReference.model_validate(ref).model_dump(mode="json") for ref in references],
    }
    return _SceneReferences.model_validate({**data, "payload_sha256": payload_sha256(data)}).model_dump(mode="json")


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def project_habit_prior_scenes(db, run, rows, baselines):
    """Verify exact action, frozen source, and confirmed-match identity for this page."""
    if (
        not rows or run.status != "completed"
        or not isinstance(run.batch_coverage, dict)
        or run.batch_coverage.get("habit_prior_scene_policy") != HABIT_PRIOR_SCENE_POLICY_V1
    ):
        return {}
    diag = db.get(AnalysisDiagnosticRow, run.id)
    data = diag.payload if diag is not None else None
    stage = data.get("character_consistency") if isinstance(data, dict) else None
    raw = stage.get(HABIT_PRIOR_SCENE_REFS_KEY) if isinstance(stage, dict) else None
    if not isinstance(raw, dict):
        return {}
    try:
        parsed = _SceneReferences.model_validate(raw)
        without_digest = {key: val for key, val in raw.items() if key != "payload_sha256"}
        if payload_sha256(without_digest) != parsed.payload_sha256:
            return {}
    except (ValidationError, ValueError, TypeError):
        return {}

    by_id = {row.observation_id: row for row in rows}
    relevant = [ref for ref in parsed.references if ref.observation_id in by_id]
    if not relevant:
        return {}
    source_ids = {ref.input_id for ref in relevant}
    sources = {source.id: source for source in db.scalars(select(AnalysisRunInputRow).where(
        AnalysisRunInputRow.run_id == run.id, AnalysisRunInputRow.id.in_(source_ids),
    ))}
    source_lines = {
        key: source.content.splitlines() for key, source in sources.items()
        if _digest(source.content) == source.content_sha256
    }
    output, duplicates = {}, set()
    for ref in relevant:
        try:
            key = (ref.observation_id, ref.baseline_input_id)
            observed = by_id[ref.observation_id]
            baseline = baselines.get(ref.baseline_input_id)
            source = sources[ref.input_id]
            lines = source_lines[ref.input_id]
            payload = observed.payload
            action = payload["evidence"]
            if (
                observed.source_run_input_id != ref.input_id
                or observed.run_id != run.id
                or payload_sha256(payload) != observed.payload_sha256
                or payload.get("observation_id") != ref.observation_id
                or payload.get("dimension") != "contextual_behavior"
                or baseline is None or baseline.project_id != run.project_id or baseline.run_id != run.id
                or baseline.payload_sha256 != ref.baseline_sha256
                or payload_sha256(baseline.payload) != ref.baseline_sha256
                or baseline.payload.get("trait_type") != "contextual_behavior"
                or not any(
                    match.get("status") == "matched" and match.get("identity_match") is True
                    and (match.get("baseline") or {}).get("input_id") == ref.baseline_input_id
                    and (match.get("baseline") or {}).get("payload_sha256") == ref.baseline_sha256
                    for match in payload["matches"]
                )
                or source.content_sha256 != ref.content_sha256
                or payload["source"]["content_sha256"] != ref.content_sha256
                or payload["source"]["run_input_id"] != source.id
                or payload["source"]["document_id"] != source.document_id
                or payload["source"]["document_version"] != source.document_version
                or action["document_id"] != source.document_id or action["document_name"] != source.document_name
                or payload_sha256(action) != ref.action_sha256
            ):
                continue

            start, end = action["line_start"], action["line_end"]
            gap = start - ref.scene_line
            if (
                not 1 <= ref.scene_line < start <= end <= len(lines) or gap not in {1, 2}
                or gap == 2 and lines[ref.scene_line].strip()
                or "\n".join(lines[start - 1:end]) != action["text"]
            ):
                continue
            text = lines[ref.scene_line - 1]
            if not text.strip() or _digest(text) != ref.scene_sha256:
                continue
            if key in output or key in duplicates:
                # Duplicates are not proof that either view of the same action is correct.
                duplicates.add(key)
                output.pop(key, None)
                continue
            output[key] = {"relation": ref.relation, "source": {
                "document_name": source.document_name, "document_version": source.document_version,
                "line_start": ref.scene_line, "line_end": ref.scene_line, "text": text,
            }}
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            continue
    return output
