"""Read-only revision packet: explicitly selected issues and frozen source files."""
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .db import IssueRow
from .report_evidence_preview import EvidencePreviewUnavailable, build_report_evidence_preview
from .report_export import _CATEGORY_NAMES, _inline, _quoted
from .source_materials_export import (
    MAX_SOURCE_MATERIALS,
    SourceMaterialsUnavailable,
    load_verified_source_materials,
    pack_source_materials,
)


MAX_REVISION_PACKET_ISSUES = 50
MAX_REVISION_TASK_BYTES = 2 * 1024 * 1024
MAX_REVISION_PACKET_EVIDENCE = 1024
_SelectionId = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]
_UNLOCATED = "原文未随包导出，或这处出处无法核对。"


class RevisionPacketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issue_ids: list[_SelectionId] = Field(min_length=1, max_length=MAX_REVISION_PACKET_ISSUES)
    document_ids: list[_SelectionId] = Field(min_length=1, max_length=MAX_SOURCE_MATERIALS)


def _too_large():
    raise SourceMaterialsUnavailable(
        413, "revision_packet_too_large",
        "所选问题的任务说明或证据位置过多，请减少问题数量、分批打包。",
    )


def _revision_tasks(db, run, workspace_id, issues, sources, *, safe_review_clue_payload) -> bytes:
    selected = {source.document_id: source for _, source, _, _ in sources}
    filenames = {source.document_id: name for name, source, _, _ in sources}
    cache = {("issue", run.id, "issue", issue.id): issue for issue in issues}
    out = bytearray()

    def append(*lines):
        for line in lines:
            entry = (line + "\n").encode("utf-8")
            if len(out) + len(entry) > MAX_REVISION_TASK_BYTES:
                _too_large()
            out.extend(entry)

    append(
        "# LoreGuard 修订任务", "",
        f"本包包含作者勾选的 {len(issues)} 条正式问题和 {len(sources)} 份原文。",
        "问题说明是原报告的判断，可能包含剧情信息。请先解压核对，再决定是否交给其他工具。",
        "先对照下列出处与资料目录，判断哪些问题需要处理。出处可核对不表示原判断一定正确。",
        "标为未随包导出或无法核对的证据，应回到 LoreGuard 原报告查看，不要用同名稿件代替。",
        "行号以包内解析正文为准，不是 Word 页码。修改后可在 LoreGuard 的“修订与复检”中上传，并明确选择对应的原文稿。", "",
    )
    reference_count = 0
    for number, issue in enumerate(issues, start=1):
        if len(issue.title) + len(issue.explanation) > MAX_REVISION_TASK_BYTES:
            _too_large()
        category = _CATEGORY_NAMES.get(issue.category, "其他")
        append(f"## {number}. {_inline(issue.title)}", "", f"- 类别：{category}", "",
               "**问题说明**", *_quoted(issue.explanation), "", "**原文位置**")
        evidence = issue.evidence if isinstance(issue.evidence, list) else []
        reference_count += len(evidence)
        if reference_count > MAX_REVISION_PACKET_EVIDENCE:
            _too_large()
        if not evidence:
            append(f"- {_UNLOCATED}")
        for index in range(len(evidence)):
            try:
                resolved = build_report_evidence_preview(
                    db, run, workspace_id=workspace_id, kind="issue", item_id=issue.id,
                    evidence_index=index, offset=0, limit=0,
                    safe_review_clue_payload=safe_review_clue_payload, cache=cache,
                    allowed_run_inputs=selected,
                )
            except EvidencePreviewUnavailable:
                append(f"- 证据 {index + 1}：{_UNLOCATED}")
                continue
            source, reference = resolved["source"], resolved["reference"]
            document = selected[reference["document_id"]]
            if (source["availability"] != "full_context" or source["source_run_id"] != run.id
                    or source["document_version"] != document.document_version
                    or source["content_sha256"] != document.content_sha256):
                append(f"- 证据 {index + 1}：{_UNLOCATED}")
                continue
            start, end = reference["line_start"], reference["line_end"]
            location = str(start) if start == end else f"{start}–{end}"
            filename = filenames[document.document_id]
            append(f"- 证据 {index + 1}：{_inline(document.document_name)} · v{document.document_version}"
                   f"，第 {location} 行（包内文件：{_inline(filename)}）")
        append("")
    return bytes(out)


def build_revision_packet_zip(db, run, *, workspace_id: str, project_name: str,
                              selection: RevisionPacketIn, safe_review_clue_payload) -> bytes:
    if run.status != "completed":
        raise SourceMaterialsUnavailable(409, "run_not_completed", "仅已完成的审查可打包修订资料。")
    issue_ids = selection.issue_ids
    if len(issue_ids) != len(set(issue_ids)):
        raise SourceMaterialsUnavailable(422, "invalid_selection", "请选择不重复的正式问题。")
    rows = db.scalars(select(IssueRow).where(
        IssueRow.run_id == run.id,
        IssueRow.report_class == "formal",
        IssueRow.id.in_(issue_ids),
    )).all()
    by_id = {row.id: row for row in rows}
    if len(by_id) != len(issue_ids):
        raise SourceMaterialsUnavailable(
            409, "revision_packet_issues_unavailable",
            "部分所选问题不可用或不属于本次报告的正式问题。请刷新报告后重新勾选；未生成资料包。",
        )
    sources = load_verified_source_materials(db, run, selection.document_ids)
    tasks = _revision_tasks(db, run, workspace_id, [by_id[value] for value in issue_ids], sources,
                            safe_review_clue_payload=safe_review_clue_payload)
    return pack_source_materials(project_name, sources, revision_tasks=tasks)
