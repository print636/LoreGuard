from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier
from copy import deepcopy
from unittest.mock import patch
from urllib.parse import quote
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import (
    CheckConstraint, Column, JSON, MetaData, String, Table, create_engine,
    event, select, text, update,
)
from sqlalchemy.exc import IntegrityError

from app.character_traits import (
    candidate_snapshot_payload,
    upsert_character_trait_candidate,
    verified_character_trait_review_chain,
)
from app.character_support_bindings import support_bindings_sha256
from app.character_consistency_stage import CHARACTER_CONSISTENCY_CHECKER_VERSION
from app.character_trait_extraction import stable_trait_identity
from app.auth import AuthContext, get_auth_context
from app.db import (
    AnalysisDiagnosticRow,
    AnalysisRunCharacterTraitInputRow,
    AnalysisRunInputRow,
    AnalysisRunInputNarrativeContextRow,
    AnalysisRunRow,
    CharacterTraitAxisRow,
    CharacterTraitCandidateRow,
    CharacterTraitReviewRow,
    LOCAL_USER_ID,
    ProjectRow,
    WorkspaceRow,
    Base,
    SessionLocal,
    engine,
)
from app.main import app, settings, write_limiter
from app.narrative_context import payload_sha256


@pytest.fixture(autouse=True)
def _clear_write_limiter():
    write_limiter.events.clear()
    yield
    write_limiter.events.clear()


def _project_and_document(
    client: TestClient, *, headers: dict[str, str] | None = None,
    content: str = "林澈一直喜欢蜜瓜。",
) -> tuple[dict, dict]:
    project_response = client.post(
        "/api/v1/projects",
        json={"name": f"角色接口-{uuid4().hex}"},
        headers=headers,
    )
    assert project_response.status_code == 201, project_response.text
    project = project_response.json()
    document_response = client.post(
        f"/api/v1/projects/{project['id']}/documents/text",
        json={
            "name": "character.md",
            "content": content,
            "document_role": "character_profile",
            "narrative_context": {
                "resolution_state": "confirmed",
                "publication_status": "published",
            },
        },
        headers=headers,
    )
    assert document_response.status_code == 201, document_response.text
    return project, document_response.json()


def _completed_run(
    client: TestClient,
    project_id: str,
    *,
    batch_mode: str = "baseline_build",
    headers: dict[str, str] | None = None,
) -> dict:
    with patch("app.main.dispatch_analysis"):
        response = client.post(
            f"/api/v1/projects/{project_id}/analysis-runs", headers=headers
        )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        run = db.get(AnalysisRunRow, response.json()["id"])
        assert run is not None
        run.status = "completed"
        run.batch_mode = batch_mode
        db.commit()
    return response.json()


def _candidate(
    project_id: str,
    run_id: str,
    *,
    trait_key: str = "食物偏好:蜜瓜",
    trait_type: str = "preference",
    comparison_key: str | None = None,
    key_object: str = "",
    value: str = "喜欢蜜瓜",
    polarity: str = "positive",
    authority_tier: str = "formal_record",
    valid_from_release_ordinal: int | None = None,
    valid_until_release_ordinal: int | None = None,
    supersedes_candidate_id: str | None = None,
    character_key: str = "林澈",
    line_start: int = 1,
    line_end: int = 1,
    document_id: str | None = None,
    support_id: str | None = None,
    actor_anchor_id: str | None = None,
    label_anchor_id: str | None = None,
    scope_relation: str = "local",
    model_candidate: bool = False,
) -> str:
    with SessionLocal() as db:
        snapshot = db.scalar(
            select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == run_id,
                *(
                    (AnalysisRunInputRow.document_id == document_id,)
                    if document_id is not None
                    else ()
                ),
            )
        )
        assert snapshot is not None
        evidence_text = "\n".join(
            snapshot.content.splitlines()[line_start - 1 : line_end]
        ).strip()
        assert evidence_text
        row, created = upsert_character_trait_candidate(
            db,
            project_id=project_id,
            source_run_id=run_id,
            candidate={
                "character_key": character_key,
                "character_display_name": character_key,
                "trait_type": trait_type,
                "trait_key": trait_key,
                "comparison_key": comparison_key,
                "key_object": key_object,
                "value": value,
                "polarity": polarity,
                "stability": "stable",
                "contexts": ["日常饮食"],
                "origin": "explicit_setting",
                "authority_tier": authority_tier,
                "confidence": 0.95,
                "scope": {
                    "schema_version": 1,
                    "timeline_key": "main",
                    "release": {"key": "v1", "ordinal": 1},
                    "branch": {"path": ["main"]},
                },
                "valid_from_release_ordinal": valid_from_release_ordinal,
                "valid_until_release_ordinal": valid_until_release_ordinal,
                "evidence": [
                    {
                        "input_id": snapshot.id,
                        "document_id": snapshot.document_id,
                        "document_name": snapshot.document_name,
                        "document_version": snapshot.document_version,
                        "content_sha256": snapshot.content_sha256,
                        "line_start": line_start,
                        "line_end": line_end,
                        "text": evidence_text,
                    }
                ],
                **({"support_refs": [{
                    "evidence_index": 0,
                    "support_id": support_id,
                    "actor_anchor_id": actor_anchor_id,
                    "label_anchor_id": label_anchor_id,
                    "scope_relation": scope_relation,
                }]} if support_id is not None else {}),
                "generator_version": (
                    CHARACTER_CONSISTENCY_CHECKER_VERSION
                    if model_candidate else "api-contract-test-v1"
                ),
                "provenance": (
                    {
                        "schema_version": 1,
                        "stage": "character_signal_extraction",
                        "evidence_count": 1,
                        "source_kind": "formal_character_profile",
                    }
                    if model_candidate else {"extractor": "test", "record_index": 0}
                ),
                "supersedes_candidate_id": supersedes_candidate_id,
            },
        )
        assert created
        db.commit()
        return row.id


def _decision_path(project_id: str, candidate_id: str) -> str:
    return (
        f"/api/v1/projects/{project_id}/characters/{quote('林澈', safe='')}"
        f"/profile-candidates/{candidate_id}/decisions"
    )


def _candidate_path(project_id: str, candidate_id: str) -> str:
    return (
        f"/api/v1/projects/{project_id}/characters/{quote('林澈', safe='')}"
        f"/profile-candidates/{candidate_id}"
    )


def _neighbor_path(project_id: str, candidate_id: str) -> str:
    return f"{_candidate_path(project_id, candidate_id)}/source-neighbors"


def _create_axis(
    client: TestClient,
    project_id: str,
    *,
    definition: str = "面对陌生人时，是否主动开启交谈",
    headers: dict[str, str] | None = None,
) -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/character-trait-axes",
        json={
            "trait_type": "core_personality",
            "display_name": "社交主动性",
            "definition": definition,
            "positive_proposition": "角色主动开启交谈",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _confirm(
    client: TestClient,
    project_id: str,
    candidate_id: str,
    *,
    headers: dict[str, str] | None = None,
):
    return client.post(
        _decision_path(project_id, candidate_id),
        json={"decision": "confirm", "expected_revision": 0},
        headers=headers,
    )


def _withdraw(
    client: TestClient,
    project_id: str,
    candidate_id: str,
    *,
    expected_revision: int = 1,
    comment: str = "撤销过时设定",
    headers: dict[str, str] | None = None,
):
    return client.post(
        _decision_path(project_id, candidate_id),
        json={
            "decision": "withdraw",
            "expected_revision": expected_revision,
            "comment": comment,
        },
        headers=headers,
    )


def _candidate_input_from_row(
    row: CharacterTraitCandidateRow,
    *,
    comparison_key: str | None,
    supersedes_candidate_id: str | None = None,
) -> dict:
    return {
        "character_key": row.character_key,
        "character_display_name": row.character_display_name,
        "trait_type": row.trait_type,
        "trait_key": row.trait_key,
        "comparison_key": comparison_key,
        "value": row.value,
        "polarity": row.polarity,
        "stability": row.stability,
        "contexts": row.contexts,
        "origin": row.origin,
        "authority_tier": row.authority_tier,
        "confidence": row.confidence,
        "scope": row.scope_payload,
        "valid_from_release_ordinal": row.valid_from_release_ordinal,
        "valid_until_release_ordinal": row.valid_until_release_ordinal,
        "evidence": row.evidence,
        "generator_version": row.generator_version,
        "provenance": row.provenance,
        "supersedes_candidate_id": supersedes_candidate_id,
    }


def _pre0014_fingerprint(row: CharacterTraitCandidateRow, comparison_key: str) -> str:
    semantic_evidence = [
        {
            key: item[key]
            for key in (
                "document_id", "document_version", "content_sha256",
                "line_start", "line_end", "text",
            )
        }
        for item in row.evidence
    ]
    return payload_sha256({
        "character_key": row.character_key,
        "trait_type": row.trait_type,
        "comparison_key": comparison_key,
        "polarity": row.polarity,
        "stability": row.stability,
        "contexts": row.contexts,
        "origin": row.origin,
        "authority_tier": row.authority_tier,
        "scope_sha256": row.scope_sha256,
        "valid_from_release_ordinal": row.valid_from_release_ordinal,
        "valid_until_release_ordinal": row.valid_until_release_ordinal,
        "semantic_evidence_sha256": payload_sha256(semantic_evidence),
        "supersedes_candidate_id": row.supersedes_candidate_id,
        "generator_version": row.generator_version,
    })


def test_character_roster_envelope_distinguishes_readiness_states():
    with TestClient(app) as client:
        project_response = client.post(
            "/api/v1/projects", json={"name": f"角色空态-{uuid4().hex}"}
        )
        project = project_response.json()
        empty = client.get(f"/api/v1/projects/{project['id']}/characters")
        assert empty.status_code == 200, empty.text
        assert empty.json()["readiness"] == "no_documents"
        assert empty.json()["items"] == []

        document_response = client.post(
            f"/api/v1/projects/{project['id']}/documents/text",
            json={"name": "character.md", "content": "林澈喜欢蜜瓜。"},
        )
        assert document_response.status_code == 201, document_response.text
        waiting = client.get(f"/api/v1/projects/{project['id']}/characters")
        assert waiting.json()["readiness"] == "no_completed_run"

        run = _completed_run(client, project["id"])
        not_generated = client.get(
            f"/api/v1/projects/{project['id']}/characters"
        )
        assert not_generated.json()["readiness"] == "not_generated"
        assert not_generated.json()["source_run_id"] == run["id"]
        assert not_generated.json()["model_coverage"] == "unknown"


def test_character_roster_baseline_cutover_keeps_historical_confirmed_trait():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        legacy = _completed_run(
            client, project["id"], batch_mode="full_review"
        )
        with SessionLocal() as db:
            db.add(
                AnalysisDiagnosticRow(
                    run_id=legacy["id"],
                    payload={
                        "character_consistency": {
                            "outcome": "completed",
                            "reason_code": "completed",
                        }
                    },
                )
            )
            db.commit()
        candidate_id = _candidate(project["id"], legacy["id"])
        confirmed = client.post(
            _decision_path(project["id"], candidate_id),
            json={"decision": "confirm", "expected_revision": 0},
        )
        assert confirmed.status_code == 201, confirmed.text

        legacy_roster = client.get(
            f"/api/v1/projects/{project['id']}/characters"
        )
        assert legacy_roster.status_code == 200, legacy_roster.text
        assert legacy_roster.json()["source_run_id"] == legacy["id"]
        assert legacy_roster.json()["readiness"] == "ready"
        assert legacy_roster.json()["items"][0]["confirmed_trait_count"] == 1

        first_draft = _completed_run(
            client, project["id"], batch_mode="draft_review"
        )
        with SessionLocal() as db:
            db.add(
                AnalysisDiagnosticRow(
                    run_id=first_draft["id"],
                    payload={
                        "character_consistency": {
                            "outcome": "skipped",
                            "reason_code": "no_eligible_frozen_documents",
                        }
                    },
                )
            )
            db.commit()

        after_first_draft = client.get(
            f"/api/v1/projects/{project['id']}/characters"
        )
        assert after_first_draft.json()["source_run_id"] == legacy["id"]
        assert after_first_draft.json()["readiness"] == "ready"

        baseline = _completed_run(client, project["id"])
        with SessionLocal() as db:
            db.add(
                AnalysisDiagnosticRow(
                    run_id=baseline["id"],
                    payload={
                        "character_consistency": {
                            "outcome": "partial",
                            "reason_code": "chunk_limit",
                        }
                    },
                )
            )
            db.commit()

        later_draft = _completed_run(
            client, project["id"], batch_mode="draft_review"
        )
        roster = client.get(f"/api/v1/projects/{project['id']}/characters")
        withdrawn = _withdraw(client, project["id"], candidate_id)
        assert withdrawn.status_code == 201, withdrawn.text
        withdrawn_roster = client.get(
            f"/api/v1/projects/{project['id']}/characters"
        )
        withdrawn_profile = client.get(
            f"/api/v1/projects/{project['id']}/characters/{quote('林澈', safe='')}"
        )

    assert roster.status_code == 200, roster.text
    body = roster.json()
    assert body["source_run_id"] == baseline["id"]
    assert body["source_run_id"] != legacy["id"]
    assert body["source_run_id"] != later_draft["id"]
    assert body["model_coverage"] == "partial"
    assert body["readiness"] == "ready"
    assert body["items"][0]["confirmed_trait_count"] == 1
    assert body["total"] == 1
    assert withdrawn_roster.status_code == 200
    assert withdrawn_roster.json()["total"] == 1
    assert withdrawn_roster.json()["items"][0]["confirmed_trait_count"] == 0
    assert withdrawn_roster.json()["items"][0]["withdrawn_trait_count"] == 1
    assert withdrawn_profile.status_code == 200
    assert withdrawn_profile.json()["confirmed_traits"] == []
    assert [item["id"] for item in withdrawn_profile.json()["withdrawn_traits"]] == [
        candidate_id
    ]


def test_character_baseline_status_counts_only_authorized_traits_and_current_pending():
    with TestClient(app) as client:
        project_response = client.post(
            "/api/v1/projects", json={"name": f"状态汇总-{uuid4().hex}"}
        )
        assert project_response.status_code == 201, project_response.text
        project_id = project_response.json()["id"]
        path = f"/api/v1/projects/{project_id}/character-baseline-status"
        empty = client.get(path)
        assert empty.status_code == 200, empty.text
        assert empty.json() == {
            "total_characters": 0,
            "confirmed_trait_count": 0,
            "pending_candidate_count": 0,
            "baseline_run_id": None,
            "baseline_run_status": None,
            "baseline_empty_reason": None,
            "model_coverage": "unknown",
            "coverage_detail": None,
            "readiness": "no_documents",
        }

        document_response = client.post(
            f"/api/v1/projects/{project_id}/documents/text",
            json={
                "name": "角色.md",
                "content": "林澈喜欢蜜瓜。",
                "document_role": "character_profile",
                "narrative_context": {
                    "resolution_state": "confirmed",
                    "publication_status": "published",
                },
            },
        )
        assert document_response.status_code == 201, document_response.text
        assert client.get(path).json()["readiness"] == "no_completed_run"

        run = _completed_run(client, project_id)
        with SessionLocal() as db:
            db.add(AnalysisDiagnosticRow(run_id=run["id"], payload={
                "character_consistency": {
                    "outcome": "completed",
                    "snapshot_bound": True,
                    "material_coverage": "complete",
                },
            }))
            db.commit()
        assert client.get(path).json()["readiness"] == "not_generated"

        own = _candidate(project_id, run["id"])
        _candidate(project_id, run["id"], character_key="无关角色", trait_key="性格:谨慎")
        pending = client.get(path)
        assert pending.status_code == 200, pending.text
        assert pending.json()["total_characters"] == 2
        assert pending.json()["confirmed_trait_count"] == 0
        assert pending.json()["pending_candidate_count"] == 2
        assert pending.json()["model_coverage"] == "full"
        assert pending.json()["readiness"] == "ready"
        assert pending.json()["baseline_run_id"] == run["id"]
        assert pending.json()["baseline_run_status"] == "completed"
        assert pending.json()["baseline_empty_reason"] is None

        approved = _confirm(client, project_id, own)
        assert approved.status_code == 201, approved.text
        confirmed = client.get(path)
        assert confirmed.json()["confirmed_trait_count"] == 1
        assert confirmed.json()["pending_candidate_count"] == 1
        # An unrelated pending AI candidate remains visible as a warning, but
        # it never inflates the author-confirmed baseline count.


def test_character_baseline_status_keeps_historical_confirmed_but_not_old_pending():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        old = _completed_run(client, project["id"])
        own = _candidate(project["id"], old["id"])
        _candidate(
            project["id"], old["id"], character_key="旧候选角色",
            trait_key="性格:谨慎",
        )
        approved = _confirm(client, project["id"], own)
        assert approved.status_code == 201, approved.text
        current = _completed_run(client, project["id"])
        with SessionLocal() as db:
            db.add(AnalysisDiagnosticRow(run_id=current["id"], payload={
                "character_consistency": {
                    "outcome": "completed", "snapshot_bound": True,
                    "material_coverage": "complete",
                },
            }))
            db.commit()
        later_draft = _completed_run(
            client, project["id"], batch_mode="draft_review"
        )
        response = client.get(
            f"/api/v1/projects/{project['id']}/character-baseline-status"
        )
        assert response.status_code == 200, response.text
        assert response.json()["baseline_run_id"] == current["id"]
        assert response.json()["baseline_run_id"] not in (old["id"], later_draft["id"])
        assert response.json()["model_coverage"] == "full"
        assert response.json()["confirmed_trait_count"] == 1
        assert response.json()["pending_candidate_count"] == 0
        assert response.json()["total_characters"] == 1
        assert response.json()["readiness"] == "ready"


def test_character_baseline_status_can_select_current_snapshot_when_old_run_finishes_last():
    with TestClient(app) as client:
        project, first_document = _project_and_document(client)
        project_id = project["id"]
        old = _completed_run(client, project_id)
        _candidate(
            project_id, old["id"], character_key="旧稿角色",
            trait_key="性格:谨慎",
        )

        replacement = client.post(
            f"/api/v1/projects/{project_id}/documents/text",
            json={
                "name": first_document["name"],
                "content": "林澈现在仍然喜欢蜜瓜。",
                "document_role": "character_profile",
                "narrative_context": {
                    "resolution_state": "confirmed",
                    "publication_status": "published",
                },
            },
        )
        assert replacement.status_code == 201, replacement.text
        assert replacement.json()["version"] == 2
        current = _completed_run(client, project_id)
        current_candidate = _candidate(project_id, current["id"])
        approved = _confirm(client, project_id, current_candidate)
        assert approved.status_code == 201, approved.text
        with SessionLocal() as db:
            old_row = db.get(AnalysisRunRow, old["id"])
            current_row = db.get(AnalysisRunRow, current["id"])
            old_row.completed_at = datetime(2026, 9, 26, 12)
            current_row.completed_at = datetime(2026, 9, 26, 11)
            db.add(AnalysisDiagnosticRow(run_id=current["id"], payload={
                "character_consistency": {
                    "outcome": "completed", "snapshot_bound": True,
                    "material_coverage": "complete",
                },
            }))
            old_snapshot = db.scalar(select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == old["id"],
            ))
            current_snapshot = db.scalar(select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == current["id"],
            ))
            assert old_snapshot.document_version == 1
            assert current_snapshot.document_version == 2
            db.commit()

        path = f"/api/v1/projects/{project_id}/character-baseline-status"
        global_latest = client.get(path)
        selected = client.get(path, params={"baseline_run_id": current["id"]})
        assert global_latest.status_code == 200, global_latest.text
        assert global_latest.json()["baseline_run_id"] == old["id"]
        assert global_latest.json()["pending_candidate_count"] == 1
        assert selected.status_code == 200, selected.text
        assert selected.json()["baseline_run_id"] == current["id"]
        assert selected.json()["baseline_run_status"] == "completed"
        assert selected.json()["model_coverage"] == "full"
        assert selected.json()["readiness"] == "ready"
        assert selected.json()["total_characters"] == 1
        assert selected.json()["confirmed_trait_count"] == 1
        assert selected.json()["pending_candidate_count"] == 0


def test_character_baseline_status_rejects_nonbaseline_foreign_and_retired_legacy_run():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        other, _ = _project_and_document(client)
        legacy = _completed_run(client, project["id"], batch_mode="full_review")
        foreign = _completed_run(client, other["id"])
        draft = _completed_run(client, project["id"], batch_mode="draft_review")
        with patch("app.main.dispatch_analysis"):
            queued = client.post(
                f"/api/v1/projects/{project['id']}/analysis-runs"
            )
        assert queued.status_code == 202, queued.text
        with SessionLocal() as db:
            for run in (legacy, foreign, draft):
                db.add(AnalysisDiagnosticRow(run_id=run["id"], payload={
                    "character_consistency": {
                        "outcome": "partial", "snapshot_bound": True,
                        "reason_counts": {"key_object_support": 1},
                    },
                }))
            db.commit()
        path = f"/api/v1/projects/{project['id']}/character-baseline-status"
        valid_legacy = client.get(path, params={"baseline_run_id": legacy["id"]})
        assert valid_legacy.status_code == 200, valid_legacy.text
        assert valid_legacy.json()["baseline_run_id"] == legacy["id"]
        assert "build_diagnostics" not in valid_legacy.json()
        for invalid_id in (foreign["id"], draft["id"], queued.json()["id"], str(uuid4())):
            denied = client.get(path, params={"baseline_run_id": invalid_id})
            assert denied.status_code == 404, denied.text
            assert "build_diagnostics" not in denied.json()
        malformed = client.get(path, params={"baseline_run_id": ""})
        assert malformed.status_code == 422, malformed.text

        _completed_run(client, project["id"])
        retired_legacy = client.get(path, params={"baseline_run_id": legacy["id"]})
        assert retired_legacy.status_code == 404, retired_legacy.text


def test_character_baseline_status_scopes_every_count_to_project_workspace():
    foreign_workspace_id = str(uuid4())
    foreign_project_id = str(uuid4())
    with TestClient(app) as client:
        own, _ = _project_and_document(client)
        own_run = _completed_run(client, own["id"])
        _candidate(own["id"], own_run["id"])
        with SessionLocal() as db:
            db.add(WorkspaceRow(id=foreign_workspace_id, name="foreign"))
            db.flush()
            db.add(ProjectRow(
                id=foreign_project_id,
                workspace_id=foreign_workspace_id,
                name="foreign project",
            ))
            db.commit()
        foreign_path = (
            f"/api/v1/projects/{foreign_project_id}/character-baseline-status"
        )
        denied = client.get(foreign_path)
        assert denied.status_code == 404
        app.dependency_overrides[get_auth_context] = lambda: AuthContext(
            user_id=LOCAL_USER_ID,
            workspace_id=foreign_workspace_id,
            role="owner",
            anonymous=False,
        )
        try:
            isolated = client.get(foreign_path)
            reverse_denied = client.get(
                f"/api/v1/projects/{own['id']}/character-baseline-status"
            )
        finally:
            app.dependency_overrides.pop(get_auth_context, None)
        assert isolated.status_code == 200, isolated.text
        assert isolated.json()["total_characters"] == 0
        assert isolated.json()["confirmed_trait_count"] == 0
        assert isolated.json()["pending_candidate_count"] == 0
        assert reverse_denied.status_code == 404


def test_character_baseline_status_uses_bounded_aggregate_queries_above_100():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        for index in range(105):
            _candidate(
                project["id"], run["id"],
                character_key=f"角色{index:03d}", trait_key=f"性格:{index:03d}",
            )
        statements: list[str] = []

        def record_sql(_connection, _cursor, statement, _parameters,
                       _context, _executemany):
            if statement.lstrip().lower().startswith("select"):
                statements.append(statement.lower())

        event.listen(engine, "before_cursor_execute", record_sql)
        try:
            response = client.get(
                f"/api/v1/projects/{project['id']}/character-baseline-status"
            )
        finally:
            event.remove(engine, "before_cursor_execute", record_sql)
        assert response.status_code == 200, response.text
        assert response.json()["total_characters"] == 105
        assert response.json()["pending_candidate_count"] == 105
        assert response.json()["confirmed_trait_count"] == 0
        # Authentication itself performs a few fixed SELECTs. Candidate
        # scans remain three aggregate statements regardless of roster size.
        assert len(statements) <= 11, statements
        assert sum("character_trait_candidates" in s for s in statements) == 3
        # The endpoint may select a character key for DISTINCT but must never
        # hydrate every candidate's evidence, value or JSON context payload.
        assert not any(
            "character_trait_candidates.value" in statement
            or "character_trait_candidates.evidence" in statement
            or "character_trait_candidates.scope_payload" in statement
            for statement in statements
        )


_COMPLETE_PRIMARY_CHUNK_COUNTS = {
    "planned_chunks": 3,
    "processed_chunks": 3,
    "model_called_chunks": 3,
    "model_completed_chunks": 3,
    "model_uncalled_chunks": 0,
    "model_incomplete_chunks": 0,
}


_PARTIAL_BUILD_COUNTS = {
    "planned_chunks": 2,
    "processed_chunks": 2,
    "model_called_chunks": 2,
    "model_completed_chunks": 1,
    "model_uncalled_chunks": 0,
    "model_incomplete_chunks": 1,
}


def test_character_build_diagnostics_use_only_the_selected_baseline_even_with_candidates():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        project_id = project["id"]
        partial = _completed_run(client, project_id)
        full = _completed_run(client, project_id)
        with SessionLocal() as db:
            db.get(AnalysisRunRow, partial["id"]).completed_at = datetime(2025, 1, 1)
            db.get(AnalysisRunRow, full["id"]).completed_at = datetime(2025, 1, 2)
            db.add(AnalysisDiagnosticRow(run_id=partial["id"], payload={
                "model": {"reason_counts": {"semantic_quality": 1, "unauthorized": 1}},
                "character_consistency": {
                    "outcome": "partial", "snapshot_bound": True, "material_coverage": "partial",
                    "counts": _PARTIAL_BUILD_COUNTS,
                    "reason_counts": {
                        "key_object_support": 1, "source_formal": 1, "source_history": 1,
                        "forbidden": True, "chunk_limit": -1, "private note": 1,
                    },
                    "case_trace": [{"private note": "never project the trace"}],
                },
            }))
            db.add(AnalysisDiagnosticRow(run_id=full["id"], payload={
                "character_consistency": {
                    "outcome": "completed", "snapshot_bound": True, "material_coverage": "complete",
                    "counts": _COMPLETE_PRIMARY_CHUNK_COUNTS,
                    "reason_counts": {"key_object_support": 1},
                },
            }))
            db.commit()
        _candidate(project_id, partial["id"])

        path = f"/api/v1/projects/{project_id}/character-baseline-status"
        latest = client.get(path)
        assert latest.status_code == 200, latest.text
        assert latest.json()["baseline_run_id"] == full["id"]
        assert latest.json()["model_coverage"] == "full"
        assert "build_diagnostics" not in latest.json()

        selected = client.get(path, params={"baseline_run_id": partial["id"]})
        assert selected.status_code == 200, selected.text
        body = selected.json()
        assert body["baseline_run_id"] == partial["id"]
        assert body["readiness"] == "ready"  # Roster browsing, not deep-review readiness.
        assert body["pending_candidate_count"] == 1
        assert body["model_coverage"] == "partial"
        assert body["baseline_empty_reason"] is None
        assert body["build_diagnostics"] == {
            "chunks": {"planned": 2, "completed": 1},
            "reasons": [{"code": "object_evidence_unverified", "count": 1}],
        }
        assert "private note" not in selected.text


@pytest.mark.parametrize(("stage", "expected"), [
    ({"outcome": "partial", "snapshot_bound": True,
      "counts": {**_PARTIAL_BUILD_COUNTS, "model_incomplete_chunks": 0},
      "reason_counts": {"key_object_support": 1}}, None),
    ({"outcome": "partial", "reason_counts": {"key_object_support": 1}}, None),
    ({"outcome": "partial", "snapshot_bound": True, "counts": {"processed_chunks": 1}}, None),
    ({"outcome": "skipped", "snapshot_bound": True, "reason_code": "run_token_budget"},
     {"reasons": [{"code": "budget_limited"}]}),
    ({"outcome": "skipped", "snapshot_bound": True, "reason_code": "no_eligible_frozen_documents"},
     {"reasons": [{"code": "no_eligible_sources"}]}),
    ({"outcome": "degraded", "snapshot_bound": True, "reason_code": "model_stage_unavailable",
      "reason_counts": {"connect_timeout": 2, "read_timeout": 1, "forbidden": 1}},
     {"reasons": [{"code": "provider_configuration"}, {"code": "provider_unavailable"},
                  {"code": "execution_incomplete"}]}),
])
def test_character_build_diagnostics_report_only_verified_incomplete_signals(stage, expected):
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        with SessionLocal() as db:
            db.add(AnalysisDiagnosticRow(run_id=run["id"], payload={"character_consistency": stage}))
            db.commit()
        response = client.get(f"/api/v1/projects/{project['id']}/character-baseline-status")
        assert response.status_code == 200, response.text
        body = response.json()
        if expected is None:
            assert "build_diagnostics" not in body
        else:
            assert body["build_diagnostics"] == expected


@pytest.mark.parametrize(("stage", "expected"), [
    ({"outcome": "completed", "snapshot_bound": True, "material_coverage": "complete",
      "counts": {**_COMPLETE_PRIMARY_CHUNK_COUNTS, "pending_candidate_count": 0}}, "no_candidates"),
    ({"outcome": "degraded", "reason_counts": {"upstream_5xx": 1}}, "provider_unavailable"),
    ({"outcome": "partial", "reason_counts": {"unauthorized": 1}}, "provider_configuration"),
    ({"outcome": "partial", "reason_counts": {"scope_review_reviewer_rejected": 1,
      "baseline_coverage_scope_incomplete": 1}}, "evidence_unconfirmed"),
    ({"outcome": "partial", "reason_counts": {"scope_review_reviewer_rejected": 1,
      "read_timeout": 1}}, "provider_unavailable"),
    ({"outcome": "partial", "reason_counts": {"upstream_5xx": True, "private text": 1}}, "incomplete"),
    ({"outcome": "completed", "snapshot_bound": True, "material_coverage": "complete"}, "unknown"),
])
def test_empty_baseline_diagnostic_agrees_on_both_author_pages(stage, expected):
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        with SessionLocal() as db:
            db.add(AnalysisDiagnosticRow(run_id=run["id"], payload={"character_consistency": stage}))
            db.commit()
        for route in ("character-baseline-status", "characters"):
            response = client.get(f"/api/v1/projects/{project['id']}/{route}")
            assert response.status_code == 200
            assert response.json()["baseline_empty_reason"] == expected
            assert "baseline_evidence_checks" not in response.json()
            assert "private text" not in response.text


def test_empty_baseline_only_shows_recorded_rejection_categories_until_candidates_exist():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        project_id = project["id"]
        run = _completed_run(client, project_id)
        with SessionLocal() as db:
            db.add(AnalysisDiagnosticRow(run_id=run["id"], payload={"character_consistency": {
                "outcome": "partial", "reason_counts": {
                    "scope_review_reviewer_rejected": 2, "scope_review_negative_level_supported": 1,
                    "scope_review_negative_object_relation": 2, "scope_review_negative_actor": True,
                    "scope_review_negative_actuality": 3, "scope_review_negative_private text": 1,
                },
            }}))
            db.commit()
        for route in ("character-baseline-status", "characters"):
            response = client.get(f"/api/v1/projects/{project_id}/{route}")
            assert response.status_code == 200
            assert response.json()["baseline_evidence_checks"] == ["object_relation", "level_supported"]
            assert "private text" not in response.text
        _candidate(project_id, run["id"])
        for route in ("character-baseline-status", "characters"):
            result = client.get(f"/api/v1/projects/{project_id}/{route}").json()
            assert result["baseline_empty_reason"] is None
            assert "baseline_evidence_checks" not in result


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete"}, "full"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": _COMPLETE_PRIMARY_CHUNK_COUNTS}, "full"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete", "counts": {}}, "full"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {key: 0 for key in _COMPLETE_PRIMARY_CHUNK_COUNTS}}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {"planned_chunks": 0, "processed_chunks": 0}}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {"planned_chunks": 3, "processed_chunks": 3}}, "full"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {**_COMPLETE_PRIMARY_CHUNK_COUNTS,
                     "model_called_chunks": 2, "model_completed_chunks": 2,
                     "model_uncalled_chunks": 1,
                     "model_incomplete_chunks": 1}}, "partial"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {**_COMPLETE_PRIMARY_CHUNK_COUNTS,
                     "model_completed_chunks": 2,
                     "model_incomplete_chunks": 1}}, "partial"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {**_COMPLETE_PRIMARY_CHUNK_COUNTS,
                     "model_uncalled_chunks": 1}}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {key: value for key, value in _COMPLETE_PRIMARY_CHUNK_COUNTS.items()
                     if key != "model_incomplete_chunks"}}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {**_COMPLETE_PRIMARY_CHUNK_COUNTS,
                     "model_called_chunks": True}}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete", "counts": []}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {"planned_chunks": 3, "processed_chunks": 2}}, "partial"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "counts": {"planned_chunks": 3, "processed_chunks": 4}}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "partial"}, "partial"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "explanation_coverage": "not_run"}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": True,
          "material_coverage": "complete",
          "explanation_coverage": "partial"}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": False,
          "material_coverage": "complete"}, "unknown"),
        ({"outcome": "completed", "material_coverage": "complete"}, "unknown"),
        ({"outcome": "completed", "snapshot_bound": True}, "unknown"),
        ({"outcome": "partial"}, "partial"),
    ],
)
def test_character_roster_full_coverage_requires_bound_complete_snapshot(stage, expected):
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        with SessionLocal() as db:
            db.add(
                AnalysisDiagnosticRow(
                    run_id=run["id"],
                    payload={"character_consistency": stage},
                )
            )
            db.commit()
        response = client.get(f"/api/v1/projects/{project['id']}/characters")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source_run_id"] == run["id"]
    assert body["model_coverage"] == expected
    if expected != "full":
        assert "完整" not in body["coverage_detail"]


def test_replaced_source_marks_pending_candidate_stale_and_blocks_confirmation():
    with TestClient(app) as client:
        project, document = _project_and_document(client)
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(project["id"], run["id"])

        roster = client.get(f"/api/v1/projects/{project['id']}/characters")
        assert roster.status_code == 200, roster.text
        assert roster.json()["readiness"] == "ready"
        assert roster.json()["total"] == 1

        replacement = client.post(
            f"/api/v1/projects/{project['id']}/documents/text",
            json={"name": document["name"], "content": "林澈现在喜欢苹果。"},
        )
        assert replacement.status_code == 201, replacement.text
        detail_path = (
            f"/api/v1/projects/{project['id']}/characters/"
            f"{quote('林澈', safe='')}/profile-candidates/{candidate_id}"
        )
        detail = client.get(detail_path)
        assert detail.status_code == 200, detail.text
        assert detail.json()["status"] == "stale"
        assert detail.json()["reviewable"] is False

        decision = client.post(
            _decision_path(project["id"], candidate_id),
            json={"decision": "confirm", "expected_revision": 0},
        )
        assert decision.status_code == 409, decision.text
        assert decision.json()["detail"]["code"] == "character_trait_candidate_stale"


def test_narrative_context_revision_marks_candidate_stale_and_blocks_confirmation():
    with TestClient(app) as client:
        project, document = _project_and_document(client)
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(project["id"], run["id"])
        detail_path = (
            f"/api/v1/projects/{project['id']}/characters/"
            f"{quote('林澈', safe='')}/profile-candidates/{candidate_id}"
        )

        before = client.get(detail_path)
        assert before.status_code == 200, before.text
        assert before.json()["reviewable"] is True

        revision = client.post(
            f"/api/v1/projects/{project['id']}/documents/{document['id']}"
            "/narrative-context/revisions",
            json={
                "expected_revision": 1,
                "resolution_state": "confirmed",
                "publication_status": "published",
                "scope": {
                    "timeline_key": "main",
                    "branch": {
                        "path": ["main", "route-a"],
                        "exclusive_group": "route",
                    },
                },
            },
        )
        assert revision.status_code == 201, revision.text

        detail = client.get(detail_path)
        assert detail.status_code == 200, detail.text
        assert detail.json()["status"] == "stale"
        assert detail.json()["reviewable"] is False

        decision = client.post(
            _decision_path(project["id"], candidate_id),
            json={"decision": "confirm", "expected_revision": 0},
        )
        assert decision.status_code == 409, decision.text
        assert decision.json()["detail"]["code"] == "character_trait_candidate_stale"


def test_semantically_equivalent_trait_labels_cannot_confirm_opposite_values():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        positive = _candidate(project["id"], run["id"])
        negative = _candidate(
            project["id"],
            run["id"],
            trait_key="蜜瓜喜好",
            value="讨厌蜜瓜",
            polarity="negative",
        )
        confirmed = client.post(
            _decision_path(project["id"], positive),
            json={"decision": "confirm", "expected_revision": 0},
        )
        assert confirmed.status_code == 201, confirmed.text

        conflict = client.post(
            _decision_path(project["id"], negative),
            json={"decision": "confirm", "expected_revision": 0},
        )
        assert conflict.status_code == 409, conflict.text
        assert (
            conflict.json()["detail"]["code"]
            == "character_trait_confirmation_conflict"
        )


def test_same_value_opposite_polarity_requires_supersession_in_overlapping_release():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        positive = _candidate(
            project["id"], run["id"], comparison_key="preference:蜜瓜",
            value="喜欢蜜瓜", polarity="positive",
        )
        negative = _candidate(
            project["id"], run["id"], comparison_key="preference:蜜瓜",
            value="喜欢蜜瓜", polarity="negative",
        )
        assert positive != negative
        assert _confirm(client, project["id"], positive).status_code == 201

        conflict = _confirm(client, project["id"], negative)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["detail"]["code"] == "character_trait_confirmation_conflict"
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, positive).review_state == "confirmed"
            assert db.get(CharacterTraitCandidateRow, negative).review_state == "pending"


def test_same_value_opposite_polarity_can_coexist_in_disjoint_release_ranges():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        earlier = _candidate(
            project["id"], run["id"], comparison_key="preference:蜜瓜",
            value="喜欢蜜瓜", polarity="positive",
            valid_until_release_ordinal=1,
        )
        later = _candidate(
            project["id"], run["id"], comparison_key="preference:蜜瓜",
            value="喜欢蜜瓜", polarity="negative",
            valid_from_release_ordinal=2,
        )
        assert _confirm(client, project["id"], earlier).status_code == 201
        confirmed = _confirm(client, project["id"], later)
        assert confirmed.status_code == 201, confirmed.text


def test_distinct_object_preferences_with_generic_trait_key_can_both_be_confirmed():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        melon = _candidate(
            project["id"], run["id"],
            trait_key="food_preference",
            comparison_key="preference:蜜瓜",
            value="喜欢蜜瓜",
        )
        grape = _candidate(
            project["id"], run["id"],
            trait_key="food_preference",
            comparison_key="preference:葡萄",
            value="讨厌葡萄",
            polarity="negative",
        )

        assert _confirm(client, project["id"], melon).status_code == 201
        second = _confirm(client, project["id"], grape)
        assert second.status_code == 201, second.text
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, melon).review_state == "confirmed"
            assert db.get(CharacterTraitCandidateRow, grape).review_state == "confirmed"


def test_same_value_preferences_for_distinct_known_objects_can_both_be_confirmed():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        melon = _candidate(
            project["id"], run["id"],
            trait_key="food_preference", comparison_key="preference:蜜瓜",
            value="喜欢水果",
        )
        grape = _candidate(
            project["id"], run["id"],
            trait_key="food_preference", comparison_key="preference:葡萄",
            value="喜欢水果",
        )

        assert melon != grape
        assert _confirm(client, project["id"], melon).status_code == 201
        second = _confirm(client, project["id"], grape)
        assert second.status_code == 201, second.text


def test_same_object_key_conflicts_even_when_trait_labels_differ():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        first = _candidate(
            project["id"], run["id"],
            trait_key="melon_preference",
            comparison_key="preference:蜜瓜",
            value="喜欢蜜瓜",
        )
        second = _candidate(
            project["id"], run["id"],
            trait_key="fruit_choice",
            comparison_key="preference:蜜瓜",
            value="讨厌蜜瓜",
            polarity="negative",
        )

        assert _confirm(client, project["id"], first).status_code == 201
        conflict = _confirm(client, project["id"], second)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["detail"]["code"] == "character_trait_confirmation_conflict"


def test_same_object_alias_can_explicitly_supersede_confirmed_candidate():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        first = _candidate(
            project["id"], run["id"],
            trait_key="melon_preference",
            comparison_key="preference:蜜瓜",
            value="喜欢蜜瓜",
        )
        assert _confirm(client, project["id"], first).status_code == 201
        replacement = _candidate(
            project["id"], run["id"],
            trait_key="fruit_choice",
            comparison_key="preference:蜜瓜",
            value="讨厌蜜瓜",
            polarity="negative",
            supersedes_candidate_id=first,
        )

        confirmed = _confirm(client, project["id"], replacement)
        assert confirmed.status_code == 201, confirmed.text
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, first).review_state == "superseded"
            assert db.get(CharacterTraitCandidateRow, replacement).review_state == "confirmed"


def test_same_object_different_value_axes_have_distinct_rows_and_can_coexist():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        trust = _candidate(
            project["id"], run["id"],
            trait_type="value",
            trait_key="companion_trust",
            comparison_key="value:同伴",
            value="信任同伴",
        )
        protect = _candidate(
            project["id"], run["id"],
            trait_type="value",
            trait_key="companion_protection",
            comparison_key="value:同伴",
            value="保护同伴",
        )

        assert trust != protect
        assert _confirm(client, project["id"], trust).status_code == 201
        second = _confirm(client, project["id"], protect)
        assert second.status_code == 201, second.text
        with SessionLocal() as db:
            first_row = db.get(CharacterTraitCandidateRow, trust)
            second_row = db.get(CharacterTraitCandidateRow, protect)
            assert first_row.candidate_fingerprint != second_row.candidate_fingerprint
            assert first_row.review_state == second_row.review_state == "confirmed"


def test_major_ooc_dimensions_round_trip_structured_objects_through_api():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client,
            content="林澈长期信任周尧，也承诺保护周尧，并坚持重建北境。",
        )
        run = _completed_run(client, project["id"])
        rows = (
            (
                "relationship_attitude",
                "trust_orientation",
                "周尧",
                "林澈长期信任周尧",
            ),
            (
                "relationship_attitude",
                "protection_commitment",
                "周尧",
                "林澈承诺保护周尧",
            ),
            (
                "motivation_goal",
                "pursuit_commitment",
                "重建北境",
                "林澈长期坚持重建北境",
            ),
        )
        candidate_ids: list[str] = []
        for trait_type, trait_key, key_object, value in rows:
            candidate_id = _candidate(
                project["id"],
                run["id"],
                trait_type=trait_type,
                trait_key=trait_key,
                comparison_key=stable_trait_identity(
                    trait_type, trait_key, key_object
                ),
                key_object=key_object,
                value=value,
            )
            detail = client.get(_candidate_path(project["id"], candidate_id))
            assert detail.status_code == 200, detail.text
            assert detail.json()["trait_type"] == trait_type
            assert detail.json()["key_object"] == key_object
            assert detail.json()["comparison_key"] == stable_trait_identity(
                trait_type, trait_key, key_object
            )
            assert _confirm(client, project["id"], candidate_id).status_code == 201
            candidate_ids.append(candidate_id)

        profile = client.get(
            f"/api/v1/projects/{project['id']}/characters/{quote('林澈', safe='')}"
        )
        assert profile.status_code == 200, profile.text
        confirmed = {
            row["id"]: (row["trait_type"], row["key_object"])
            for row in profile.json()["confirmed_traits"]
        }
        assert confirmed == {
            candidate_ids[0]: ("relationship_attitude", "周尧"),
            candidate_ids[1]: ("relationship_attitude", "周尧"),
            candidate_ids[2]: ("motivation_goal", "重建北境"),
        }
        with SessionLocal() as db:
            for candidate_id, (_, _, key_object, _) in zip(candidate_ids, rows):
                candidate_row = db.get(CharacterTraitCandidateRow, candidate_id)
                review = db.scalar(
                    select(CharacterTraitReviewRow)
                    .where(
                        CharacterTraitReviewRow.candidate_id == candidate_id,
                        CharacterTraitReviewRow.decision == "confirm",
                    )
                    .order_by(CharacterTraitReviewRow.created_at.desc())
                )
                snapshot = candidate_snapshot_payload(candidate_row, review)
                assert snapshot["schema_version"] == 1
                assert snapshot["key_object"] == key_object
                assert snapshot["comparison_key"] == candidate_row.comparison_key

        with pytest.raises(ValueError, match="key_object"):
            _candidate(
                project["id"],
                run["id"],
                trait_type="relationship_attitude",
                trait_key="trust_orientation",
                comparison_key=stable_trait_identity(
                    "relationship_attitude", "trust_orientation", "周尧"
                ),
                key_object="顾岚",
                value="林澈长期信任周尧",
            )


@pytest.mark.parametrize("migrated_null_key", (False, True))
def test_old_object_only_fingerprint_reuses_same_axis_but_not_different_axis(
    migrated_null_key: bool,
):
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        trust_id = _candidate(
            project["id"], run["id"],
            trait_type="value", trait_key="companion_trust",
            comparison_key="value:同伴", value="信任同伴",
        )
        with SessionLocal() as db:
            original = db.get(CharacterTraitCandidateRow, trust_id)
            assert original is not None
            semantic_evidence = [
                {
                    "document_id": item["document_id"],
                    "document_version": item["document_version"],
                    "content_sha256": item["content_sha256"],
                    "line_start": item["line_start"],
                    "line_end": item["line_end"],
                    "text": item["text"],
                }
                for item in original.evidence
            ]
            original.candidate_fingerprint = payload_sha256({
                "character_key": original.character_key,
                "trait_type": original.trait_type,
                "comparison_key": original.comparison_key,
                "polarity": original.polarity,
                "stability": original.stability,
                "contexts": original.contexts,
                "origin": original.origin,
                "authority_tier": original.authority_tier,
                "scope_sha256": original.scope_sha256,
                "valid_from_release_ordinal": original.valid_from_release_ordinal,
                "valid_until_release_ordinal": original.valid_until_release_ordinal,
                "semantic_evidence_sha256": payload_sha256(semantic_evidence),
                "supersedes_candidate_id": original.supersedes_candidate_id,
                "generator_version": original.generator_version,
            })
            candidate = {
                "character_key": original.character_key,
                "character_display_name": original.character_display_name,
                "trait_type": original.trait_type,
                "trait_key": original.trait_key,
                "comparison_key": original.comparison_key,
                "value": original.value,
                "polarity": original.polarity,
                "stability": original.stability,
                "contexts": original.contexts,
                "origin": original.origin,
                "authority_tier": original.authority_tier,
                "confidence": original.confidence,
                "scope": original.scope_payload,
                "valid_from_release_ordinal": original.valid_from_release_ordinal,
                "valid_until_release_ordinal": original.valid_until_release_ordinal,
                "evidence": original.evidence,
                "generator_version": original.generator_version,
                "provenance": original.provenance,
            }
            if migrated_null_key:
                # 0014 adds a nullable key. A real pre-0014 row retains the
                # object-bearing old fingerprint but has no stored key.
                original.comparison_key = None
            db.commit()

            same, created = upsert_character_trait_candidate(
                db, project_id=project["id"], source_run_id=run["id"],
                candidate=candidate,
            )
            assert not created and same.id == trust_id
            different, created = upsert_character_trait_candidate(
                db, project_id=project["id"], source_run_id=run["id"],
                candidate={
                    **candidate,
                    "trait_key": "companion_protection",
                    "value": "保护同伴",
                },
            )
            assert created and different.id != trust_id
            assert different.candidate_fingerprint != original.candidate_fingerprint


def test_legacy_preference_link_cannot_lower_confirmed_authority():
    with TestClient(app) as client:
        project, profile_document = _project_and_document(client)
        canon_response = client.post(
            f"/api/v1/projects/{project['id']}/documents/text",
            json={
                "name": "world.md",
                "content": "林澈一直喜欢蜜瓜。",
                "document_role": "canon",
                "narrative_context": {
                    "resolution_state": "confirmed",
                    "publication_status": "published",
                },
            },
        )
        assert canon_response.status_code == 201, canon_response.text
        run = _completed_run(client, project["id"])
        canon = _candidate(
            project["id"], run["id"], trait_key="food_preference",
            comparison_key=None, authority_tier="core_canon",
            document_id=canon_response.json()["id"],
        )
        assert _confirm(client, project["id"], canon).status_code == 201
        formal = _candidate(
            project["id"], run["id"], trait_key="food_preference",
            comparison_key="preference:蜜瓜", authority_tier="formal_record",
            document_id=profile_document["id"],
        )

        link = client.post(
            f"/api/v1/projects/{project['id']}/characters/{quote('林澈', safe='')}"
            f"/profile-candidates/{formal}/supersession-links",
            json={"supersedes_candidate_id": canon, "expected_revision": 0},
        )
        assert link.status_code == 409, link.text
        assert link.json()["detail"]["code"] == "character_trait_supersession_conflict"
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, canon).review_state == "confirmed"
            assert db.get(CharacterTraitCandidateRow, formal).review_state == "pending"


def test_legacy_preference_confirmation_rechecks_authority_after_link():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        legacy = _candidate(
            project["id"], run["id"], trait_key="food_preference",
            comparison_key=None,
        )
        assert _confirm(client, project["id"], legacy).status_code == 201
        keyed = _candidate(
            project["id"], run["id"], trait_key="food_preference",
            comparison_key="preference:蜜瓜",
        )
        link = client.post(
            f"/api/v1/projects/{project['id']}/characters/{quote('林澈', safe='')}"
            f"/profile-candidates/{keyed}/supersession-links",
            json={"supersedes_candidate_id": legacy, "expected_revision": 0},
        )
        assert link.status_code == 201, link.text
        linked = link.json()["candidate"]["id"]

        # A previously linked pending row must not bypass the confirmation
        # guard if the confirmed baseline's authority changes in the meantime.
        with SessionLocal() as db:
            db.get(CharacterTraitCandidateRow, legacy).authority_tier = "core_canon"
            db.commit()
        blocked = _confirm(client, project["id"], linked)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["detail"]["code"] == "character_trait_supersession_conflict"
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, legacy).review_state == "confirmed"
            assert db.get(CharacterTraitCandidateRow, linked).review_state == "pending"


def test_pre0014_preference_upgrade_needs_explicit_supersession():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        legacy_id = _candidate(
            project["id"], run["id"],
            trait_key="food_preference", comparison_key="preference:蜜瓜",
        )
        with SessionLocal() as db:
            legacy = db.get(CharacterTraitCandidateRow, legacy_id)
            assert legacy is not None
            candidate_input = _candidate_input_from_row(
                legacy, comparison_key="preference:蜜瓜"
            )
            old_fingerprint = _pre0014_fingerprint(legacy, "preference:蜜瓜")
            assert old_fingerprint != legacy.candidate_fingerprint
            # Simulate a confirmed pre-0014 row after migration: its old hash
            # contains the parsed object, while the new column remains NULL.
            legacy.candidate_fingerprint = old_fingerprint
            legacy.comparison_key = None
            assert legacy.support_binding_mode == "legacy_v1"
            db.commit()

        pre0014_detail = client.get(_candidate_path(project["id"], legacy_id))
        assert pre0014_detail.status_code == 200
        assert pre0014_detail.json()["support_bindings_status"] == "legacy"
        assert pre0014_detail.json()["reviewable"] is True
        assert _confirm(client, project["id"], legacy_id).status_code == 201
        with SessionLocal() as db:
            legacy = db.get(CharacterTraitCandidateRow, legacy_id)
            legacy_before_upgrade = (
                legacy.candidate_fingerprint, legacy.comparison_key,
                legacy.review_state, legacy.lock_version, legacy.evidence_sha256,
            )
            keyed, created = upsert_character_trait_candidate(
                db, project_id=project["id"], source_run_id=run["id"],
                candidate=candidate_input,
            )
            assert created and keyed.id != legacy_id
            assert keyed.review_state == "pending"
            assert keyed.comparison_key == "preference:蜜瓜"
            assert keyed.candidate_fingerprint != old_fingerprint
            keyed_id = keyed.id
            db.commit()

        with SessionLocal() as db:
            repeated, created = upsert_character_trait_candidate(
                db, project_id=project["id"], source_run_id=run["id"],
                candidate=candidate_input,
            )
            assert not created and repeated.id == keyed_id
            legacy = db.get(CharacterTraitCandidateRow, legacy_id)
            assert (
                legacy.candidate_fingerprint, legacy.comparison_key,
                legacy.review_state, legacy.lock_version, legacy.evidence_sha256,
            ) == legacy_before_upgrade

        profile_path = (
            f"/api/v1/projects/{project['id']}/characters/{quote('林澈', safe='')}"
        )
        profile = client.get(profile_path)
        assert profile.status_code == 200, profile.text
        assert {item["id"] for item in profile.json()["confirmed_traits"]} == {legacy_id}
        assert profile.json()["pending_candidate_count"] == 1

        blocked = _confirm(client, project["id"], keyed_id)
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["detail"]["code"] == "character_trait_confirmation_conflict"
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, keyed_id).review_state == "pending"
            legacy = db.get(CharacterTraitCandidateRow, legacy_id)
            assert (
                legacy.candidate_fingerprint, legacy.comparison_key,
                legacy.review_state, legacy.lock_version, legacy.evidence_sha256,
            ) == legacy_before_upgrade

        link_path = (
            f"{profile_path}/profile-candidates/{keyed_id}/supersession-links"
        )
        link_request = {
            "supersedes_candidate_id": legacy_id,
            "expected_revision": 0,
        }
        wrong_target = client.post(
            link_path,
            json={**link_request, "supersedes_candidate_id": str(uuid4())},
        )
        assert wrong_target.status_code == 409, wrong_target.text
        linked_response = client.post(link_path, json=link_request)
        assert linked_response.status_code == 201, linked_response.text
        assert linked_response.json()["created"] is True
        linked_id = linked_response.json()["candidate"]["id"]
        assert linked_id not in {legacy_id, keyed_id}
        assert linked_response.json()["candidate"]["comparison_key"] == "preference:蜜瓜"
        assert linked_response.json()["candidate"]["supersedes_candidate_id"] == legacy_id
        repeated_link = client.post(link_path, json=link_request)
        assert repeated_link.status_code == 201, repeated_link.text
        assert repeated_link.json()["created"] is False
        assert repeated_link.json()["candidate"]["id"] == linked_id

        headers = {"Idempotency-Key": f"legacy-upgrade-{linked_id}"}
        confirmed = _confirm(client, project["id"], linked_id, headers=headers)
        assert confirmed.status_code == 201, confirmed.text
        retried = _confirm(client, project["id"], linked_id, headers=headers)
        assert retried.status_code == 201, retried.text
        assert retried.json()["deduplicated"] is True

        with SessionLocal() as db:
            legacy = db.get(CharacterTraitCandidateRow, legacy_id)
            linked = db.get(CharacterTraitCandidateRow, linked_id)
            assert legacy.review_state == "superseded"
            assert legacy.candidate_fingerprint == old_fingerprint
            assert legacy.comparison_key is None
            assert linked.review_state == "confirmed"
            assert linked.comparison_key == "preference:蜜瓜"

        repeated_link = client.post(link_path, json=link_request)
        assert repeated_link.status_code == 201, repeated_link.text
        assert repeated_link.json()["created"] is False
        assert repeated_link.json()["candidate"]["id"] == linked_id
        assert repeated_link.json()["candidate"]["review_state"] == "confirmed"

        profile = client.get(profile_path)
        assert profile.status_code == 200, profile.text
        assert {item["id"] for item in profile.json()["confirmed_traits"]} == {linked_id}


def test_keyed_preference_with_old_hash_is_reused_when_stored_key_matches():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(
            project["id"], run["id"], comparison_key="preference:蜜瓜",
        )
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            candidate_input = _candidate_input_from_row(
                row, comparison_key="preference:蜜瓜"
            )
            old_fingerprint = _pre0014_fingerprint(row, "preference:蜜瓜")
            row.candidate_fingerprint = old_fingerprint
            db.commit()

        with SessionLocal() as db:
            existing, created = upsert_character_trait_candidate(
                db, project_id=project["id"], source_run_id=run["id"],
                candidate=candidate_input,
            )
            assert not created and existing.id == candidate_id
            assert existing.candidate_fingerprint == old_fingerprint


def test_same_object_same_value_axis_conflicts_and_wrong_axis_cannot_supersede():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        trust = _candidate(
            project["id"], run["id"],
            trait_type="value",
            trait_key="companion_trust",
            comparison_key="value:同伴",
            value="信任同伴",
        )
        assert _confirm(client, project["id"], trust).status_code == 201

        opposed = _candidate(
            project["id"], run["id"],
            trait_type="value",
            trait_key="companion_trust",
            comparison_key="value:同伴",
            value="不信任同伴",
            polarity="negative",
        )
        conflict = _confirm(client, project["id"], opposed)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["detail"]["code"] == "character_trait_confirmation_conflict"

        with SessionLocal() as db:
            snapshot = db.scalar(
                select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run["id"])
            )
            assert snapshot is not None
            candidate = {
                "character_key": "林澈",
                "character_display_name": "林澈",
                "trait_type": "value",
                "trait_key": "companion_protection",
                "comparison_key": "value:同伴",
                "value": "保护同伴",
                "polarity": "positive",
                "stability": "stable",
                "origin": "explicit_setting",
                "authority_tier": "formal_record",
                "confidence": 0.95,
                "scope": {
                    "schema_version": 1,
                    "timeline_key": "main",
                    "release": {"key": "v1", "ordinal": 1},
                    "branch": {"path": ["main"]},
                },
                "evidence": [{
                    "input_id": snapshot.id,
                    "document_id": snapshot.document_id,
                    "document_name": snapshot.document_name,
                    "document_version": snapshot.document_version,
                    "content_sha256": snapshot.content_sha256,
                    "line_start": 1,
                    "line_end": 1,
                    "text": snapshot.content,
                }],
                "generator_version": "api-contract-test-v1",
                "supersedes_candidate_id": trust,
            }
            with pytest.raises(ValueError, match="superseded candidate is incompatible"):
                upsert_character_trait_candidate(
                    db,
                    project_id=project["id"],
                    source_run_id=run["id"],
                    candidate=candidate,
                )


@pytest.mark.parametrize("legacy_position", ["confirmed", "pending"])
def test_missing_legacy_object_key_preserves_conservative_confirmation_conflict(
    legacy_position: str,
):
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        first = _candidate(
            project["id"], run["id"],
            trait_key="food_preference",
            comparison_key=(
                None if legacy_position == "confirmed" else "preference:蜜瓜"
            ),
            value="喜欢蜜瓜",
        )
        second = _candidate(
            project["id"], run["id"],
            trait_key="food_preference",
            comparison_key=(
                None if legacy_position == "pending" else "preference:葡萄"
            ),
            value="讨厌葡萄",
            polarity="negative",
        )

        assert _confirm(client, project["id"], first).status_code == 201
        conflict = _confirm(client, project["id"], second)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["detail"]["code"] == "character_trait_confirmation_conflict"
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, second).review_state == "pending"


def test_invalid_stored_object_key_uses_legacy_label_conflict_rule():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        first = _candidate(
            project["id"], run["id"],
            trait_key="food_preference",
            comparison_key="preference:蜜瓜",
            value="喜欢蜜瓜",
        )
        second = _candidate(
            project["id"], run["id"],
            trait_key="food_preference",
            comparison_key="preference:葡萄",
            value="讨厌葡萄",
            polarity="negative",
        )
        with SessionLocal() as db:
            db.get(CharacterTraitCandidateRow, second).comparison_key = "preference:bad key"
            db.commit()

        assert _confirm(client, project["id"], first).status_code == 201
        conflict = _confirm(client, project["id"], second)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["detail"]["code"] == "character_trait_confirmation_conflict"


def test_non_object_dimension_keeps_trait_label_conflict_rule():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        first = _candidate(
            project["id"], run["id"],
            trait_type="core_personality",
            trait_key="social_initiative",
            comparison_key="core_personality:外向性",
            value="主动交谈",
        )
        second = _candidate(
            project["id"], run["id"],
            trait_type="core_personality",
            trait_key="social_initiative",
            comparison_key="core_personality:社交主动性",
            value="避免交谈",
            polarity="negative",
        )

        assert _confirm(client, project["id"], first).status_code == 201
        conflict = _confirm(client, project["id"], second)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["detail"]["code"] == "character_trait_confirmation_conflict"


def test_object_confirmation_still_requires_author_workspace_and_csrf():
    with patch.multiple(
        settings,
        auth_mode="required",
        auth_secret_key="api-contract-test-secret-key-32-bytes",
        auth_cookie_secure=False,
        auth_cookie_samesite="lax",
    ), TestClient(app) as owner, TestClient(app) as other:
        owner_registration = owner.post(
            "/api/v1/auth/register",
            json={
                "email": f"owner-{uuid4().hex}@example.com",
                "password": "correct horse battery staple",
                "display_name": "Owner",
            },
        )
        other_registration = other.post(
            "/api/v1/auth/register",
            json={
                "email": f"other-{uuid4().hex}@example.com",
                "password": "correct horse battery staple",
                "display_name": "Other",
            },
        )
        assert owner_registration.status_code == 201, owner_registration.text
        assert other_registration.status_code == 201, other_registration.text
        owner_headers = {"X-CSRF-Token": owner_registration.headers["X-CSRF-Token"]}
        other_headers = {"X-CSRF-Token": other_registration.headers["X-CSRF-Token"]}
        project, _ = _project_and_document(owner, headers=owner_headers)
        run = _completed_run(owner, project["id"], headers=owner_headers)
        candidate_id = _candidate(
            project["id"], run["id"],
            trait_key="food_preference",
            comparison_key="preference:蜜瓜",
        )

        forbidden = _confirm(other, project["id"], candidate_id, headers=other_headers)
        assert forbidden.status_code == 404, forbidden.text
        csrf_missing = _confirm(owner, project["id"], candidate_id)
        assert csrf_missing.status_code == 403, csrf_missing.text
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, candidate_id).review_state == "pending"
        confirmed = _confirm(owner, project["id"], candidate_id, headers=owner_headers)
        assert confirmed.status_code == 201, confirmed.text


def test_legacy_preference_link_requires_author_workspace_and_csrf():
    with patch.multiple(
        settings,
        auth_mode="required",
        auth_secret_key="api-contract-test-secret-key-32-bytes",
        auth_cookie_secure=False,
        auth_cookie_samesite="lax",
    ), TestClient(app) as owner, TestClient(app) as other:
        owner_registration = owner.post(
            "/api/v1/auth/register",
            json={
                "email": f"owner-{uuid4().hex}@example.com",
                "password": "correct horse battery staple",
                "display_name": "Owner",
            },
        )
        other_registration = other.post(
            "/api/v1/auth/register",
            json={
                "email": f"other-{uuid4().hex}@example.com",
                "password": "correct horse battery staple",
                "display_name": "Other",
            },
        )
        assert owner_registration.status_code == 201, owner_registration.text
        assert other_registration.status_code == 201, other_registration.text
        owner_headers = {"X-CSRF-Token": owner_registration.headers["X-CSRF-Token"]}
        other_headers = {"X-CSRF-Token": other_registration.headers["X-CSRF-Token"]}
        project, _ = _project_and_document(owner, headers=owner_headers)
        run = _completed_run(owner, project["id"], headers=owner_headers)
        legacy_id = _candidate(
            project["id"], run["id"],
            trait_key="food_preference", comparison_key=None,
        )
        assert _confirm(owner, project["id"], legacy_id, headers=owner_headers).status_code == 201
        keyed_id = _candidate(
            project["id"], run["id"],
            trait_key="food_preference", comparison_key="preference:蜜瓜",
        )
        link_path = (
            f"/api/v1/projects/{project['id']}/characters/{quote('林澈', safe='')}"
            f"/profile-candidates/{keyed_id}/supersession-links"
        )
        link_request = {"supersedes_candidate_id": legacy_id, "expected_revision": 0}
        forbidden = other.post(link_path, json=link_request, headers=other_headers)
        assert forbidden.status_code == 404, forbidden.text
        csrf_missing = owner.post(link_path, json=link_request)
        assert csrf_missing.status_code == 403, csrf_missing.text
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, legacy_id).review_state == "confirmed"
            assert db.get(CharacterTraitCandidateRow, keyed_id).review_state == "pending"
        linked = owner.post(link_path, json=link_request, headers=owner_headers)
        assert linked.status_code == 201, linked.text
        assert linked.json()["candidate"]["supersedes_candidate_id"] == legacy_id


def test_object_confirmation_retried_with_stale_revision_is_rejected():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(
            project["id"], run["id"],
            trait_key="food_preference",
            comparison_key="preference:蜜瓜",
        )

        first = _confirm(client, project["id"], candidate_id)
        stale = _confirm(client, project["id"], candidate_id)
        assert first.status_code == 201, first.text
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "character_trait_revision_conflict"


def test_concurrent_confirmation_of_one_object_candidate_commits_once():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(
            project["id"], run["id"],
            trait_key="food_preference",
            comparison_key="preference:蜜瓜",
        )
        ready = Barrier(2)

        def decide():
            ready.wait(timeout=5)
            return _confirm(client, project["id"], candidate_id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: decide(), range(2)))

        assert sorted(response.status_code for response in responses) == [201, 409]
        assert next(
            response.json()["detail"]["code"]
            for response in responses
            if response.status_code == 409
        ) == "character_trait_revision_conflict"
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, candidate_id).review_state == "confirmed"


def test_author_axis_creation_is_project_scoped_immutable_and_exact_duplicates_conflict():
    with TestClient(app) as client:
        first, _ = _project_and_document(client)
        second, _ = _project_and_document(client)
        axis = _create_axis(client, first["id"], definition="  是否主动\n向陌生人搭话  ")
        assert axis["version"] == 1
        assert axis["definition"] == "是否主动 向陌生人搭话"
        assert len(axis["definition_sha256"]) == 64
        assert axis["positive_proposition"] == "角色主动开启交谈"
        assert axis["positive_proposition_authored_at"] is not None
        assert axis["positive_proposition_authored_by_user_id"] is not None
        listed = client.get(f"/api/v1/projects/{first['id']}/character-trait-axes")
        assert listed.status_code == 200, listed.text
        assert listed.json()["items"] == [axis]
        isolated = client.get(f"/api/v1/projects/{second['id']}/character-trait-axes")
        assert isolated.status_code == 200
        assert isolated.json()["items"] == []
        duplicate = client.post(
            f"/api/v1/projects/{first['id']}/character-trait-axes",
            json={
                "trait_type": "core_personality",
                "display_name": "另一个显示名称",
                "definition": "是否主动 向陌生人搭话",
            },
        )
        assert duplicate.status_code == 409, duplicate.text
        assert duplicate.json()["detail"]["code"] == "character_trait_axis_duplicate"
        unsafe = client.post(
            f"/api/v1/projects/{first['id']}/character-trait-axes",
            json={
                "trait_type": "core_personality",
                "display_name": "社交主动性",
                "definition": "https://example.invalid/secret",
            },
        )
        assert unsafe.status_code == 422, unsafe.text
        assert unsafe.json()["detail"]["code"] == "character_trait_axis_text_unsafe"
        with SessionLocal() as db:
            stored = db.get(CharacterTraitAxisRow, axis["id"])
            assert stored.definition == axis["definition"]
            with pytest.raises(IntegrityError):
                db.execute(update(CharacterTraitAxisRow).where(
                    CharacterTraitAxisRow.id == axis["id"]
                ).values(positive_proposition="后改的方向"))
                db.commit()
            db.rollback()


@pytest.mark.parametrize(
    ("trait_type", "comparison_key"),
    (("value", "value:家人"), ("behavior_boundary", "behavior_boundary:家人")),
)
def test_author_scoped_axis_requires_explicit_object_situation_and_stays_unbound(
    trait_type: str, comparison_key: str,
):
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈一直重视家人。"
        )
        run = _completed_run(client, project["id"])
        base = f"/api/v1/projects/{project['id']}/character-trait-axes"
        payload = {
            "trait_type": trait_type,
            "display_name": "家人原则",
            "definition": "是否在家庭危机中优先保护家人",
            "positive_proposition": "林澈在家庭危机中保护家人",
            "comparison_key": comparison_key,
            "applicability_scope": "家庭危机发生时",
        }
        for missing_field in (
            "positive_proposition", "comparison_key", "applicability_scope"
        ):
            response = client.post(
                base, json={key: value for key, value in payload.items()
                            if key != missing_field},
            )
            assert response.status_code == 422, response.text
            assert response.json()["detail"]["code"] == (
                "character_trait_axis_object_scope_required"
            )
        wrong_key = client.post(
            base, json={**payload, "comparison_key": "preference:家人"}
        )
        assert wrong_key.status_code == 422, wrong_key.text
        assert wrong_key.json()["detail"]["code"] == (
            "character_trait_axis_object_scope_invalid"
        )
        created = client.post(base, json=payload)
        assert created.status_code == 201, created.text
        axis = created.json()
        assert axis["trait_type"] == trait_type
        assert axis["comparison_key"] == comparison_key
        assert axis["applicability_scope"] == "家庭危机发生时"
        assert len(axis["applicability_scope_sha256"]) == 64
        assert axis["positive_proposition_authored_at"] is not None
        assert client.get(base).json()["items"] == []
        selected_list = client.get(base, params={"trait_type": trait_type})
        assert selected_list.status_code == 200, selected_list.text
        assert selected_list.json()["items"] == [axis]
        duplicate = client.post(base, json=payload)
        assert duplicate.status_code == 409, duplicate.text
        assert duplicate.json()["detail"]["code"] == "character_trait_axis_duplicate"
        assert duplicate.json()["detail"]["existing_axis_id"] == axis["id"]
        normalized_duplicate = client.post(
            base, json={**payload, "applicability_scope": "\n家庭危机发生时\t"}
        )
        assert normalized_duplicate.status_code == 409, normalized_duplicate.text
        assert normalized_duplicate.json()["detail"]["existing_axis_id"] == axis["id"]
        other_object = client.post(
            base, json={**payload, "comparison_key": f"{trait_type}:陌生人"}
        )
        assert other_object.status_code == 201, other_object.text
        other_scope = client.post(
            base, json={**payload, "applicability_scope": "平常日常时"}
        )
        assert other_scope.status_code == 201, other_scope.text
        assert len({
            axis["id"], other_object.json()["id"], other_scope.json()["id"]
        }) == 3
        selected_list = client.get(base, params={"trait_type": trait_type})
        assert selected_list.status_code == 200, selected_list.text
        assert selected_list.json()["total"] == 3
        assert {item["id"] for item in selected_list.json()["items"]} == {
            axis["id"], other_object.json()["id"], other_scope.json()["id"],
        }
        other_project, _ = _project_and_document(client)
        assert client.get(
            f"/api/v1/projects/{other_project['id']}/character-trait-axes"
        ).json()["items"] == []
        assert client.get(
            f"/api/v1/projects/{other_project['id']}/character-trait-axes/{axis['id']}"
        ).status_code == 404
        candidate_id = _candidate(
            project["id"], run["id"], trait_type=trait_type,
            trait_key="保护家人的原则", comparison_key=comparison_key,
            value="重视家人",
        )
        attempted = client.post(
            _decision_path(project["id"], candidate_id),
            json={
                "decision": "confirm", "expected_revision": 0,
                "approved_axis_id": axis["id"], "expected_axis_version": 1,
                "axis_alignment": "same",
                "expected_axis_positive_proposition_sha256": (
                    axis["positive_proposition_sha256"]
                ),
            },
        )
        assert attempted.status_code == 422, attempted.text
        assert attempted.json()["detail"]["code"] == (
            "character_trait_axis_scope_confirmation_required"
        )
        with SessionLocal() as db:
            candidate = db.get(CharacterTraitCandidateRow, candidate_id)
            assert candidate.review_state == "pending"
            assert candidate.lock_version == 0
            assert candidate.approved_axis_id is None
        unbound = _confirm(client, project["id"], candidate_id)
        assert unbound.status_code == 201, unbound.text
        assert unbound.json()["candidate"]["review_state"] == "confirmed"
        assert unbound.json()["candidate"]["approved_axis_id"] is None


@pytest.mark.parametrize("trait_type", ("value", "behavior_boundary"))
def test_author_scoped_axis_requires_verified_model_source_and_explicit_scope_ack(
    trait_type: str,
):
    content = "林澈在家庭危机中始终把保护家人放在首位。"
    with TestClient(app) as client:
        project, _ = _project_and_document(client, content=content)
        run = _completed_run(client, project["id"])
        base = f"/api/v1/projects/{project['id']}/character-trait-axes"
        axis_response = client.post(base, json={
            "trait_type": trait_type,
            "display_name": "危机时保护家人",
            "definition": "家庭危机中是否优先保护家人",
            "positive_proposition": "林澈在家庭危机中优先保护家人",
            "comparison_key": f"{trait_type}:家人",
            "applicability_scope": "家庭危机发生时",
        })
        assert axis_response.status_code == 201, axis_response.text
        axis = axis_response.json()
        candidate_id = _candidate(
            project["id"], run["id"], trait_type=trait_type,
            trait_key="保护家人的原则", comparison_key=f"{trait_type}:家人",
            value="林澈在家庭危机中始终把保护家人放在首位",
            support_id="L1:A1", model_candidate=True,
        )
        path = _decision_path(project["id"], candidate_id)
        decision = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": axis["id"], "expected_axis_version": 1,
            "axis_alignment": "same",
            "expected_axis_positive_proposition_sha256": (
                axis["positive_proposition_sha256"]
            ),
            "expected_axis_applicability_scope_sha256": (
                axis["applicability_scope_sha256"]
            ),
            "scope_applicability_confirmed": True,
        }
        no_ack = client.post(
            path, json={**decision, "scope_applicability_confirmed": False},
        )
        assert no_ack.status_code == 422, no_ack.text
        assert no_ack.json()["detail"]["code"] == (
            "character_trait_axis_scope_confirmation_required"
        )
        missing_hash = client.post(
            path, json={**decision, "expected_axis_applicability_scope_sha256": None},
        )
        assert missing_hash.status_code == 422, missing_hash.text
        stale_hash = client.post(
            path,
            json={
                **decision,
                "expected_axis_applicability_scope_sha256": "0" * 64,
            },
        )
        assert stale_hash.status_code == 409, stale_hash.text
        assert stale_hash.json()["detail"]["code"] == (
            "character_trait_axis_scope_conflict"
        )
        headers = {"Idempotency-Key": f"scoped-{uuid4().hex}"}
        accepted = client.post(path, json=decision, headers=headers)
        assert accepted.status_code == 201, accepted.text
        body = accepted.json()
        assert body["candidate"]["approved_axis_id"] == axis["id"]
        assert body["candidate"]["axis_alignment"] == "same"
        assert body["candidate"]["axis_polarity"] == "positive"
        replay = client.post(path, json=decision, headers=headers)
        assert replay.status_code == 201, replay.text
        assert replay.json()["deduplicated"] is True
        assert replay.json()["decision_id"] == body["decision_id"]
        assert client.post(
            path, json={**decision, "scope_applicability_confirmed": False},
            headers=headers,
        ).status_code == 422
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            review = db.get(CharacterTraitReviewRow, body["decision_id"])
            assert row.review_state == "confirmed"
            assert row.lock_version == 1
            assert row.approved_axis_id == review.approved_axis_id == axis["id"]
            assert row.axis_positive_proposition_sha256 == (
                review.axis_positive_proposition_sha256
            )
            assert review.axis_positive_proposition_sha256 == (
                axis["positive_proposition_sha256"]
            )
        next_run = _completed_run(client, project["id"])
        with SessionLocal() as db:
            snapshot = db.scalar(select(AnalysisRunCharacterTraitInputRow).where(
                AnalysisRunCharacterTraitInputRow.run_id == next_run["id"],
                AnalysisRunCharacterTraitInputRow.candidate_id == candidate_id,
            ))
            assert snapshot is not None
            assert snapshot.payload_sha256 == payload_sha256(snapshot.payload)
            assert snapshot.payload["approved_axis_comparison_key"] == (
                f"{trait_type}:家人"
            )
            assert snapshot.payload["approved_axis_applicability_scope"] == (
                "家庭危机发生时"
            )
            assert snapshot.payload["approved_axis_applicability_scope_sha256"] == (
                axis["applicability_scope_sha256"]
            )


@pytest.mark.parametrize("trait_type", ("value", "behavior_boundary"))
def test_scoped_axis_rejects_wrong_object_or_unverified_source(trait_type: str):
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈在家庭危机中始终保护家人。"
        )
        run = _completed_run(client, project["id"])
        axis_response = client.post(
            f"/api/v1/projects/{project['id']}/character-trait-axes",
            json={
                "trait_type": trait_type,
                "display_name": "保护家人",
                "definition": "危机时是否保护家人",
                "positive_proposition": "林澈在危机中保护家人",
                "comparison_key": f"{trait_type}:家人",
                "applicability_scope": "家庭危机发生时",
            },
        )
        assert axis_response.status_code == 201, axis_response.text
        axis = axis_response.json()
        decision = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": axis["id"], "expected_axis_version": 1,
            "axis_alignment": "same",
            "expected_axis_positive_proposition_sha256": (
                axis["positive_proposition_sha256"]
            ),
            "expected_axis_applicability_scope_sha256": (
                axis["applicability_scope_sha256"]
            ),
            "scope_applicability_confirmed": True,
        }
        wrong_object = _candidate(
            project["id"], run["id"], trait_type=trait_type,
            trait_key="保护家人的原则", comparison_key=f"{trait_type}:朋友",
            value="林澈在家庭危机中始终保护家人",
            support_id="L1:A1", model_candidate=True,
        )
        mismatch = client.post(
            _decision_path(project["id"], wrong_object), json=decision,
        )
        assert mismatch.status_code == 409, mismatch.text
        assert mismatch.json()["detail"]["code"] == (
            "character_trait_axis_object_mismatch"
        )
        synthetic = _candidate(
            project["id"], run["id"], trait_type=trait_type,
            trait_key="protect_family", comparison_key=f"{trait_type}:家人",
            value="林澈在家庭危机中始终保护家人",
            support_id="L1:A1",
        )
        unverified = client.post(
            _decision_path(project["id"], synthetic), json=decision,
        )
        assert unverified.status_code == 409, unverified.text
        assert unverified.json()["detail"]["code"] == (
            "character_trait_axis_source_unverified"
        )
        with SessionLocal() as db:
            for candidate_id in (wrong_object, synthetic):
                row = db.get(CharacterTraitCandidateRow, candidate_id)
                assert row.review_state == "pending"
                assert row.approved_axis_id is None


def test_same_object_scoped_axes_in_different_situations_stay_distinct():
    content = (
        "林澈在家庭危机中始终保护家人。\n"
        "林澈在平常日子不把家人放在首位。"
    )
    with TestClient(app) as client:
        project, _ = _project_and_document(client, content=content)
        run = _completed_run(client, project["id"])
        base = f"/api/v1/projects/{project['id']}/character-trait-axes"
        axes = []
        for label, scope in (
            ("危机时保护家人", "家庭危机发生时"),
            ("日常优先照顾家人", "平常日子"),
        ):
            response = client.post(base, json={
                "trait_type": "value", "display_name": label,
                "definition": label,
                "positive_proposition": f"林澈{label}",
                "comparison_key": "value:家人",
                "applicability_scope": scope,
            })
            assert response.status_code == 201, response.text
            axes.append(response.json())
        first = _candidate(
            project["id"], run["id"], trait_type="value",
            trait_key="保护家人的原则", comparison_key="value:家人",
            value="林澈在家庭危机中始终保护家人", polarity="positive",
            line_start=1, support_id="L1:A1", model_candidate=True,
        )
        second = _candidate(
            project["id"], run["id"], trait_type="value",
            trait_key="保护家人的原则", comparison_key="value:家人",
            value="林澈在平常日子不把家人放在首位", polarity="negative",
            line_start=2, line_end=2, support_id="L2:A1",
            model_candidate=True,
        )

        def decision(axis: dict) -> dict:
            return {
                "decision": "confirm", "expected_revision": 0,
                "approved_axis_id": axis["id"], "expected_axis_version": 1,
                "axis_alignment": "same",
                "expected_axis_positive_proposition_sha256": (
                    axis["positive_proposition_sha256"]
                ),
                "expected_axis_applicability_scope_sha256": (
                    axis["applicability_scope_sha256"]
                ),
                "scope_applicability_confirmed": True,
            }

        stale_selection = client.post(
            _decision_path(project["id"], second),
            json={
                **decision(axes[1]),
                "expected_axis_applicability_scope_sha256": (
                    axes[0]["applicability_scope_sha256"]
                ),
            },
        )
        assert stale_selection.status_code == 409, stale_selection.text
        assert stale_selection.json()["detail"]["code"] == (
            "character_trait_axis_scope_conflict"
        )
        for candidate_id, axis in ((first, axes[0]), (second, axes[1])):
            accepted = client.post(
                _decision_path(project["id"], candidate_id), json=decision(axis),
            )
            assert accepted.status_code == 201, accepted.text
            assert accepted.json()["candidate"]["approved_axis_id"] == axis["id"]
        assert axes[0]["id"] != axes[1]["id"]


def test_scoped_axis_opposite_raw_polarity_uses_author_proposition_direction():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈在家庭危机中绝不会抛弃家人。"
        )
        run = _completed_run(client, project["id"])
        axis_response = client.post(
            f"/api/v1/projects/{project['id']}/character-trait-axes",
            json={
                "trait_type": "behavior_boundary",
                "display_name": "不抛弃家人",
                "definition": "家庭危机时是否坚守家人",
                "positive_proposition": "林澈在家庭危机中坚守家人",
                "comparison_key": "behavior_boundary:家人",
                "applicability_scope": "家庭危机发生时",
            },
        )
        assert axis_response.status_code == 201, axis_response.text
        axis = axis_response.json()
        candidate_id = _candidate(
            project["id"], run["id"], trait_type="behavior_boundary",
            trait_key="抛弃家人", comparison_key="behavior_boundary:家人",
            value="林澈在家庭危机中绝不会抛弃家人", polarity="negative",
            support_id="L1:A1", model_candidate=True,
        )
        path = _decision_path(project["id"], candidate_id)
        decision = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": axis["id"], "expected_axis_version": 1,
            "axis_alignment": "opposite",
            "expected_axis_positive_proposition_sha256": (
                axis["positive_proposition_sha256"]
            ),
            "expected_axis_applicability_scope_sha256": (
                axis["applicability_scope_sha256"]
            ),
            "scope_applicability_confirmed": True,
        }
        stale_version = client.post(
            path, json={**decision, "expected_axis_version": 2},
        )
        assert stale_version.status_code == 409, stale_version.text
        assert stale_version.json()["detail"]["code"] == (
            "character_trait_axis_version_conflict"
        )
        accepted = client.post(path, json=decision)
        assert accepted.status_code == 201, accepted.text
        assert accepted.json()["candidate"]["polarity"] == "negative"
        assert accepted.json()["candidate"]["axis_polarity"] == "positive"


def test_same_scoped_axis_conflict_cannot_hide_behind_different_model_labels():
    content = (
        "林澈在家庭危机中保护家人。\n"
        "林澈在家庭危机中抛弃家人。"
    )
    with TestClient(app) as client:
        project, _ = _project_and_document(client, content=content)
        run = _completed_run(client, project["id"])
        axis_response = client.post(
            f"/api/v1/projects/{project['id']}/character-trait-axes",
            json={
                "trait_type": "behavior_boundary",
                "display_name": "家人保护边界",
                "definition": "危机中是否守护家人",
                "positive_proposition": "林澈在家庭危机中保护家人",
                "comparison_key": "behavior_boundary:家人",
                "applicability_scope": "家庭危机发生时",
            },
        )
        assert axis_response.status_code == 201, axis_response.text
        axis = axis_response.json()
        first = _candidate(
            project["id"], run["id"], trait_type="behavior_boundary",
            trait_key="守护家人", comparison_key="behavior_boundary:家人",
            value="林澈在家庭危机中保护家人", polarity="positive",
            line_start=1, line_end=1, support_id="L1:A1",
            model_candidate=True,
        )
        second = _candidate(
            project["id"], run["id"], trait_type="behavior_boundary",
            trait_key="抛弃家人", comparison_key="behavior_boundary:家人",
            value="林澈在家庭危机中抛弃家人", polarity="positive",
            line_start=2, line_end=2, support_id="L2:A1",
            model_candidate=True,
        )
        decision = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": axis["id"], "expected_axis_version": 1,
            "expected_axis_positive_proposition_sha256": (
                axis["positive_proposition_sha256"]
            ),
            "expected_axis_applicability_scope_sha256": (
                axis["applicability_scope_sha256"]
            ),
            "scope_applicability_confirmed": True,
        }
        first_result = client.post(
            _decision_path(project["id"], first),
            json={**decision, "axis_alignment": "same"},
        )
        assert first_result.status_code == 201, first_result.text
        second_result = client.post(
            _decision_path(project["id"], second),
            json={**decision, "axis_alignment": "opposite"},
        )
        assert second_result.status_code == 409, second_result.text
        assert second_result.json()["detail"]["code"] == (
            "character_trait_confirmation_conflict"
        )
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, second).review_state == "pending"


@pytest.mark.parametrize("bound_first", (False, True))
@pytest.mark.parametrize("legacy_keyless", (False, True))
def test_exact_scoped_and_unbound_legacy_overlap_requires_explicit_supersession(
    bound_first: bool,
    legacy_keyless: bool,
):
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈在家庭危机中始终保护家人。"
        )
        run = _completed_run(client, project["id"])
        axis_response = client.post(
            f"/api/v1/projects/{project['id']}/character-trait-axes",
            json={
                "trait_type": "value", "display_name": "保护家人",
                "definition": "危机中是否保护家人",
                "positive_proposition": "林澈在危机中保护家人",
                "comparison_key": "value:家人",
                "applicability_scope": "家庭危机发生时",
            },
        )
        assert axis_response.status_code == 201, axis_response.text
        axis = axis_response.json()
        bound_decision = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": axis["id"], "expected_axis_version": 1,
            "axis_alignment": "same",
            "expected_axis_positive_proposition_sha256": (
                axis["positive_proposition_sha256"]
            ),
            "expected_axis_applicability_scope_sha256": (
                axis["applicability_scope_sha256"]
            ),
            "scope_applicability_confirmed": True,
        }

        def make_candidate(*, bound: bool, replaces: str | None = None) -> str:
            return _candidate(
                project["id"], run["id"], trait_type="value",
                trait_key="保护家人的原则",
                comparison_key=(
                    "value:家人" if bound or not legacy_keyless else None
                ),
                value="林澈在家庭危机中始终保护家人",
                support_id="L1:A1" if bound else None,
                model_candidate=bound,
                supersedes_candidate_id=replaces,
            )

        def confirm(candidate_id: str, *, bound: bool):
            return client.post(
                _decision_path(project["id"], candidate_id),
                json=(
                    bound_decision if bound else
                    {"decision": "confirm", "expected_revision": 0}
                ),
            )

        first = make_candidate(bound=bound_first)
        accepted_first = confirm(first, bound=bound_first)
        assert accepted_first.status_code == 201, accepted_first.text
        other = make_candidate(bound=not bound_first)
        overlap = confirm(other, bound=not bound_first)
        assert overlap.status_code == 409, overlap.text
        assert overlap.json()["detail"]["code"] == (
            "character_trait_axis_legacy_overlap"
        )
        linked = make_candidate(bound=not bound_first, replaces=first)
        replacement = confirm(linked, bound=not bound_first)
        assert replacement.status_code == 201, replacement.text
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, first).review_state == "superseded"
            assert db.get(CharacterTraitCandidateRow, other).review_state == "pending"
            assert db.get(CharacterTraitCandidateRow, linked).review_state == "confirmed"


def test_scoped_axis_and_legacy_synonym_cannot_coexist_on_same_object():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈在家庭危机中始终保护家人。"
        )
        run = _completed_run(client, project["id"])
        axis_response = client.post(
            f"/api/v1/projects/{project['id']}/character-trait-axes",
            json={
                "trait_type": "value", "display_name": "家人守护原则",
                "definition": "危机中是否守护家人",
                "positive_proposition": "林澈在危机中守护家人",
                "comparison_key": "value:家人",
                "applicability_scope": "家庭危机发生时",
            },
        )
        assert axis_response.status_code == 201, axis_response.text
        axis = axis_response.json()
        bound_id = _candidate(
            project["id"], run["id"], trait_type="value",
            trait_key="家人守护原则", comparison_key="value:家人",
            value="林澈在家庭危机中始终保护家人",
            support_id="L1:A1", model_candidate=True,
        )
        bound = client.post(
            _decision_path(project["id"], bound_id),
            json={
                "decision": "confirm", "expected_revision": 0,
                "approved_axis_id": axis["id"], "expected_axis_version": 1,
                "axis_alignment": "same",
                "expected_axis_positive_proposition_sha256": (
                    axis["positive_proposition_sha256"]
                ),
                "expected_axis_applicability_scope_sha256": (
                    axis["applicability_scope_sha256"]
                ),
                "scope_applicability_confirmed": True,
            },
        )
        assert bound.status_code == 201, bound.text
        legacy_id = _candidate(
            project["id"], run["id"], trait_type="value",
            trait_key="家庭保护取向", comparison_key="value:家人",
            value="林澈在家庭危机中始终保护家人",
        )
        overlap = _confirm(client, project["id"], legacy_id)
        assert overlap.status_code == 409, overlap.text
        assert overlap.json()["detail"]["code"] == (
            "character_trait_axis_legacy_overlap"
        )
        withdrawn = _withdraw(client, project["id"], bound_id)
        assert withdrawn.status_code == 201, withdrawn.text
        accepted = _confirm(client, project["id"], legacy_id)
        assert accepted.status_code == 201, accepted.text


def test_author_axis_confirmation_binds_atomically_and_same_axis_blocks_different_raw_labels():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        axis = _create_axis(client, project["id"])
        first = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", comparison_key=None,
            value="主动与陌生人交谈", polarity="positive",
        )
        second = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="starts_conversations", comparison_key=None,
            value="回避与陌生人交谈", polarity="negative",
        )
        with SessionLocal() as db:
            original = db.get(CharacterTraitCandidateRow, first)
            original_fields = (
                original.trait_key, original.candidate_fingerprint,
                original.evidence_sha256, original.evidence,
            )
        request = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": axis["id"], "expected_axis_version": 1,
            "axis_alignment": "same",
            "expected_axis_positive_proposition_sha256": axis["positive_proposition_sha256"],
        }
        headers = {"Idempotency-Key": f"approved-axis-{uuid4().hex}"}
        accepted = client.post(
            _decision_path(project["id"], first), json=request, headers=headers,
        )
        assert accepted.status_code == 201, accepted.text
        assert accepted.json()["candidate"]["approved_axis_id"] == axis["id"]
        assert accepted.json()["candidate"]["approved_axis_version"] == 1
        replay = client.post(
            _decision_path(project["id"], first), json=request, headers=headers,
        )
        assert replay.status_code == 201 and replay.json()["deduplicated"] is True
        changed_payload = client.post(
            _decision_path(project["id"], first),
            json={
                **request, "approved_axis_id": None, "expected_axis_version": None,
                "axis_alignment": None,
                "expected_axis_positive_proposition_sha256": None,
            },
            headers=headers,
        )
        assert changed_payload.status_code == 409, changed_payload.text
        assert changed_payload.json()["detail"]["code"] == "idempotency_key_conflict"
        conflict = client.post(_decision_path(project["id"], second), json=request)
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["detail"]["code"] == "character_trait_confirmation_conflict"
        with SessionLocal() as db:
            current = db.get(CharacterTraitCandidateRow, first)
            assert (
                current.trait_key, current.candidate_fingerprint,
                current.evidence_sha256, current.evidence,
            ) == original_fields
            assert current.approved_axis_id == axis["id"]
            assert current.approved_axis_version == 1
            pending = db.get(CharacterTraitCandidateRow, second)
            assert pending.review_state == "pending"
            assert pending.approved_axis_id is None
            review = db.get(CharacterTraitReviewRow, accepted.json()["decision_id"])
            assert review.approved_axis_id == axis["id"]
            assert review.approved_axis_version == 1


def test_axis_direction_is_explicit_and_opposite_raw_labels_can_share_one_axis_direction():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        axis = _create_axis(client, project["id"])
        first = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="avoids_social_initiative", value="避免主动交谈",
            polarity="positive",
        )
        second = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", value="不主动交谈",
            polarity="negative",
        )
        path = _decision_path(project["id"], first)
        base = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": axis["id"], "expected_axis_version": 1,
            "expected_axis_positive_proposition_sha256": (
                axis["positive_proposition_sha256"]
            ),
        }
        assert client.post(path, json=base).json()["detail"]["code"] == (
            "character_trait_axis_alignment_required"
        )
        uncertain = client.post(path, json={**base, "axis_alignment": "uncertain"})
        assert uncertain.status_code == 422
        stale = client.post(path, json={
            **base, "axis_alignment": "opposite",
            "expected_axis_positive_proposition_sha256": "0" * 64,
        })
        assert stale.status_code == 409
        accepted = client.post(path, json={**base, "axis_alignment": "opposite"})
        assert accepted.status_code == 201, accepted.text
        assert accepted.json()["candidate"]["polarity"] == "positive"
        assert accepted.json()["candidate"]["axis_polarity"] == "negative"
        similarly_directed = client.post(
            _decision_path(project["id"], second),
            json={**base, "axis_alignment": "same"},
        )
        assert similarly_directed.status_code == 201, similarly_directed.text
        assert similarly_directed.json()["candidate"]["polarity"] == "negative"
        assert similarly_directed.json()["candidate"]["axis_polarity"] == "negative"


def test_legacy_axis_can_be_authored_once_then_aligned_after_source_retirement():
    with TestClient(app) as client:
        project, document = _project_and_document(client)
        run = _completed_run(client, project["id"])
        draft_axis = client.post(
            f"/api/v1/projects/{project['id']}/character-trait-axes",
            json={
                "display_name": "旧轴", "definition": "是否主动交谈",
                "trait_type": "core_personality",
            },
        )
        assert draft_axis.status_code == 201, draft_axis.text
        axis = draft_axis.json()
        candidate_id = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", value="主动交谈", polarity="positive",
        )
        missing_mapping = client.post(
            _decision_path(project["id"], candidate_id),
            json={
                "decision": "confirm", "expected_revision": 0,
                "approved_axis_id": axis["id"], "expected_axis_version": 1,
                "axis_alignment": "same",
                "expected_axis_positive_proposition_sha256": "0" * 64,
            },
        )
        assert missing_mapping.status_code == 409
        assert missing_mapping.json()["detail"]["code"] == (
            "character_trait_axis_proposition_required"
        )
        proposition_url = (
            f"/api/v1/projects/{project['id']}/character-trait-axes/{axis['id']}"
            "/positive-proposition"
        )
        authored = client.post(proposition_url, json={
            "positive_proposition": "  角色主动\n开启交谈  ",
            "expected_axis_version": 1,
        })
        assert authored.status_code == 200, authored.text
        assert authored.json()["positive_proposition"] == "角色主动 开启交谈"
        assert authored.json()["positive_proposition_authored_at"] is not None
        assert authored.json()["positive_proposition_authored_by_user_id"] is not None
        assert client.post(proposition_url, json={
            "positive_proposition": "  角色主动\n开启交谈  ",
            "expected_axis_version": 1,
        }).status_code == 200
        changed = client.post(proposition_url, json={
            "positive_proposition": "角色不会交谈", "expected_axis_version": 1,
        })
        assert changed.status_code == 409
        exact = client.get(
            f"/api/v1/projects/{project['id']}/character-trait-axes/{axis['id']}"
        )
        assert exact.status_code == 200
        assert exact.json()["positive_proposition_sha256"] == (
            authored.json()["positive_proposition_sha256"]
        )
        # Construct a genuine pre-0018 shape: the original confirmation has
        # an axis binding but no direction mapping; never rewrite its review.
        assert _confirm(client, project["id"], candidate_id).status_code == 201
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            review = db.scalar(select(CharacterTraitReviewRow).where(
                CharacterTraitReviewRow.candidate_id == candidate_id
            ))
            row.approved_axis_id = axis["id"]
            row.approved_axis_version = 1
            review.approved_axis_id = axis["id"]
            review.approved_axis_version = 1
            db.commit()
            assert len(verified_character_trait_review_chain(db, row)) == 1
        retirement = client.post(
            f"/api/v1/projects/{project['id']}/documents/{document['id']}"
            "/narrative-context/revisions",
            json={
                "expected_revision": 1,
                "resolution_state": "confirmed",
                "publication_status": "retired",
            },
        )
        assert retirement.status_code == 201, retirement.text
        alignment_url = _candidate_path(project["id"], candidate_id) + "/alignment"
        request = {
            "expected_revision": 1, "expected_axis_version": 1,
            "expected_axis_positive_proposition_sha256": (
                authored.json()["positive_proposition_sha256"]
            ),
            "axis_alignment": "opposite", "comment": "作者核对旧轴",
        }
        headers = {"Idempotency-Key": f"align-{uuid4().hex}"}
        aligned = client.post(alignment_url, json=request, headers=headers)
        assert aligned.status_code == 201, aligned.text
        assert aligned.json()["candidate"]["polarity"] == "positive"
        assert aligned.json()["candidate"]["axis_polarity"] == "negative"
        assert aligned.json()["profile_revision"] == 2
        replay = client.post(alignment_url, json=request, headers=headers)
        assert replay.status_code == 201 and replay.json()["deduplicated"] is True
        stale = client.post(alignment_url, json=request)
        assert stale.status_code == 409
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            reviews = verified_character_trait_review_chain(db, row)
            assert [item.decision for item in reviews] == ["confirm", "align"]
            assert reviews[0].axis_alignment is None
            assert reviews[1].axis_alignment == "opposite"
        withdrawn = _withdraw(client, project["id"], candidate_id,
                              expected_revision=2)
        assert withdrawn.status_code == 201, withdrawn.text
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            assert [item.decision for item in verified_character_trait_review_chain(db, row)] == [
                "confirm", "align", "withdraw"
            ]


def test_explicit_replacement_can_retire_legacy_unverified_axis_without_forced_alignment():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        axis = _create_axis(client, project["id"])
        original_id = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", value="主动交谈", polarity="positive",
        )
        assert _confirm(client, project["id"], original_id).status_code == 201
        with SessionLocal() as db:
            old = db.get(CharacterTraitCandidateRow, original_id)
            confirmation = db.scalar(select(CharacterTraitReviewRow).where(
                CharacterTraitReviewRow.candidate_id == original_id
            ))
            old.approved_axis_id = axis["id"]
            old.approved_axis_version = 1
            confirmation.approved_axis_id = axis["id"]
            confirmation.approved_axis_version = 1
            db.commit()
        replacement_id = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", value="避免交谈", polarity="negative",
            supersedes_candidate_id=original_id,
        )
        accepted = client.post(
            _decision_path(project["id"], replacement_id),
            json={
                "decision": "confirm", "expected_revision": 0,
                "approved_axis_id": axis["id"], "expected_axis_version": 1,
                "axis_alignment": "same",
                "expected_axis_positive_proposition_sha256": (
                    axis["positive_proposition_sha256"]
                ),
            },
        )
        assert accepted.status_code == 201, accepted.text
        with SessionLocal() as db:
            old = db.get(CharacterTraitCandidateRow, original_id)
            new = db.get(CharacterTraitCandidateRow, replacement_id)
            assert old.review_state == "superseded"
            assert old.axis_alignment is None
            assert [item.decision for item in verified_character_trait_review_chain(db, old)] == [
                "confirm", "supersede"
            ]
            assert new.review_state == "confirmed"
            assert new.axis_alignment == "same"


def test_author_axis_rejects_cross_project_wrong_type_version_and_stale_source():
    with TestClient(app) as client:
        first, document = _project_and_document(client)
        second, _ = _project_and_document(client)
        run = _completed_run(client, first["id"])
        other_axis = _create_axis(client, second["id"])
        candidate_id = _candidate(
            first["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", comparison_key=None,
        )
        request = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": other_axis["id"], "expected_axis_version": 1,
            "axis_alignment": "same",
            "expected_axis_positive_proposition_sha256": (
                other_axis["positive_proposition_sha256"]
            ),
        }
        foreign = client.post(_decision_path(first["id"], candidate_id), json=request)
        assert foreign.status_code == 404, foreign.text
        assert foreign.json()["detail"]["code"] == "character_trait_axis_not_found"
        with SessionLocal() as db:
            with pytest.raises(IntegrityError):
                db.execute(
                    update(CharacterTraitCandidateRow)
                    .where(CharacterTraitCandidateRow.id == candidate_id)
                    .values(
                        approved_axis_id=other_axis["id"],
                        approved_axis_version=1,
                    )
                )
                db.commit()
            db.rollback()
        local_axis = _create_axis(client, first["id"])
        wrong_version = client.post(
            _decision_path(first["id"], candidate_id),
            json={
                **request, "approved_axis_id": local_axis["id"],
                "expected_axis_version": 2,
                "expected_axis_positive_proposition_sha256": (
                    local_axis["positive_proposition_sha256"]
                ),
            },
        )
        assert wrong_version.status_code == 409, wrong_version.text
        assert wrong_version.json()["detail"]["code"] == "character_trait_axis_version_conflict"
        preference = _candidate(
            first["id"], run["id"], trait_type="preference",
            trait_key="food_preference", comparison_key="preference:蜜瓜",
        )
        wrong_type = client.post(
            _decision_path(first["id"], preference),
            json={
                **request, "approved_axis_id": local_axis["id"],
                "expected_axis_positive_proposition_sha256": (
                    local_axis["positive_proposition_sha256"]
                ),
            },
        )
        assert wrong_type.status_code == 422, wrong_type.text
        assert wrong_type.json()["detail"]["code"] == "character_trait_axis_dimension_mismatch"
        rejected_with_axis = client.post(
            _decision_path(first["id"], candidate_id),
            json={**request, "decision": "reject", "approved_axis_id": local_axis["id"]},
        )
        assert rejected_with_axis.status_code == 422
        replaced = client.post(
            f"/api/v1/projects/{first['id']}/documents/text",
            json={
                "name": "character.md", "content": "林澈现在更常与陌生人交谈。",
                "replace_document_id": document["id"],
            },
        )
        assert replaced.status_code == 201, replaced.text
        stale = client.post(
            _decision_path(first["id"], candidate_id),
            json={
                **request, "approved_axis_id": local_axis["id"],
                "expected_axis_positive_proposition_sha256": (
                    local_axis["positive_proposition_sha256"]
                ),
            },
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "character_trait_candidate_stale"
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            assert row.review_state == "pending" and row.approved_axis_id is None


def test_author_axis_workspace_and_csrf_are_required_in_account_mode():
    with patch.multiple(
        settings,
        auth_mode="required",
        auth_secret_key="axis-api-test-secret-key-32-bytes",
        auth_cookie_secure=False,
        auth_cookie_samesite="lax",
    ), TestClient(app) as owner, TestClient(app) as outsider:
        registered_owner = owner.post(
            "/api/v1/auth/register",
            json={
                "email": f"axis-owner-{uuid4().hex}@example.com",
                "password": "correct horse battery staple",
                "display_name": "Owner",
            },
        )
        registered_other = outsider.post(
            "/api/v1/auth/register",
            json={
                "email": f"axis-other-{uuid4().hex}@example.com",
                "password": "correct horse battery staple",
                "display_name": "Other",
            },
        )
        assert registered_owner.status_code == 201, registered_owner.text
        assert registered_other.status_code == 201, registered_other.text
        owner_headers = {"X-CSRF-Token": registered_owner.headers["X-CSRF-Token"]}
        other_headers = {"X-CSRF-Token": registered_other.headers["X-CSRF-Token"]}
        project, _ = _project_and_document(owner, headers=owner_headers)
        axis_url = f"/api/v1/projects/{project['id']}/character-trait-axes"
        body = {
            "trait_type": "core_personality", "display_name": "社交主动性",
            "definition": "面对陌生人时是否主动交谈",
        }
        without_csrf = owner.post(axis_url, json=body)
        assert without_csrf.status_code == 403, without_csrf.text
        assert outsider.get(axis_url).status_code == 404
        assert outsider.post(axis_url, json=body, headers=other_headers).status_code == 404
        axis = _create_axis(owner, project["id"], headers=owner_headers)
        scoped_body = {
            "trait_type": "value", "display_name": "家人原则",
            "definition": "家庭危机时保护家人",
            "positive_proposition": "林澈保护家人",
            "comparison_key": "value:家人",
            "applicability_scope": "家庭危机发生时",
        }
        assert owner.post(axis_url, json=scoped_body).status_code == 403
        assert outsider.post(
            axis_url, json=scoped_body, headers=other_headers
        ).status_code == 404
        scoped = owner.post(
            axis_url, json=scoped_body, headers=owner_headers
        )
        assert scoped.status_code == 201, scoped.text
        assert outsider.get(
            f"{axis_url}/{scoped.json()['id']}"
        ).status_code == 404
        run = _completed_run(owner, project["id"], headers=owner_headers)
        candidate_id = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", comparison_key=None,
        )
        decision = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": axis["id"], "expected_axis_version": 1,
            "axis_alignment": "same",
            "expected_axis_positive_proposition_sha256": axis["positive_proposition_sha256"],
        }
        no_csrf_decision = owner.post(
            _decision_path(project["id"], candidate_id), json=decision,
        )
        assert no_csrf_decision.status_code == 403
        foreign_decision = outsider.post(
            _decision_path(project["id"], candidate_id), json=decision,
            headers=other_headers,
        )
        assert foreign_decision.status_code == 404
        own_decision = owner.post(
            _decision_path(project["id"], candidate_id), json=decision,
            headers=owner_headers,
        )
        assert own_decision.status_code == 201, own_decision.text


def test_concurrent_author_axis_confirmation_commits_one_binding():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        axis = _create_axis(client, project["id"])
        candidate_id = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", comparison_key=None,
        )
        body = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": axis["id"], "expected_axis_version": 1,
            "axis_alignment": "same",
            "expected_axis_positive_proposition_sha256": axis["positive_proposition_sha256"],
        }
        ready = Barrier(2)

        def decide():
            ready.wait(timeout=5)
            return client.post(_decision_path(project["id"], candidate_id), json=body)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: decide(), range(2)))
        assert sorted(response.status_code for response in responses) == [201, 409]
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            assert row.review_state == "confirmed"
            assert row.approved_axis_id == axis["id"]
            reviews = list(
                db.scalars(
                    select(CharacterTraitReviewRow).where(
                        CharacterTraitReviewRow.candidate_id == candidate_id,
                        CharacterTraitReviewRow.decision == "confirm",
                    )
                )
            )
            assert len(reviews) == 1 and reviews[0].approved_axis_id == axis["id"]


def test_candidate_detail_uses_only_verified_frozen_line_and_context_metadata():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(project["id"], run["id"])
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            frozen = db.get(AnalysisRunInputRow, row.evidence[0]["input_id"])
            context = db.get(AnalysisRunInputNarrativeContextRow, frozen.id)
            assert context is not None
            expected = context.payload
        detail = client.get(_candidate_path(project["id"], candidate_id))
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["source_verified"] is True
        assert body["reviewable"] is True
        evidence = body["evidence"][0]
        assert evidence["source_verified"] is True
        assert evidence["context_verified"] is True
        assert evidence["text"] == frozen.content.splitlines()[0]
        assert evidence["document_version"] == frozen.document_version
        assert evidence["document_role"] == expected["legacy_document_role"]
        assert evidence["publication_status"] == expected["publication_status"]
        assert evidence["authority_level"] == expected["authority_tier"]
        assert evidence["story_scope"] == expected["scope"]

        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            row.evidence = [{**row.evidence[0], "document_role": "canon",
                             "publication_status": "published", "authority_level": "core_canon"}]
            row.evidence_sha256 = payload_sha256(row.evidence)
            db.commit()
        whitelisted = client.get(_candidate_path(project["id"], candidate_id))
        assert whitelisted.status_code == 200
        assert whitelisted.json()["evidence"][0]["document_role"] == expected["legacy_document_role"]
        assert whitelisted.json()["evidence"][0]["authority_level"] == expected["authority_tier"]

        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            row.evidence = [{**row.evidence[0], "text": "伪造的原文", "document_role": "canon",
                             "publication_status": "published", "story_scope": {"fake": True}}]
            db.commit()
        invalid = client.get(_candidate_path(project["id"], candidate_id))
        assert invalid.status_code == 200
        body = invalid.json()
        assert body["source_verified"] is False
        assert body["reviewable"] is False
        assert body["evidence"][0]["source_verified"] is False
        assert "document_role" not in body["evidence"][0]
        assert "publication_status" not in body["evidence"][0]
        assert "story_scope" not in body["evidence"][0]
        assert client.get(_neighbor_path(project["id"], candidate_id)).status_code == 409
        denied = client.post(
            _decision_path(project["id"], candidate_id),
            json={"decision": "confirm", "expected_revision": 0},
        )
        assert denied.status_code == 409


def test_candidate_evidence_metadata_fails_closed_when_frozen_context_hash_invalid():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(project["id"], run["id"])
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            context = db.get(AnalysisRunInputNarrativeContextRow, row.evidence[0]["input_id"])
            context.payload = {**context.payload, "legacy_document_role": "canon"}
            db.commit()
        detail = client.get(_candidate_path(project["id"], candidate_id))
        assert detail.status_code == 200
        evidence = detail.json()["evidence"][0]
        assert evidence["source_verified"] is True
        assert evidence["context_verified"] is False
        assert "document_role" not in evidence
        assert "story_scope" not in evidence
        assert detail.json()["reviewable"] is False
        neighbors = client.get(_neighbor_path(project["id"], candidate_id))
        assert neighbors.status_code == 200
        assert neighbors.json()["source_groups"][0]["context_verified"] is False
        assert "story_scope" not in neighbors.json()["source_groups"][0]


def test_source_neighbors_page_across_candidate_queue_without_mixing_runs_or_lines():
    with TestClient(app) as client:
        project, document = _project_and_document(
            client, content="林澈喜欢蜜瓜。\n林澈喜欢葡萄。"
        )
        second_document = client.post(
            f"/api/v1/projects/{project['id']}/documents/text",
            json={"name": "other.md", "content": "林澈喜欢蜜瓜。", "document_role": "chapter"},
        )
        assert second_document.status_code == 201
        run = _completed_run(client, project["id"])
        selected = _candidate(project["id"], run["id"], trait_key="选中", value="选中")
        sibling_ids = [
            _candidate(project["id"], run["id"], trait_key=f"同源-{index}", value=f"取值-{index}")
            for index in range(25)
        ]
        other_line = _candidate(project["id"], run["id"], trait_key="第二行", line_start=2, line_end=2)
        other_input = _candidate(
            project["id"], run["id"], trait_key="另一文档", document_id=second_document.json()["id"]
        )
        other_character = _candidate(
            project["id"], run["id"], trait_key="其他角色", character_key="另一个角色"
        )
        other_run = _completed_run(client, project["id"])
        later = _candidate(project["id"], other_run["id"], trait_key="另一次运行")
        first = client.get(_neighbor_path(project["id"], selected), params={"limit": 10, "offset": 0})
        second = client.get(_neighbor_path(project["id"], selected), params={"limit": 10, "offset": 10})
        third = client.get(_neighbor_path(project["id"], selected), params={"limit": 10, "offset": 20})
        assert all(response.status_code == 200 for response in (first, second, third))
        pages = [response.json() for response in (first, second, third)]
        assert [len(page["items"]) for page in pages] == [10, 10, 5]
        assert [page["has_more"] for page in pages] == [True, True, False]
        assert all(page["total"] == 25 for page in pages)
        assert pages[0]["source_groups"][0]["total"] == 25
        seen = {item["id"] for page in pages for item in page["items"]}
        assert seen == set(sibling_ids)
        assert not seen.intersection({selected, other_line, other_input, other_character, later})
        assert all(
            item["shared_evidence"][0]["document_id"] == document["id"]
            for page in pages for item in page["items"]
        )
        assert "text" not in pages[0]["items"][0]["shared_evidence"][0]
        empty = client.get(_neighbor_path(project["id"], selected), params={"offset": 99})
        assert empty.status_code == 200 and empty.json()["items"] == []
        assert empty.json()["has_more"] is False
        for params in ({"limit": 0}, {"limit": 51}, {"offset": -1}):
            assert client.get(_neighbor_path(project["id"], selected), params=params).status_code == 422


def test_source_neighbor_groups_keep_each_independent_evidence_line_separate():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈喜欢蜜瓜。\n林澈害怕烟火。"
        )
        run = _completed_run(client, project["id"])
        selected = _candidate(project["id"], run["id"], trait_key="多来源")
        line_one = _candidate(project["id"], run["id"], trait_key="第一行")
        line_two = _candidate(project["id"], run["id"], trait_key="第二行", line_start=2, line_end=2)
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, selected)
            first = row.evidence[0]
            row.evidence = [first, {**first, "line_start": 2, "line_end": 2, "text": "林澈害怕烟火。"}]
            row.evidence_sha256 = payload_sha256(row.evidence)
            db.commit()
        response = client.get(_neighbor_path(project["id"], selected))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == 2
        groups = {group["line_start"]: group for group in body["source_groups"]}
        assert groups[1]["total"] == groups[2]["total"] == 1
        shared = {item["id"]: item["shared_evidence"] for item in body["items"]}
        assert [item["line_start"] for item in shared[line_one]] == [1]
        assert [item["line_start"] for item in shared[line_two]] == [2]


def test_source_neighbor_workspace_isolation_and_bounded_scan():
    with patch.multiple(
        settings, auth_mode="required", auth_secret_key="neighbor-api-test-secret-key-32-bytes",
        auth_cookie_secure=False, auth_cookie_samesite="lax",
    ), TestClient(app) as owner, TestClient(app) as outsider:
        owner_auth = owner.post(
            "/api/v1/auth/register",
            json={"email": f"neighbor-owner-{uuid4().hex}@example.com", "password": "correct horse battery staple", "display_name": "Owner"},
        )
        other_auth = outsider.post(
            "/api/v1/auth/register",
            json={"email": f"neighbor-other-{uuid4().hex}@example.com", "password": "correct horse battery staple", "display_name": "Other"},
        )
        assert owner_auth.status_code == other_auth.status_code == 201
        headers = {"X-CSRF-Token": owner_auth.headers["X-CSRF-Token"]}
        project, _ = _project_and_document(owner, headers=headers)
        run = _completed_run(owner, project["id"], headers=headers)
        selected = _candidate(project["id"], run["id"], trait_key="选中")
        assert outsider.get(_neighbor_path(project["id"], selected)).status_code == 404
        assert owner.get(_neighbor_path(project["id"], selected)).status_code == 200
        _candidate(project["id"], run["id"], trait_key="邻项一")
        _candidate(project["id"], run["id"], trait_key="邻项二")
        with patch("app.main.MAX_CANDIDATES_PER_SOURCE_RUN", 2):
            capped = owner.get(_neighbor_path(project["id"], selected))
        assert capped.status_code == 409
        assert capped.json()["detail"]["code"] == "character_trait_source_neighbor_limit"


def test_new_and_legacy_trimmed_evidence_are_distinguished_without_mutating_history():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="  林澈一直喜欢蜜瓜。  "
        )
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(project["id"], run["id"])
        detail_path = _candidate_path(project["id"], candidate_id)
        current = client.get(detail_path)
        assert current.status_code == 200
        evidence = current.json()["evidence"][0]
        assert evidence["source_verified"] is True
        assert evidence["source_text_exact"] is True
        assert evidence["text"] == "  林澈一直喜欢蜜瓜。  "
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            row.evidence = [{**row.evidence[0], "text": "林澈一直喜欢蜜瓜。"}]
            row.evidence_sha256 = payload_sha256(row.evidence)
            db.commit()
        legacy = client.get(detail_path)
        assert legacy.status_code == 200
        assert legacy.json()["source_verified"] is True
        assert legacy.json()["reviewable"] is True
        evidence = legacy.json()["evidence"][0]
        assert evidence["source_verified"] is True
        assert evidence["source_text_exact"] is False
        assert evidence["text"] == "  林澈一直喜欢蜜瓜。  "
        accepted = client.post(
            _decision_path(project["id"], candidate_id),
            json={"decision": "confirm", "expected_revision": 0},
        )
        assert accepted.status_code == 201, accepted.text
        after = client.get(detail_path)
        assert after.status_code == 200
        assert after.json()["status"] == "confirmed"
        assert after.json()["evidence"][0]["source_text_exact"] is False


def test_reviewed_same_line_targets_are_separate_reviewable_candidates():
    line = "林澈喜欢蜜瓜。林澈喜欢葡萄。"
    with TestClient(app) as client:
        project, _ = _project_and_document(client, content=line)
        run = _completed_run(client, project["id"])
        first = _candidate(
            project["id"], run["id"], value="偏爱水果",
            support_id="L1:A1",
        )
        second = _candidate(
            project["id"], run["id"], value="偏爱水果",
            support_id="L1:A2",
        )
        assert first != second
        with SessionLocal() as db:
            left = db.get(CharacterTraitCandidateRow, first)
            right = db.get(CharacterTraitCandidateRow, second)
            assert left.candidate_fingerprint != right.candidate_fingerprint
            assert left.evidence == right.evidence
            assert left.evidence_sha256 == right.evidence_sha256
            assert left.support_binding_mode == right.support_binding_mode == "required_v1"
            assert left.support_bindings_v1["bindings"][0]["support_id"] == "L1:A1"
            assert right.support_bindings_v1["bindings"][0]["support_id"] == "L1:A2"
        for candidate_id, target_id in ((first, "L1:A1"), (second, "L1:A2")):
            detail = client.get(_candidate_path(project["id"], candidate_id))
            assert detail.status_code == 200, detail.text
            body = detail.json()
            assert body["reviewable"] is True
            assert body["support_bindings_status"] == "verified"
            assert body["support_bindings_v1"]["bindings"][0]["support_id"] == target_id
            assert body["evidence"][0]["text"] == line
        confirmed = _confirm(client, project["id"], first)
        assert confirmed.status_code == 201, confirmed.text
        pending = client.get(_candidate_path(project["id"], second)).json()
        assert pending["review_state"] == "pending"
        assert pending["reviewable"] is True


def test_new_support_binding_corruption_blocks_review_but_legacy_null_does_not():
    line = "林澈喜欢蜜瓜。林澈喜欢葡萄。"
    with TestClient(app) as client:
        project, _ = _project_and_document(client, content=line)
        run = _completed_run(client, project["id"])
        reviewed = _candidate(
            project["id"], run["id"], value="偏爱水果",
            support_id="L1:A2",
        )
        legacy = _candidate(
            project["id"], run["id"], value="旧版整行候选",
        )
        with SessionLocal() as db:
            assert db.get(CharacterTraitCandidateRow, legacy).support_binding_mode == "legacy_v1"
            row = db.get(CharacterTraitCandidateRow, reviewed)
            damaged = deepcopy(row.support_bindings_v1)
            damaged["bindings"][0]["target"]["start_offset"] = 0
            row.support_bindings_v1 = damaged
            row.support_bindings_sha256 = support_bindings_sha256(damaged)
            db.commit()
        detail = client.get(_candidate_path(project["id"], reviewed))
        assert detail.status_code == 200
        body = detail.json()
        assert body["support_bindings_status"] == "invalid"
        assert body["support_bindings_v1"] is None
        assert body["reviewable"] is False
        denied = _confirm(client, project["id"], reviewed)
        assert denied.status_code == 409
        assert denied.json()["detail"]["code"] == "character_trait_support_binding_invalid"
        old = client.get(_candidate_path(project["id"], legacy)).json()
        assert old["support_bindings_status"] == "legacy"
        assert old["reviewable"] is True
        assert _confirm(client, project["id"], legacy).status_code == 201


@pytest.mark.parametrize("erase_marker", (False, True))
def test_required_binding_cannot_fall_back_to_legacy_when_values_disappear(
    erase_marker: bool,
):
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈喜欢蜜瓜。林澈喜欢葡萄。"
        )
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(
            project["id"], run["id"], support_id="L1:A2"
        )
        # Simulate a corrupted store despite the fresh-schema CHECK. The API
        # must also fail closed for older SQLite migrations lacking that CHECK.
        with SessionLocal() as db:
            connection = db.connection()
            connection.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
            try:
                db.execute(
                    update(CharacterTraitCandidateRow)
                    .where(CharacterTraitCandidateRow.id == candidate_id)
                    .values(
                        support_bindings_v1=None,
                        support_bindings_sha256=None,
                        **({"support_binding_mode": None} if erase_marker else {}),
                    )
                )
                db.commit()
            finally:
                db.execute(text("PRAGMA ignore_check_constraints=OFF"))
                db.commit()
        detail = client.get(_candidate_path(project["id"], candidate_id))
        assert detail.status_code == 200
        assert detail.json()["support_bindings_status"] == "invalid"
        assert detail.json()["reviewable"] is False
        denied = _confirm(client, project["id"], candidate_id)
        assert denied.status_code == 409
        assert denied.json()["detail"]["code"] == "character_trait_support_binding_invalid"


@pytest.mark.parametrize("erase_all_columns", (False, True))
def test_damaged_reviewed_binding_blocks_idempotent_confirmation_replay(
    erase_all_columns: bool,
):
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈喜欢蜜瓜。林澈喜欢葡萄。"
        )
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(project["id"], run["id"], support_id="L1:A2")
        headers = {"Idempotency-Key": "reviewed-support-replay"}
        first = _confirm(client, project["id"], candidate_id, headers=headers)
        assert first.status_code == 201, first.text
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            if erase_all_columns:
                connection = db.connection()
                connection.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
                try:
                    db.execute(
                        update(CharacterTraitCandidateRow)
                        .where(CharacterTraitCandidateRow.id == candidate_id)
                        .values(
                            support_binding_mode=None,
                            support_bindings_v1=None,
                            support_bindings_sha256=None,
                        )
                    )
                    db.commit()
                finally:
                    db.execute(text("PRAGMA ignore_check_constraints=OFF"))
                    db.commit()
            else:
                damaged = deepcopy(row.support_bindings_v1)
                damaged["bindings"][0]["target"]["start_offset"] = 0
                row.support_bindings_v1 = damaged
                row.support_bindings_sha256 = support_bindings_sha256(damaged)
                db.commit()
        replay = _confirm(client, project["id"], candidate_id, headers=headers)
        assert replay.status_code == 409
        assert replay.json()["detail"]["code"] == "character_trait_support_binding_invalid"
        with SessionLocal() as db:
            reviews = list(db.scalars(select(CharacterTraitReviewRow).where(
                CharacterTraitReviewRow.candidate_id == candidate_id
            )).all())
            assert len(reviews) == 1


def test_legacy_candidate_idempotent_replay_keeps_old_source_semantics():
    with TestClient(app) as client:
        project, document = _project_and_document(client)
        run = _completed_run(client, project["id"])
        legacy_id = _candidate(project["id"], run["id"])
        headers = {"Idempotency-Key": "legacy-support-replay"}
        first = _confirm(client, project["id"], legacy_id, headers=headers)
        assert first.status_code == 201, first.text
        replaced = client.post(
            f"/api/v1/projects/{project['id']}/documents/text",
            json={
                "name": "character.md",
                "content": "林澈现在喜欢葡萄。",
                "replace_document_id": document["id"],
            },
        )
        assert replaced.status_code == 201, replaced.text
        replay = _confirm(client, project["id"], legacy_id, headers=headers)
        assert replay.status_code == 201, replay.text
        assert replay.json()["deduplicated"] is True


def test_valid_neighbor_target_payload_cannot_replace_candidate_identity():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈喜欢蜜瓜。林澈喜欢葡萄。"
        )
        run = _completed_run(client, project["id"])
        first = _candidate(project["id"], run["id"], support_id="L1:A1")
        neighbor = _candidate(project["id"], run["id"], support_id="L1:A2")
        with SessionLocal() as db:
            left = db.get(CharacterTraitCandidateRow, first)
            right = db.get(CharacterTraitCandidateRow, neighbor)
            left.support_bindings_v1 = deepcopy(right.support_bindings_v1)
            left.support_bindings_sha256 = support_bindings_sha256(left.support_bindings_v1)
            db.commit()
        detail = client.get(_candidate_path(project["id"], first))
        assert detail.status_code == 200
        assert detail.json()["support_bindings_status"] == "invalid"
        assert detail.json()["reviewable"] is False
        denied = _confirm(client, project["id"], first)
        assert denied.status_code == 409
        assert denied.json()["detail"]["code"] == "character_trait_support_binding_invalid"
        sound = client.get(_candidate_path(project["id"], neighbor))
        assert sound.status_code == 200
        assert sound.json()["support_bindings_status"] == "verified"


def test_valid_alternate_anchor_for_same_target_cannot_replace_review_chain():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈很谨慎。他先观察。然后才行动。"
        )
        run = _completed_run(client, project["id"])
        first = _candidate(
            project["id"], run["id"], support_id="L1:A3",
            actor_anchor_id="L1:A1", scope_relation="same_actor_continuation",
        )
        alternate = _candidate(
            project["id"], run["id"], support_id="L1:A3",
            actor_anchor_id="L1:A2", scope_relation="same_actor_continuation",
        )
        assert first != alternate
        with SessionLocal() as db:
            left = db.get(CharacterTraitCandidateRow, first)
            right = db.get(CharacterTraitCandidateRow, alternate)
            assert left.candidate_fingerprint != right.candidate_fingerprint
            left.support_bindings_v1 = deepcopy(right.support_bindings_v1)
            left.support_bindings_sha256 = support_bindings_sha256(left.support_bindings_v1)
            db.commit()
        body = client.get(_candidate_path(project["id"], first)).json()
        assert body["support_bindings_status"] == "invalid"
        assert body["reviewable"] is False
        denied = _confirm(client, project["id"], first)
        assert denied.status_code == 409
        assert denied.json()["detail"]["code"] == "character_trait_support_binding_invalid"


def test_required_binding_database_check_rejects_missing_digest():
    # Fresh schema (and PostgreSQL migration) install this CHECK. SQLite
    # upgraded in place retains older checks instead; API validation covers it.
    check = next(
        item for item in Base.metadata.tables["character_trait_candidates"].constraints
        if getattr(item, "name", None)
        == "ck_character_trait_candidate_support_bindings_pair"
    )
    engine = create_engine("sqlite:///:memory:")
    table = Table(
        "support_check", MetaData(),
        Column("support_binding_mode", String(24)),
        Column("support_bindings_v1", JSON(none_as_null=True)),
        Column("support_bindings_sha256", String(64)),
        CheckConstraint(str(check.sqltext), name=check.name),
    )
    table.create(engine)
    try:
        with engine.begin() as connection:
            connection.execute(table.insert().values(
                support_binding_mode="required_v1",
                support_bindings_v1={"schema_version": "test"},
                support_bindings_sha256="f" * 64,
            ))
            connection.execute(table.insert().values(
                support_binding_mode="legacy_v1",
                support_bindings_v1=None,
                support_bindings_sha256=None,
            ))
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(table.insert().values(
                    support_binding_mode="required_v1",
                    support_bindings_v1={"schema_version": "test"},
                    support_bindings_sha256=None,
                ))
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(table.insert().values(
                    support_binding_mode=None,
                    support_bindings_v1=None,
                    support_bindings_sha256=None,
                ))
    finally:
        engine.dispose()


def test_target_fingerprint_reuses_same_frozen_content_not_new_document_version():
    line = "林澈喜欢蜜瓜。林澈喜欢葡萄。"
    with TestClient(app) as client:
        project, document = _project_and_document(client, content=line)
        first_run = _completed_run(client, project["id"])
        candidate_id = _candidate(
            project["id"], first_run["id"], value="偏爱水果",
            support_id="L1:A2",
        )
        second_run = _completed_run(client, project["id"])
        with SessionLocal() as db:
            original = db.get(CharacterTraitCandidateRow, candidate_id)
            original_binding = deepcopy(original.support_bindings_v1)
            second_input = db.scalar(select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == second_run["id"]
            ))
            assert second_input is not None
            same_input = {
                **_candidate_input_from_row(original, comparison_key=None),
                "value": "他对这种水果有稳定偏好",
                "evidence": [{**original.evidence[0], "input_id": second_input.id}],
                "support_refs": [{
                    "evidence_index": 0, "support_id": "L1:A2",
                    "scope_relation": "local",
                }],
            }
            reused, created = upsert_character_trait_candidate(
                db, project_id=project["id"], source_run_id=second_run["id"],
                candidate=same_input,
            )
            assert not created and reused.id == candidate_id
            assert reused.source_run_id == first_run["id"]
            assert reused.value == original.value
            assert reused.support_bindings_v1 == original_binding
            db.rollback()
        replaced = client.post(
            f"/api/v1/projects/{project['id']}/documents/text",
            json={
                "name": "character.md",
                "content": line + "新的版本。",
                "replace_document_id": document["id"],
            },
        )
        assert replaced.status_code == 201, replaced.text
        third_run = _completed_run(client, project["id"])
        with SessionLocal() as db:
            original = db.get(CharacterTraitCandidateRow, candidate_id)
            third_input = db.scalar(select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == third_run["id"]
            ))
            assert third_input is not None
            new_input = {
                **_candidate_input_from_row(original, comparison_key=None),
                "evidence": [{
                    "input_id": third_input.id,
                    "document_id": third_input.document_id,
                    "document_name": third_input.document_name,
                    "document_version": third_input.document_version,
                    "content_sha256": third_input.content_sha256,
                    "line_start": 1, "line_end": 1,
                    "text": third_input.content.splitlines()[0],
                }],
                "support_refs": [{
                    "evidence_index": 0, "support_id": "L1:A2",
                    "scope_relation": "local",
                }],
            }
            refreshed, created = upsert_character_trait_candidate(
                db, project_id=project["id"], source_run_id=third_run["id"],
                candidate=new_input,
            )
            assert created and refreshed.id != candidate_id
            assert refreshed.candidate_fingerprint != original.candidate_fingerprint
            assert refreshed.support_bindings_v1["bindings"][0]["support_id"] == "L1:A2"
            db.rollback()


def test_cross_run_formal_target_reuse_rejects_damaged_prior_binding():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈喜欢蜜瓜。林澈喜欢葡萄。"
        )
        first_run = _completed_run(client, project["id"])
        candidate_id = _candidate(
            project["id"], first_run["id"], support_id="L1:A2"
        )
        second_run = _completed_run(client, project["id"])
        with SessionLocal() as db:
            prior = db.get(CharacterTraitCandidateRow, candidate_id)
            assert prior is not None
            second_input = db.scalar(select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == second_run["id"]
            ))
            assert second_input is not None
            next_input = {
                **_candidate_input_from_row(prior, comparison_key=None),
                "evidence": [{**prior.evidence[0], "input_id": second_input.id}],
                "support_refs": [{
                    "evidence_index": 0,
                    "support_id": "L1:A2",
                    "scope_relation": "local",
                }],
            }
            prior.support_bindings_sha256 = "f" * 64
            db.commit()
            with pytest.raises(ValueError, match="support bindings failed validation"):
                upsert_character_trait_candidate(
                    db,
                    project_id=project["id"],
                    source_run_id=second_run["id"],
                    candidate=next_input,
                )
            assert db.scalars(select(CharacterTraitCandidateRow).where(
                CharacterTraitCandidateRow.project_id == project["id"]
            )).all() == [prior]


def test_supersession_link_preserves_verified_target_binding():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈喜欢蜜瓜。林澈喜欢葡萄。"
        )
        run = _completed_run(client, project["id"])
        legacy_confirmed = _candidate(
            project["id"], run["id"], trait_key="food_preference",
            value="喜欢蜜瓜", comparison_key=None,
        )
        assert _confirm(client, project["id"], legacy_confirmed).status_code == 201
        reviewed = _candidate(
            project["id"], run["id"], trait_key="food_preference",
            value="喜欢蜜瓜", comparison_key="preference:蜜瓜",
            support_id="L1:A1",
        )
        linked = client.post(
            f"/api/v1/projects/{project['id']}/characters/{quote('林澈', safe='')}"
            f"/profile-candidates/{reviewed}/supersession-links",
            json={
                "supersedes_candidate_id": legacy_confirmed,
                "expected_revision": 0,
            },
        )
        assert linked.status_code == 201, linked.text
        child_id = linked.json()["candidate"]["id"]
        assert child_id != reviewed
        child = client.get(_candidate_path(project["id"], child_id))
        assert child.status_code == 200, child.text
        assert child.json()["support_bindings_status"] == "verified"
        assert child.json()["support_bindings_v1"]["bindings"][0]["support_id"] == "L1:A1"


def test_source_neighbors_do_not_merge_partially_overlapping_line_ranges():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈喜欢蜜瓜。\n林澈害怕烟火。"
        )
        run = _completed_run(client, project["id"])
        selected = _candidate(
            project["id"], run["id"], trait_key="跨两行", line_start=1, line_end=2
        )
        _candidate(project["id"], run["id"], trait_key="仅第二行", line_start=2, line_end=2)
        body = client.get(_neighbor_path(project["id"], selected)).json()
        assert body["total"] == 0
        assert body["source_groups"][0]["line_start"] == 1
        assert body["source_groups"][0]["line_end"] == 2


def test_candidate_evidence_hash_blocks_switch_to_another_real_frozen_line():
    with TestClient(app) as client:
        project, _ = _project_and_document(
            client, content="林澈喜欢蜜瓜。\n林澈害怕烟火。"
        )
        run = _completed_run(client, project["id"])
        selected = _candidate(project["id"], run["id"], trait_key="食物偏好")
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, selected)
            row.evidence = [{**row.evidence[0], "line_start": 2, "line_end": 2,
                             "text": "林澈害怕烟火。"}]
            db.commit()
        detail = client.get(_candidate_path(project["id"], selected))
        assert detail.status_code == 200
        assert detail.json()["source_verified"] is False
        assert detail.json()["reviewable"] is False
        assert client.get(_neighbor_path(project["id"], selected)).status_code == 409
        decision = client.post(
            _decision_path(project["id"], selected),
            json={"decision": "confirm", "expected_revision": 0},
        )
        assert decision.status_code == 409


def test_verified_context_requires_semantic_authority_not_just_matching_hash():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        candidate_id = _candidate(project["id"], run["id"])
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            context = db.get(AnalysisRunInputNarrativeContextRow, row.evidence[0]["input_id"])
            context.payload = {**context.payload, "authority_tier": "core_canon"}
            context.payload_sha256 = payload_sha256(context.payload)
            db.commit()
        detail = client.get(_candidate_path(project["id"], candidate_id))
        assert detail.status_code == 200
        assert detail.json()["evidence"][0]["context_verified"] is False
        assert "authority_level" not in detail.json()["evidence"][0]
        assert detail.json()["reviewable"] is False
        with SessionLocal() as db:
            row = db.get(CharacterTraitCandidateRow, candidate_id)
            context = db.get(AnalysisRunInputNarrativeContextRow, row.evidence[0]["input_id"])
            context.payload = {**context.payload, "publication_status": []}
            context.payload_sha256 = payload_sha256(context.payload)
            db.commit()
        malformed = client.get(_candidate_path(project["id"], candidate_id))
        assert malformed.status_code == 200
        assert malformed.json()["evidence"][0]["context_verified"] is False


def test_author_axis_supersession_requires_same_explicit_axis_and_preserves_old_binding():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        first_axis = _create_axis(client, project["id"])
        second_axis = _create_axis(
            client, project["id"], definition="面对熟人时是否主动开启交谈",
        )
        original_id = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", comparison_key=None,
            value="主动交谈", polarity="positive",
        )
        original_decision = {
            "decision": "confirm", "expected_revision": 0,
            "approved_axis_id": first_axis["id"], "expected_axis_version": 1,
            "axis_alignment": "same",
            "expected_axis_positive_proposition_sha256": (
                first_axis["positive_proposition_sha256"]
            ),
        }
        assert client.post(
            _decision_path(project["id"], original_id), json=original_decision,
        ).status_code == 201
        replacement_id = _candidate(
            project["id"], run["id"], trait_type="core_personality",
            trait_key="social_initiative", comparison_key=None,
            value="不主动交谈", polarity="negative",
            supersedes_candidate_id=original_id,
        )
        wrong_axis = client.post(
            _decision_path(project["id"], replacement_id),
            json={
                **original_decision, "approved_axis_id": second_axis["id"],
                "expected_axis_positive_proposition_sha256": (
                    second_axis["positive_proposition_sha256"]
                ),
            },
        )
        assert wrong_axis.status_code == 409, wrong_axis.text
        assert wrong_axis.json()["detail"]["code"] == (
            "character_trait_axis_supersession_mismatch"
        )
        with SessionLocal() as db:
            original = db.get(CharacterTraitCandidateRow, original_id)
            replacement = db.get(CharacterTraitCandidateRow, replacement_id)
            assert original.review_state == "confirmed"
            assert original.approved_axis_id == first_axis["id"]
            assert replacement.review_state == "pending"
            assert replacement.approved_axis_id is None
        accepted = client.post(
            _decision_path(project["id"], replacement_id), json=original_decision,
        )
        assert accepted.status_code == 201, accepted.text
        with SessionLocal() as db:
            original = db.get(CharacterTraitCandidateRow, original_id)
            replacement = db.get(CharacterTraitCandidateRow, replacement_id)
            assert original.review_state == "superseded"
            assert original.approved_axis_id == first_axis["id"]
            assert replacement.review_state == "confirmed"
            assert replacement.approved_axis_id == first_axis["id"]


@pytest.mark.parametrize("source_change", ["retired", "reference"])
def test_confirmed_trait_survives_source_change_until_explicit_withdrawal(source_change):
    with TestClient(app) as client:
        project, document = _project_and_document(client)
        first_run = _completed_run(client, project["id"])
        candidate_id = _candidate(project["id"], first_run["id"])
        assert _confirm(client, project["id"], candidate_id).status_code == 201

        if source_change == "retired":
            changed = client.post(
                f"/api/v1/projects/{project['id']}/documents/{document['id']}"
                "/narrative-context/revisions",
                json={
                    "expected_revision": 1,
                    "resolution_state": "confirmed",
                    "publication_status": "retired",
                },
            )
        else:
            changed = client.post(
                f"/api/v1/projects/{project['id']}/documents/text",
                json={
                    "name": document["name"],
                    "content": "林澈一直喜欢蜜瓜。",
                    "replace_document_id": document["id"],
                    "document_role": "reference",
                    "narrative_context": {
                        "resolution_state": "confirmed",
                        "publication_status": "published",
                    },
                },
            )
        assert changed.status_code == 201, changed.text
        profile_url = f"/api/v1/projects/{project['id']}/characters/{quote('林澈', safe='')}"
        profile_before = client.get(profile_url)
        assert {item["id"] for item in profile_before.json()["confirmed_traits"]} == {
            candidate_id
        }
        before_withdraw = _completed_run(client, project["id"])
        with SessionLocal() as db:
            old_snapshot = db.scalar(select(AnalysisRunCharacterTraitInputRow).where(
                AnalysisRunCharacterTraitInputRow.run_id == before_withdraw["id"],
                AnalysisRunCharacterTraitInputRow.candidate_id == candidate_id,
            ))
            assert old_snapshot is not None
            snapshot_id = old_snapshot.id
            snapshot_digest = old_snapshot.payload_sha256

        withdrawn = _withdraw(client, project["id"], candidate_id)
        assert withdrawn.status_code == 201, withdrawn.text
        assert withdrawn.json()["candidate"]["review_state"] == "withdrawn"
        assert withdrawn.json()["candidate"]["revision"] == 2
        profile_after = client.get(profile_url)
        assert profile_after.json()["confirmed_traits"] == []
        assert {item["id"] for item in profile_after.json()["withdrawn_traits"]} == {
            candidate_id
        }
        withdrawn_list = client.get(
            f"{profile_url}/profile-candidates?state=withdrawn"
        )
        assert withdrawn_list.status_code == 200, withdrawn_list.text
        assert [item["id"] for item in withdrawn_list.json()["items"]] == [candidate_id]
        after_withdraw = _completed_run(client, project["id"])
        with SessionLocal() as db:
            assert db.scalar(select(AnalysisRunCharacterTraitInputRow).where(
                AnalysisRunCharacterTraitInputRow.run_id == after_withdraw["id"],
                AnalysisRunCharacterTraitInputRow.candidate_id == candidate_id,
            )) is None
            old_snapshot = db.get(AnalysisRunCharacterTraitInputRow, snapshot_id)
            assert old_snapshot is not None
            assert old_snapshot.payload_sha256 == snapshot_digest
            assert old_snapshot.payload["candidate_lock_version"] == 1
            reviews = list(db.scalars(select(CharacterTraitReviewRow).where(
                CharacterTraitReviewRow.candidate_id == candidate_id,
            ).order_by(CharacterTraitReviewRow.expected_lock_version)).all())
            assert [item.decision for item in reviews] == ["confirm", "withdraw"]


def test_withdrawal_idempotency_cas_and_review_state_guards():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        confirmed_id = _candidate(project["id"], run["id"])
        rejected_id = _candidate(
            project["id"], run["id"], trait_key="讨厌苹果", value="讨厌苹果"
        )
        assert _confirm(client, project["id"], confirmed_id).status_code == 201
        assert client.post(
            _decision_path(project["id"], rejected_id),
            json={"decision": "reject", "expected_revision": 0},
        ).status_code == 201
        key = {"Idempotency-Key": f"withdraw-{uuid4().hex}"}
        first = _withdraw(client, project["id"], confirmed_id, headers=key)
        assert first.status_code == 201, first.text
        assert first.json()["deduplicated"] is False
        replay = _withdraw(client, project["id"], confirmed_id, headers=key)
        assert replay.status_code == 201, replay.text
        assert replay.json()["deduplicated"] is True
        assert replay.json()["decision_id"] == first.json()["decision_id"]
        changed_body = _withdraw(
            client, project["id"], confirmed_id, comment="另一项请求", headers=key
        )
        assert changed_body.status_code == 409
        assert changed_body.json()["detail"]["code"] == "idempotency_key_conflict"
        for candidate_id, expected in ((confirmed_id, 1), (rejected_id, 1)):
            denied = _withdraw(
                client, project["id"], candidate_id, expected_revision=expected
            )
            assert denied.status_code == 409, denied.text
            assert denied.json()["detail"]["code"] == "character_trait_revision_conflict"
        with SessionLocal() as db:
            reviews = list(db.scalars(select(CharacterTraitReviewRow).where(
                CharacterTraitReviewRow.candidate_id == confirmed_id,
                CharacterTraitReviewRow.decision == "withdraw",
            )).all())
            assert len(reviews) == 1


def test_withdrawn_candidate_same_context_reuses_terminal_row_without_reactivation():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        first_run = _completed_run(client, project["id"])
        candidate_id = _candidate(project["id"], first_run["id"])
        assert _confirm(client, project["id"], candidate_id).status_code == 201
        assert _withdraw(client, project["id"], candidate_id).status_code == 201
        later_run = _completed_run(client, project["id"])
        with SessionLocal() as db:
            original = db.get(CharacterTraitCandidateRow, candidate_id)
            source = db.scalar(select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == later_run["id"]
            ))
            assert source is not None
            proposal = _candidate_input_from_row(
                original, comparison_key=original.comparison_key
            )
            proposal["evidence"] = [{
                **original.evidence[0],
                "input_id": source.id,
                "document_id": source.document_id,
                "document_name": source.document_name,
                "document_version": source.document_version,
                "content_sha256": source.content_sha256,
            }]
            reused, created = upsert_character_trait_candidate(
                db,
                project_id=project["id"],
                source_run_id=later_run["id"],
                candidate=proposal,
            )
            assert not created
            assert reused.id == candidate_id
            assert reused.review_state == "withdrawn"
            assert db.scalar(select(AnalysisRunCharacterTraitInputRow).where(
                AnalysisRunCharacterTraitInputRow.run_id == later_run["id"],
                AnalysisRunCharacterTraitInputRow.candidate_id == candidate_id,
            )) is None


def test_superseded_trait_cannot_be_withdrawn_but_successor_can():
    with TestClient(app) as client:
        project, _ = _project_and_document(client)
        run = _completed_run(client, project["id"])
        original_id = _candidate(project["id"], run["id"])
        assert _confirm(client, project["id"], original_id).status_code == 201
        successor_id = _candidate(
            project["id"], run["id"], value="不喜欢蜜瓜",
            polarity="negative", supersedes_candidate_id=original_id,
        )
        assert _confirm(client, project["id"], successor_id).status_code == 201
        denied = _withdraw(client, project["id"], original_id, expected_revision=2)
        assert denied.status_code == 409
        assert denied.json()["detail"]["code"] == "character_trait_revision_conflict"
        assert _withdraw(client, project["id"], successor_id).status_code == 201
        with SessionLocal() as db:
            original = db.get(CharacterTraitCandidateRow, original_id)
            assert original.review_state == "superseded"
            proposal = _candidate_input_from_row(
                original, comparison_key=original.comparison_key
            )
            reused, created = upsert_character_trait_candidate(
                db, project_id=project["id"], source_run_id=run["id"],
                candidate=proposal,
            )
            assert not created
            assert reused.id == original_id


def test_withdrawal_requires_owner_workspace_and_csrf():
    with patch.multiple(
        settings,
        auth_mode="required",
        auth_secret_key="api-contract-test-secret-key-32-bytes",
        auth_cookie_secure=False,
        auth_cookie_samesite="lax",
    ), TestClient(app) as owner, TestClient(app) as other:
        def register(client: TestClient, label: str) -> dict[str, str]:
            response = client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"{label}-{uuid4().hex}@example.com",
                    "password": "correct horse battery staple",
                    "display_name": label,
                },
            )
            assert response.status_code == 201, response.text
            return {"X-CSRF-Token": response.headers["X-CSRF-Token"]}

        owner_headers = register(owner, "owner")
        other_headers = register(other, "other")
        project, _ = _project_and_document(owner, headers=owner_headers)
        run = _completed_run(owner, project["id"], headers=owner_headers)
        candidate_id = _candidate(project["id"], run["id"])
        assert _confirm(
            owner, project["id"], candidate_id, headers=owner_headers
        ).status_code == 201
        assert _withdraw(
            other, project["id"], candidate_id, headers=other_headers
        ).status_code == 404
        assert _withdraw(owner, project["id"], candidate_id).status_code == 403
        approved = _withdraw(
            owner, project["id"], candidate_id, headers=owner_headers
        )
        assert approved.status_code == 201, approved.text
