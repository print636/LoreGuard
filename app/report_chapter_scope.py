"""Read-only, additive chapter membership for a completed draft report."""
from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

from sqlalchemy import select

from .db import AnalysisRunInputContextRow, AnalysisRunInputRow
from .report_evidence_preview import (
    EvidencePreviewUnavailable, _confirmed_source, _reference, _verified_lines,
)


CHAPTER_TARGET_DOCUMENT_IDS = "chapter_target_document_ids"


def _document_ids(values: object) -> tuple[str, ...] | None:
    if not isinstance(values, list) or any(
        not isinstance(value, str) or not 1 <= len(value.strip()) <= 200 or value != value.strip()
        for value in values
    ) or len(set(values)) != len(values):
        return None
    return tuple(values)


@dataclass(slots=True)
class ReportChapterScope:
    """Exact frozen targets and request-local reader attestations, never live documents."""
    run_id: str
    targets: dict[str, object]
    verified_document_bodies: dict[str, str] = field(default_factory=dict)
    _sources: dict[str, object | None] = field(default_factory=dict)
    _reader_cache: dict = field(default_factory=dict)

    def _source(self, db, target):
        if target.id not in self._sources:
            if target.document_id in self.verified_document_bodies:
                # Review clues already loaded/checked these same frozen documents.
                source = SimpleNamespace(id=target.id, run_id=self.run_id, document_id=target.document_id,
                    document_name=target.document_name, document_version=target.document_version,
                    content_sha256=target.content_sha256, content=self.verified_document_bodies[target.document_id])
            else:
                source = db.get(AnalysisRunInputRow, target.id)
            self._sources[target.id] = source
        return self._sources[target.id]

    def _is_exact_source(self, source, target) -> bool:
        return bool(source is not None and source.run_id == self.run_id
            and source.id == target.id and source.document_id == target.document_id
            and source.document_name == target.document_name and source.document_version == target.document_version
            and source.content_sha256 == target.content_sha256)

    def finding_ids(self, db, run, workspace_id, row, *, verified_evidence=None) -> list[str]:
        if run.id != self.run_id or row.run_id != self.run_id or not isinstance(row.evidence, list):
            return []
        matched = set()
        # The public reader accepts indices 0–11. Do not attribute an unreadable
        # offset beyond that bound even if a legacy issue contains more spans.
        for index, span in enumerate(row.evidence[:12]):
            document_id = span.get("document_id") if isinstance(span, dict) else None
            target = self.targets.get(document_id) if isinstance(document_id, str) else None
            if target is None or target.document_id in matched:
                continue
            try:
                reference = _reference(span)
                source, binding = _confirmed_source(db, run, workspace_id, row, reference, index,
                    verified_evidence, self._reader_cache, required_input_id=target.id)
                if binding is None:
                    source = self._source(db, target)
                if not self._is_exact_source(source, target):
                    continue
                _verified_lines(source, reference, cache=self._reader_cache)
            except (EvidencePreviewUnavailable, TypeError, ValueError, AttributeError, UnicodeError):
                # A finding remains in its original list if a source cannot be
                # attributed. In particular, do not substitute a same-ID B.
                continue
            matched.add(document_id)
        return [document_id for document_id in self.targets if document_id in matched]

    def provisional_ids(self, item: dict, verified_private_item: dict) -> list[str]:
        """Use the source identity checked by project_provisional_draft_clues."""
        document_id = item.get("document_id")
        target = self.targets.get(document_id) if isinstance(document_id, str) else None
        if (target is not None and item.get("id") == verified_private_item.get("id")
                and target.id == verified_private_item.get("input_id")
                and target.document_version == item.get("document_version")
                and target.document_name == item.get("document_name")
                and target.content_sha256 == verified_private_item.get("content_sha256")):
            return [document_id]
        return []


def load_report_chapter_scope(db, run, *, verified_document_bodies=None) -> ReportChapterScope | None:
    """Only explicit multi-target draft snapshots opt in to this contract."""
    if run.status != "completed" or run.batch_mode != "draft_review" or not isinstance(run.batch_coverage, dict):
        return None
    targets = _document_ids(run.batch_coverage.get("target_document_ids"))
    backgrounds = _document_ids(run.batch_coverage.get("background_document_ids"))
    if targets is None or not 2 <= len(targets) <= 256 or backgrounds is None or set(targets).intersection(backgrounds):
        return None
    rows = db.execute(select(
        AnalysisRunInputRow.id, AnalysisRunInputRow.document_id, AnalysisRunInputRow.document_name,
        AnalysisRunInputRow.document_version, AnalysisRunInputRow.content_sha256,
        AnalysisRunInputContextRow.document_role, AnalysisRunInputContextRow.batch_role,
    ).outerjoin(AnalysisRunInputContextRow, AnalysisRunInputContextRow.input_id == AnalysisRunInputRow.id)
      .where(AnalysisRunInputRow.run_id == run.id)).all()
    by_id = {row.document_id: row for row in rows}
    if (len(by_id) != len(rows) or set(by_id) != set(targets) | set(backgrounds)
            or {row.document_id for row in rows if row.batch_role == "target"} != set(targets)
            or {row.document_id for row in rows if row.batch_role == "background"} != set(backgrounds)):
        return None
    selected = {doc: by_id[doc] for doc in targets}
    if any(row.document_role != "chapter" or type(row.document_version) is not int or row.document_version < 1
           for row in selected.values()):
        return None
    return ReportChapterScope(run.id, selected, verified_document_bodies or {})
