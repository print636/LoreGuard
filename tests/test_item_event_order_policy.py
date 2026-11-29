"""Run policy and public diagnostics boundaries for the item report proof."""

import pytest

from app.config import (
    ITEM_EVENT_ORDER_POLICY_V1,
    NARRATIVE_TIME_KNOWLEDGE_POLICY_V1,
    NARRATIVE_TIME_SCOPE_POLICY_V1,
    SEMANTIC_STATE_POLICY_V1,
    item_event_order_policy_enabled,
)
from app.item_event_order_storage import ITEM_EVENT_ORDER_REFS_KEY
from app.main import _public_diagnostics_payload


@pytest.mark.parametrize(
    "missing",
    [None, "item_event_order_policy", "narrative_time_scope_policy",
     "narrative_time_knowledge_policy", "semantic_state_policy"],
)
def test_item_event_order_only_activates_with_frozen_compatible_run(missing):
    coverage = {
        "item_event_order_policy": ITEM_EVENT_ORDER_POLICY_V1,
        "narrative_time_scope_policy": NARRATIVE_TIME_SCOPE_POLICY_V1,
        "narrative_time_knowledge_policy": NARRATIVE_TIME_KNOWLEDGE_POLICY_V1,
        "semantic_state_policy": SEMANTIC_STATE_POLICY_V1,
    }
    if missing:
        coverage.pop(missing)
    assert item_event_order_policy_enabled(coverage) is (missing is None)
    assert not item_event_order_policy_enabled({**coverage, "item_event_order_policy": "future"})
    assert not item_event_order_policy_enabled(None)


def test_private_item_order_receipt_is_not_in_diagnostics():
    receipt = {"receipts": [{"source_input_id": "private-binding"}]}
    diagnostics = {
        ITEM_EVENT_ORDER_REFS_KEY: receipt,
        "model": {"succeeded_chunks": 2,
                  "per_document": [{"name": "new.md", ITEM_EVENT_ORDER_REFS_KEY: receipt}]},
    }
    assert _public_diagnostics_payload(diagnostics) == {
        "model": {"succeeded_chunks": 2, "per_document": [{"name": "new.md"}]},
    }
