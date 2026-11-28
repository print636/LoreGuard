from __future__ import annotations

from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app import story_source_search
from app.db import engine
from app.main import app
from tests.test_review_batch import _document, _project, _register, _required_auth, _scope


def _search_path(project):
    return f"/api/v1/projects/{project['id']}/source-search"


def _search(client, project, query, **options):
    response = client.post(_search_path(project), json={"q": query, **options})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    return response.json()


@pytest.fixture
def owner():
    with _required_auth(), TestClient(app) as client:
        client.headers.update(_register(client, "source-search-owner"))
        yield client


def test_current_document_scopes_pages_and_evidence_obey_workspace(owner):
    project, other_project = _project(owner), _project(owner)
    supporting_text = "原始出处\n\n灯牌 [a.*]。\n灯牌 [a.*]，尚未点亮。"
    world = _document(owner, project["id"], name="01-设定.md", role="canon",
                      publication="published", content=supporting_text)
    profile = _document(owner, project["id"], name="02-档案.md", role="character_profile",
                        publication="unknown", content="灯牌 [a.*]。")
    history = _document(owner, project["id"], name="03-历史.md", role="chapter",
                        publication="published", branch="route-b", content="灯牌 [a.*]。")
    draft = _document(owner, project["id"], name="04-草稿.md", role="chapter",
                      publication="draft", confirmed=False, content="灯牌 [a.*]。")
    in_review = _document(owner, project["id"], name="05-审查稿.md", role="chapter",
                          publication="in_review", content="灯牌 [a.*]。")
    reference = _document(owner, project["id"], name="06-参考.md", role="reference",
                          publication="published", content="灯牌 [a.*]。")
    retired = _document(owner, project["id"], name="07-退役.md", role="chapter",
                        publication="retired", content="灯牌 [a.*]。")
    _document(owner, other_project["id"], name="同账号的其他作品.md", role="canon",
              publication="published", content="灯牌 [a.*]。")

    def only_reads(_connection, _cursor, statement, _parameters, _context, _many):
        assert statement.lstrip().upper().startswith("SELECT"), statement

    # Existing fresh-session auth and the search execute only reads.
    event.listen(engine, "before_cursor_execute", only_reads)
    try:
        page1 = _search(owner, project, "  [A.*]  ", limit=1)
    finally:
        event.remove(engine, "before_cursor_execute", only_reads)

    assert page1["q"] == "[A.*]" and page1["scope"] == "official"
    assert page1["page"] == {"offset": 0, "limit": 1, "total": 4, "has_more": True}
    assert page1["scan"] == {
        "eligible_documents": 3, "scanned_documents": 3, "partial": False,
        "max_documents": 120, "max_characters": 2_000_000,
    }
    hit = page1["items"][0]
    assert hit == {
        "document_id": world["id"], "document_name": "01-设定.md", "document_version": 1,
        "document_role": "canon", "publication_status": "published", "resolution_state": "confirmed",
        "story_scope": "global", "narrative_scope": world["narrative_context"]["scope"],
        "line_number": 3, "excerpt": "灯牌 [a.*]。", "excerpt_has_before": False,
        "excerpt_has_after": False, "content_sha256": sha256(supporting_text.encode()).hexdigest(),
    }
    token = page1["snapshot_token"]
    next_page = _search(owner, project, "[A.*]", offset=1, snapshot_token=token)
    assert [(item["document_id"], item["line_number"]) for item in next_page["items"]] == [
        (world["id"], 4), (profile["id"], 1), (history["id"], 1),
    ]
    assert next_page["items"][-1]["narrative_scope"]["branch"]["path"] == ["main", "route-b"]
    assert _search(owner, project, "[A.*]", offset=0, limit=1,
                   snapshot_token=token)["items"] == page1["items"]
    assert _search(owner, project, "灯牌 [a.*]。\n灯牌")["items"] == []
    drafts = _search(owner, project, "[A.*]", scope="drafts")
    assert [(item["document_id"], item["resolution_state"]) for item in drafts["items"]] == [
        (draft["id"], "unresolved"), (in_review["id"], "confirmed"),
    ]
    all_hits = _search(owner, project, "[A.*]", scope="all")["items"]
    assert [item["document_id"] for item in all_hits] == [
        world["id"], world["id"], profile["id"], history["id"], draft["id"],
        in_review["id"], reference["id"], retired["id"],
    ]

    for changed_project, changed_query, changed_scope in [
        (other_project, "[A.*]", "official"),
        (project, "[A.*]。", "official"),
        (project, "[A.*]", "all"),
    ]:
        stale = owner.post(_search_path(changed_project), json={
            "q": changed_query, "scope": changed_scope, "offset": 1, "snapshot_token": token,
        })
        assert stale.status_code == 409
        assert stale.json()["detail"]["code"] == "source_search_changed"
    assert owner.get(_search_path(project)).status_code == 405
    assert owner.post(_search_path(project), headers={"X-CSRF-Token": ""},
                      json={"q": "[A.*]"}).status_code == 403
    with TestClient(app) as outsider:
        assert outsider.post(_search_path(project), json={"q": "[A.*]"}).status_code == 401
        outsider.headers.update(_register(outsider, "source-search-outsider"))
        denied = outsider.post(_search_path(project), json={"q": "[A.*]"})
        assert denied.status_code == 404
        assert "灯牌" not in denied.text

    revision = owner.post(
        f"/api/v1/projects/{project['id']}/documents/{reference['id']}/narrative-context/revisions",
        json={"expected_revision": 1, "resolution_state": "confirmed",
              "publication_status": "retired", "scope": _scope()},
    )
    assert revision.status_code == 201, revision.text
    # Identity-only changes in this project's active manifest invalidate old pages.
    stale = owner.post(_search_path(project), json={"q": "[A.*]", "offset": 1,
                                                   "snapshot_token": token})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "source_search_changed"
    fresh = _search(owner, project, "[A.*]", limit=1)
    current_world = _document(owner, project["id"], name="01-设定.md", role="canon",
                              publication="published", content="正文修订后的灯牌 [a.*]。",
                              replace_document_id=world["id"])
    stale = owner.post(_search_path(project), json={"q": "[A.*]", "offset": 1,
                                                   "snapshot_token": fresh["snapshot_token"]})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "source_search_changed"
    assert current_world["version"] == 2
    current_hits = _search(owner, project, "[A.*]")["items"]
    assert world["id"] not in {item["document_id"] for item in current_hits}
    assert current_hits[0]["document_id"] == current_world["id"]
    preview = owner.get(f"/api/v1/projects/{project['id']}/documents/{world['id']}/preview",
                        params={"offset": hit["line_number"] - 1, "limit": 1})
    assert preview.status_code == 200
    assert preview.json()["document"]["content_sha256"] == hit["content_sha256"]
    assert preview.json()["lines"] == [{"line_number": 3, "text": hit["excerpt"]}]


def test_budget_is_partial_independently_of_matched_pagination(owner, monkeypatch):
    project = _project(owner)
    first = "ß" * 200 + "Straße" + "星" * 170
    contents = {"01": first, "02": "strasse" * 70, "03": "Straße。", "04": "strasse。"}
    documents = {}
    for name, content in contents.items():
        documents[name] = _document(owner, project["id"], name=f"{name}.md", role="canon",
                                    publication="published", content=content)
    monkeypatch.setattr(story_source_search, "MAX_SEARCH_DOCUMENTS", 3)
    monkeypatch.setattr(story_source_search, "MAX_SEARCH_CHARACTERS", len(first) + len(contents["03"]))
    statements = []

    def keep_sql(_connection, _cursor, statement, parameters, _context, _many):
        if "length(documents.content)" in statement:
            statements.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", keep_sql)
    try:
        first_page = _search(owner, project, "strasse", limit=1)
    finally:
        event.remove(engine, "before_cursor_execute", keep_sql)
    assert len(statements) == 2
    assert all(documents["04"]["id"] not in params for _, params in statements)
    assert documents["02"]["id"] in statements[0][1] and documents["02"]["id"] not in statements[1][1]
    assert first_page["scan"] == {
        "eligible_documents": 4, "scanned_documents": 2, "partial": True,
        "max_documents": 3, "max_characters": len(first) + len(contents["03"]),
    }
    assert first_page["page"] == {"offset": 0, "limit": 1, "total": 2, "has_more": True}
    hit = first_page["items"][0]
    assert len(hit["excerpt"]) == 260 and hit["excerpt"] in first
    assert "Straße" in hit["excerpt"] and hit["excerpt_has_before"] and hit["excerpt_has_after"]
    last = _search(owner, project, "strasse", offset=1, limit=1,
                   snapshot_token=first_page["snapshot_token"])
    assert last["items"][0]["document_id"] == documents["03"]["id"]
    assert last["items"][0]["excerpt"] == "Straße。"
    assert not last["page"]["has_more"] and last["scan"]["partial"]


@pytest.mark.parametrize("request_body", [
    {"q": "  "},
    {"q": "字" * 161},
    {"q": "剧情", "offset": -1},
    {"q": "剧情", "offset": 1},
    {"q": "剧情", "limit": 51},
    {"q": "剧情", "limit": True},
    {"q": "剧情", "scope": "unknown"},
    {"q": "剧情", "snapshot_token": "invalid"},
])
def test_invalid_source_search_requests_fail_validation(owner, request_body):
    project = _project(owner)
    response = owner.post(_search_path(project), json=request_body)
    assert response.status_code == 422
