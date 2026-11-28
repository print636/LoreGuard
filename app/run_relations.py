"""Bounded, workspace-scoped, direct relations between immutable analysis runs."""
from __future__ import annotations

import re
from datetime import timezone

from sqlalchemy import and_, func, or_, select

from .db import (
    AnalysisRunComparisonRow,
    AnalysisRunExecutionRow,
    AnalysisRunInputContextRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    DocumentRow,
    ProjectRow,
)


class RunRelationsNotFound(LookupError):
    pass


MAX_CHILDREN_PER_KIND = 6
MAX_VISIBLE_FROZEN_TARGETS = 5
_MAX_FROZEN_INPUT_SCAN = 256
_VALID_STATUS = {"queued", "running", "completed", "failed", "cancelled"}
_DIGEST = re.compile(r"^[a-f0-9]{64}$")
_PEER_COLUMNS = (
    AnalysisRunRow.id.label("id"),
    AnalysisRunRow.project_id.label("project_id"),
    AnalysisRunRow.status.label("status"),
    AnalysisRunRow.created_at.label("created_at"),
    AnalysisRunRow.batch_coverage.label("batch_coverage"),
    AnalysisRunRow.batch_mode.label("batch_mode"),
)


def _utc_text(value) -> str | None:
    if value is None:
        return None
    # Existing rows are UTC stored without timezone information.
    timestamp = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return timestamp.isoformat()


def _defined_id(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 36 and bool(value.strip())


def _parent(db, current_id: str, project_id: str):
    retry_source = db.scalar(select(AnalysisRunExecutionRow.retried_from_run_id).where(
        AnalysisRunExecutionRow.run_id == current_id,
    ))
    comparisons = db.execute(select(
        AnalysisRunComparisonRow.baseline_run_id,
        AnalysisRunComparisonRow.project_id,
    ).where(AnalysisRunComparisonRow.target_run_id == current_id).limit(2)).all()
    if not comparisons and retry_source is None:
        return [], False, set()

    inbound_ids = {value for value in (retry_source, *(row.baseline_run_id for row in comparisons))
                   if _defined_id(value)}
    if len(comparisons) > 1 or (comparisons and retry_source is not None):
        return [], True, inbound_ids
    if comparisons and comparisons[0].project_id != project_id:
        return [], True, inbound_ids
    kind = "recheck" if comparisons else "retry"
    peer_id = comparisons[0].baseline_run_id if comparisons else retry_source
    if not _defined_id(peer_id) or peer_id == current_id:
        return [], True, inbound_ids
    peer = db.execute(select(*_PEER_COLUMNS,
        AnalysisRunExecutionRow.retried_from_run_id.label("reverse_retry"),
        AnalysisRunComparisonRow.baseline_run_id.label("reverse_recheck"),
    ).select_from(AnalysisRunRow).outerjoin(
        AnalysisRunExecutionRow, AnalysisRunExecutionRow.run_id == AnalysisRunRow.id,
    ).outerjoin(
        AnalysisRunComparisonRow, AnalysisRunComparisonRow.target_run_id == AnalysisRunRow.id,
    ).where(AnalysisRunRow.id == peer_id, AnalysisRunRow.project_id == project_id)).mappings().one_or_none()
    if peer is None or current_id in (peer["reverse_retry"], peer["reverse_recheck"]):
        return [], True, inbound_ids
    return [(kind, peer)], False, set()


def _children(db, current_id: str, project_id: str):
    # A reverse retry pointer belongs to the child. Query only this project's
    # runs before projecting any child or contradictory comparison metadata.
    retries = db.execute(select(
        *_PEER_COLUMNS, AnalysisRunComparisonRow.id.label("contradiction"),
    ).select_from(AnalysisRunRow).join(
        AnalysisRunExecutionRow, AnalysisRunExecutionRow.run_id == AnalysisRunRow.id,
    ).outerjoin(
        AnalysisRunComparisonRow, AnalysisRunComparisonRow.target_run_id == AnalysisRunRow.id,
    ).where(
        AnalysisRunRow.project_id == project_id,
        AnalysisRunExecutionRow.retried_from_run_id == current_id,
    ).order_by(AnalysisRunRow.created_at.desc(), AnalysisRunRow.id.desc())
      .limit(MAX_CHILDREN_PER_KIND + 1)).mappings().all()
    # A comparison row owns a project ID and both endpoint IDs. The scoped
    # outer join permits a generic unavailable flag for an invalid owned row
    # without materializing the linked foreign run.
    rechecks = db.execute(select(
        *_PEER_COLUMNS,
        AnalysisRunComparisonRow.project_id.label("comparison_project_id"),
        AnalysisRunExecutionRow.retried_from_run_id.label("contradiction"),
    ).select_from(AnalysisRunComparisonRow).outerjoin(
        AnalysisRunRow, and_(AnalysisRunRow.id == AnalysisRunComparisonRow.target_run_id,
                             AnalysisRunRow.project_id == project_id),
    ).outerjoin(
        AnalysisRunExecutionRow, AnalysisRunExecutionRow.run_id == AnalysisRunRow.id,
    ).where(
        AnalysisRunComparisonRow.baseline_run_id == current_id,
        or_(AnalysisRunComparisonRow.project_id == project_id, AnalysisRunRow.id.is_not(None)),
    ).order_by(
        AnalysisRunRow.created_at.desc().nulls_last(), AnalysisRunRow.id.desc().nulls_last(),
        AnalysisRunComparisonRow.id.desc(),
    ).limit(MAX_CHILDREN_PER_KIND + 1)).mappings().all()

    unavailable = False
    result = []
    for kind, rows in (("retry", retries), ("recheck", rechecks)):
        for offset, peer in enumerate(rows):
            if (
                not _defined_id(peer["id"]) or peer["id"] == current_id
                or peer["project_id"] != project_id or peer["contradiction"] is not None
                or (kind == "recheck" and peer["comparison_project_id"] != project_id)
            ):
                unavailable = True
            elif offset < MAX_CHILDREN_PER_KIND:
                result.append((kind, peer))
    has_more = len(retries) > MAX_CHILDREN_PER_KIND or len(rechecks) > MAX_CHILDREN_PER_KIND
    return result, has_more, unavailable


def _declared_targets(coverage: object) -> tuple[set[str] | None, bool]:
    if coverage is None:
        return None, False
    if not isinstance(coverage, dict):
        return None, True
    if "target_document_ids" not in coverage:
        return None, False
    declared = coverage["target_document_ids"]
    if not isinstance(declared, list) or not all(_defined_id(value) for value in declared):
        return None, True
    if len(set(declared)) != len(declared):
        return None, True
    return set(declared), False


def _frozen_targets(db, peers: dict, project_id: str) -> dict:
    if not peers:
        return {}
    # Only metadata from each already-authorized run. Never read snapshot text
    # or query any current active document for its version/name. The optional
    # ownership join only rules out a provably foreign frozen reference.
    window = select(
        AnalysisRunInputRow.run_id.label("run_id"), AnalysisRunInputRow.document_id,
        AnalysisRunInputRow.document_name, AnalysisRunInputRow.document_version,
        AnalysisRunInputRow.content_sha256, AnalysisRunInputRow.ordinal,
        AnalysisRunInputContextRow.batch_role, DocumentRow.project_id.label("owner_project_id"),
        func.row_number().over(partition_by=AnalysisRunInputRow.run_id,
                               order_by=AnalysisRunInputRow.ordinal).label("position"),
    ).select_from(AnalysisRunInputRow).outerjoin(
        AnalysisRunInputContextRow, AnalysisRunInputContextRow.input_id == AnalysisRunInputRow.id,
    ).outerjoin(
        DocumentRow, DocumentRow.id == AnalysisRunInputRow.document_id,
    ).where(AnalysisRunInputRow.run_id.in_(tuple(peers))).subquery()
    grouped: dict[str, list] = {run_id: [] for run_id in peers}
    rows = db.execute(select(window).where(
        window.c.position <= _MAX_FROZEN_INPUT_SCAN + 1,
    ).order_by(window.c.run_id, window.c.position)).mappings()
    for row in rows:
        grouped[row["run_id"]].append(row)

    output = {}
    for run_id, rows in grouped.items():
        expected, malformed = _declared_targets(peers[run_id]["batch_coverage"])
        unavailable = malformed or not rows or len(rows) > _MAX_FROZEN_INPUT_SCAN
        targets, accepted_ids, seen_ids = [], set(), set()
        for index, row in enumerate(rows[:_MAX_FROZEN_INPUT_SCAN]):
            document_id = row["document_id"]
            role = row["batch_role"]
            if (
                row["ordinal"] != index or not _defined_id(document_id) or document_id in seen_ids
                or row["owner_project_id"] not in (None, project_id)
                or role not in ("target", "background")
                or (expected is not None and (document_id in expected) != (role == "target"))
            ):
                unavailable = True
                continue
            seen_ids.add(document_id)
            if role != "target":
                continue
            if (
                not isinstance(row["document_name"], str) or not row["document_name"].strip()
                or len(row["document_name"]) > 255
                or type(row["document_version"]) is not int or row["document_version"] < 1
                or not isinstance(row["content_sha256"], str) or not _DIGEST.fullmatch(row["content_sha256"])
            ):
                unavailable = True
                continue
            accepted_ids.add(document_id)
            targets.append({"document_name": row["document_name"], "document_version": row["document_version"]})
        if (expected is not None and accepted_ids != expected) or (
            peers[run_id]["batch_mode"] == "draft_review" and not targets
        ):
            unavailable = True
        output[run_id] = {
            "frozen_targets": targets[:MAX_VISIBLE_FROZEN_TARGETS],
            "frozen_targets_has_more": len(targets) > MAX_VISIBLE_FROZEN_TARGETS,
            "frozen_targets_unavailable": unavailable,
        }
    return output


def build_run_relations(db, *, run_id: str, workspace_id: str) -> dict:
    project_id = db.scalar(select(AnalysisRunRow.project_id).join(
        ProjectRow, ProjectRow.id == AnalysisRunRow.project_id,
    ).where(AnalysisRunRow.id == run_id, ProjectRow.workspace_id == workspace_id))
    if project_id is None:
        raise RunRelationsNotFound

    parents, incomplete_parent, blocked = _parent(db, run_id, project_id)
    children, child_more, incomplete_child = _children(db, run_id, project_id)
    parent_ids = {peer["id"] for _, peer in parents}
    counts = {}
    for _, peer in children:
        counts[peer["id"]] = counts.get(peer["id"], 0) + 1
    conflicting = parent_ids.intersection(counts) | {key for key, count in counts.items() if count > 1}
    blocked |= conflicting
    parents = [edge for edge in parents if edge[1]["id"] not in blocked]
    children = [edge for edge in children if edge[1]["id"] not in blocked]
    children.sort(key=lambda edge: (edge[1]["created_at"].isoformat() if edge[1]["created_at"] else "",
                                    edge[1]["id"]), reverse=True)
    peers = {peer["id"]: peer for _, peer in (*parents, *children)}
    snapshots = _frozen_targets(db, peers, project_id)

    def publish(edges):
        return [
            {"kind": kind, "run": {
                "id": peer["id"], "project_id": peer["project_id"],
                "status": peer["status"] if peer["status"] in _VALID_STATUS else "unknown",
                "created_at": _utc_text(peer["created_at"]),
                **snapshots[peer["id"]],
            }}
            for kind, peer in edges
        ]

    return {
        "project_id": project_id, "run_id": run_id,
        "parents": publish(parents), "children": publish(children),
        "children_has_more": child_more,
        "some_unavailable": incomplete_parent or incomplete_child or bool(conflicting),
    }
