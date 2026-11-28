"""Restore a confirmed boundary target without reclassifying draft ownership."""
from hashlib import sha256
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.character_consistency_stage import _FrozenDocument, _safe_server_context
from app.character_drift import ConfirmedTraitSnapshot
from app.character_scope_review import ScopeReviewSourceIdentity
from app.character_trait_extraction import (
    CharacterSignalChunk, _discover_target_bound_draft_candidates_v3, _target_bound_review_target,
)
from app.domain import EvidenceSpan
from app.narrative_context import NarrativeScopeV1
from app.pipeline import DocumentInput


TARGET_TEXT = "林澈从不私藏Ａ印章"
SETUP = TARGET_TEXT + "，离岗前会把钥匙交还。"
FROZEN_KEY = "behavior_boundary:a印章"
AMBIGUOUS = "林澈与许舟一起检查值守簿，她把Ａ印章藏进袖中。"
EXPLICIT_OTHER = "林澈核对登记簿，许舟随后隐藏Ａ印章。"
CONTINUED = "许舟检查值守簿。林澈合上柜门，随后隐藏Ａ印章。"


def _target(content, *, comparison_key=FROZEN_KEY, explicit="", binding=True, offset_delta=0):
    scope = NarrativeScopeV1()
    digest = sha256(content.encode()).hexdigest()
    source = _FrozenDocument(
        input_id="frozen-draft", document=DocumentInput(
            id="draft", name="draft.md", content=content, role="chapter",
        ), document_version=2, content_sha256=digest, ordinal=0, source_kind="draft",
        source_reason="draft", scope=scope, resolution_state="confirmed",
        publication_status="draft", authority_tier="draft",
    )
    baseline = ConfirmedTraitSnapshot(
        id="ct_formal_boundary", character="林澈", dimension="behavior_boundary",
        trait_key="personal_retention", key_object=explicit, statement=TARGET_TEXT,
        polarity="negative", stability="stable", origin="explicit_setting", authority_tier="formal_record",
        evidence=(EvidenceSpan(document_id="canon", document_name="canon.md",
                               line_start=1, line_end=1, text=SETUP),),
        target_support_bindings_v1=({
            "schema_version": "character-support-bindings-v1", "index_version": "assertion-index-v1",
            "bindings": [{
                "evidence_index": 0, "support_id": "L1:A1",
                "target": {"support_id": "L1:A1", "role": "target",
                           "start_offset": 0, "end_offset": len(TARGET_TEXT) + offset_delta},
            }],
        } if binding else None),
    )
    snapshot = SimpleNamespace(candidate_id="formal_boundary", payload={"comparison_key": comparison_key})
    context = _safe_server_context(source, baselines=[(snapshot, baseline, scope, "林澈")])
    (target,) = context.targets
    assert baseline.key_object == explicit
    assert "key_object" not in context.payload  # Kept out of primary context.
    return target, ScopeReviewSourceIdentity(run_input_id=source.input_id, document_id=source.document.id,
                                             document_version=2, content_sha256=digest)


@pytest.mark.parametrize("draft,continuation", [(AMBIGUOUS, False), (EXPLICIT_OTHER, False), (CONTINUED, True)])
def test_verified_frozen_object_reaches_discovery_without_guessing_subject(draft, continuation):
    target, source = _target(draft)
    discoveries, truncated = _discover_target_bound_draft_candidates_v3(
        chunk=CharacterSignalChunk("draft", "draft.md", draft, 1, "draft"),
        target=target, target_ordinal=1, source_identity=source, frozen_content=draft, allowed_ranges=((1, 1),),
    )
    assert not truncated
    if continuation:
        (proposal,) = [row.proposal for row in discoveries if row.proposal.binding_kind == "adjacent_zero_subject"]
        assert proposal.canonical_statement == "林澈随后隐藏Ａ印章"
        assert proposal.evidence == draft and proposal.actor_anchor_id
    else:
        assert not any("隐藏Ａ印章" in row.proposal.canonical_statement or "藏进袖中" in row.proposal.canonical_statement
                       for row in discoveries)


@pytest.mark.parametrize("changes", [
    {"binding": False},
    {"comparison_key": "behavior_boundary:personalretention"},
    {"comparison_key": "behavior_boundary:钥匙"},  # Only the adjacent assertion mentions it.
    {"offset_delta": 1},
    {"explicit": "错误对象"},  # Never silently fall back when an explicit value disagrees.
])
def test_incomplete_or_wrong_object_still_blocks_target_review(changes):
    target, _ = _target(CONTINUED, **changes)
    with pytest.raises(ValidationError, match="target_bound_object_required"):
        _target_bound_review_target(target, target_ordinal=1)


def test_explicit_frozen_object_keeps_its_original_spelling():
    target, _ = _target(CONTINUED, explicit="Ａ印章")
    assert _target_bound_review_target(target, target_ordinal=1).key_object == "Ａ印章"
