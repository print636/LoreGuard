from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app import story_source_search
from app.db import DocumentContextRow, DocumentRow, ProjectRow, SessionLocal, engine
from app.main import app
from app.narrative_context import add_context_revision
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


def test_activity_filter_precedes_real_budget_and_keeps_exact_source_cursor(owner, monkeypatch):
    activity, other = "Night-Patrol", "Spring-Parade"
    needle = "铜钟航线"
    history = "巡船停在旧汊。\n铜钟航线仍走外湾。"
    current = "潮灯馆当日巡夜簿。\n铜钟航线改到东汊，备份航标不动。\n潮纹公用标。"
    workspace = owner.get("/api/v1/auth/me").json()["workspace"]["id"]

    def put(db, name, body, *, role="canon", publication="published", key=None,
            state="confirmed", version=1, active=True):
        row = DocumentRow(project_id=project_id, name=name, content=body, version=version, active=active)
        db.add(row)
        db.flush()
        db.add(DocumentContextRow(document_id=row.id, document_role=role, story_scope="global"))
        set_activity(db, row, key, role, publication, state)
        return row

    def set_activity(db, row, key, role="chapter", publication="published", state="confirmed"):
        scope = {"timeline_key": "main", **({"activity_key": key} if key is not None else {})}
        add_context_revision(db, project_id=project_id, document_id=row.id, document_role=role,
                             resolution_state=state, publication_status=publication, scope=scope,
                             origin="explicit", created_by_user_id=None)

    with SessionLocal() as db:
        project_row = ProjectRow(workspace_id=workspace, name="潮灯馆资料检索试用")
        db.add(project_row)
        db.flush()
        project_id = project_row.id
        # All 120 earlier entries are real eligible official sources. Neither
        # current query can pull a document outside that unfiltered window.
        for index in range(120):
            put(db, f"a{index:03}-馆藏.md", "潮纹公用标。" if index in (0, 1) else "潮位记录。",
                key=other if index == 0 else None)
        original = put(db, "z-夜巡路线.md", history, role="chapter", key=activity, active=False)
        target = put(db, "z-夜巡路线.md", current, role="chapter", key=activity, version=2)
        reference = put(db, "b-夜巡参考.md", "仅供图案参考。", role="reference", key=activity)
        put(db, "b-夜巡便笺.md", "铜钟航线或许改了。", role="chapter", publication="draft",
            key=activity, state="unresolved")
        ids = {"original": original.id, "target": target.id, "reference": reference.id}
        db.commit()

    project = {"id": project_id}
    path = _search_path(project)
    prefix = f"/api/v1/projects/{project_id}"
    payload = {"q": needle, "scope": "official", "offset": 0, "limit": 20}
    observations = []

    def call(label, method, route, *, body=None, query=None, expected=200):
        response = owner.request(method, route, json=body, params=query)
        assert response.status_code == expected, response.text
        if route == path:
            assert response.headers["Cache-Control"] == "private, no-store"
        if label:
            observations.append((label, method, route, body, query, response))
        return response.json()

    body_queries = []
    def only_reads(_connection, _cursor, sql, values, _context, _many):
        assert sql.lstrip().upper().startswith("SELECT"), sql
        if "length(documents.content)" in sql:
            body_queries.append(values)

    event.listen(engine, "before_cursor_execute", only_reads)
    try:
        whole = call("whole-project", "POST", path, body=payload)
        assert all(ids["target"] not in values for values in body_queries)
        assert whole["items"] == [] and whole["page"]["total"] == 0
        assert whole["scan"] == {"eligible_documents": 121, "scanned_documents": 120, "partial": True,
                                 "max_documents": 120, "max_characters": 2_000_000}
        assert "activity_key" not in whole
        assert call(None, "POST", path, body={**payload, "activity_key": None}) == whole
        body_queries.clear()
        active_body = {**payload, "activity_key": activity}
        active = call("selected-activity", "POST", path, body=active_body)
        assert len(body_queries) == 2 and all(ids["target"] in values for values in body_queries)
        assert all(ids["reference"] not in values and ids["original"] not in values for values in body_queries)
        assert active["activity_key"] == activity and active["scan"]["partial"] is False
        assert active["scan"]["eligible_documents"] == active["scan"]["scanned_documents"] == 1
        assert active["snapshot_token"] != whole["snapshot_token"]
        [hit] = active["items"]
        assert (hit["document_id"], hit["document_version"], hit["line_number"]) == (ids["target"], 2, 2)
        assert hit["resolution_state"] == "confirmed" and hit["narrative_scope"]["activity_key"] == activity
        assert hit["excerpt"] == current.splitlines()[1] and hit["content_sha256"] == sha256(current.encode()).hexdigest()
        preview = call("selected-preview", "GET", f"{prefix}/documents/{ids['target']}/preview", query={"offset":0,"limit":120})
        assert preview["document"]["content_sha256"] == hit["content_sha256"]
        assert preview["lines"][1] == {"line_number": 2, "text": hit["excerpt"]}
        historical = call("historical-preview", "GET", f"{prefix}/documents/{ids['original']}/preview", query={"offset":0,"limit":120})
        assert historical["document"]["version"] == 1 and historical["lines"][1]["text"] == history.splitlines()[1]
        call("project-metadata", "GET", prefix + "/metadata")
        call("project-documents", "GET", prefix + "/documents")
        call("project-catalog", "GET", "/api/v1/project-catalog")
        empty = call("activity-empty-drafts", "POST", path, body={**active_body, "scope": "drafts"})
        assert empty["activity_key"] == activity and empty["items"] == [] and empty["scan"]["eligible_documents"] == 0
        broad = call(None, "POST", path, body={**active_body, "scope": "all"})
        assert broad["scan"]["eligible_documents"] == 2 and [item["document_id"] for item in broad["items"]] == [ids["target"]]
        scoped_marks = call(None, "POST", path, body={**active_body, "q": "潮纹公用标"})
        assert [item["document_id"] for item in scoped_marks["items"]] == [ids["target"]]
        assert len(call(None, "POST", path, body={**payload, "q": "潮纹公用标"})["items"]) == 2
        absent = call("activity-not-found", "POST", path, body={**payload, "activity_key": activity.lower()}, expected=422)
        assert absent["detail"]["code"] == "source_search_activity_unavailable"
        assert call(None, "POST", path, body={**active_body, "snapshot_token": active["snapshot_token"]}) == active
        for change in ({"activity_key": other}, {"activity_key": None}, {"q": "别的词"}, {"scope": "drafts"}):
            stale = call(None, "POST", path, body={**active_body, **change, "offset":1, "snapshot_token":active["snapshot_token"]}, expected=409)
            assert stale["detail"]["code"] == "source_search_changed"
        with monkeypatch.context() as limited:
            limited.setattr(story_source_search, "MAX_SEARCH_CHARACTERS", len(current)-1)
            partial = call(None, "POST", path, body=active_body)
            assert partial["items"] == [] and partial["scan"]["partial"] is True and partial["scan"]["scanned_documents"] == 0
    finally:
        event.remove(engine, "before_cursor_execute", only_reads)

    with SessionLocal() as db:  # Fixture-only metadata change before another real read.
        set_activity(db, db.get(DocumentRow, ids["target"]), other)
        db.commit()
    stale = call("activity-changed", "POST", path, body={**active_body, "offset":1, "snapshot_token":active["snapshot_token"]}, expected=409)
    assert stale["detail"]["code"] == "source_search_changed"
    assert call(None, "POST", path, body=active_body)["snapshot_token"] != active["snapshot_token"]  # still a reference here
    with SessionLocal() as db:
        row = db.get(DocumentRow, ids["reference"])
        row.active = False
        db.commit()
    moved = call(None, "POST", path, body={**active_body, "snapshot_token":active["snapshot_token"]}, expected=409)
    assert moved["detail"]["code"] == "source_search_changed"
    assert call(None, "POST", path, body=active_body, expected=422)["detail"]["code"] == "source_search_activity_unavailable"
    assert owner.post(path, headers={"X-CSRF-Token":""}, json=active_body).status_code == 403
    with TestClient(app) as outsider:
        assert outsider.post(path, json=active_body).status_code == 401
        outsider.headers.update(_register(outsider, "source-search-other-activity"))
        assert outsider.post(path, json=active_body).status_code == 404

    if os.environ.get("LOREGUARD_CAPTURE_ACTIVITY_SOURCE_SEARCH") == "1":
        output = Path(__file__).resolve().parents[1] / "artifacts/activity-source-search/backend-observed"
        response_dir = output / "responses"
        response_dir.mkdir(parents=True, exist_ok=False)
        index = []
        for label, method, route, request_body, query, response in observations:
            relative = f"responses/{label}.json"
            (output / relative).write_bytes(response.content)
            index.append({"label":label,"method":method,"path":route,"body":request_body,"query":query or {},
                          "response_file":relative,"status":response.status_code,"sha256":sha256(response.content).hexdigest()})
        (output / "http-index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")


@pytest.mark.parametrize("request_body", [
    {"q": "  "},
    {"q": "字" * 161},
    {"q": "剧情", "offset": -1},
    {"q": "剧情", "offset": 1},
    {"q": "剧情", "limit": 51},
    {"q": "剧情", "limit": True},
    {"q": "剧情", "scope": "unknown"},
    {"q": "剧情", "snapshot_token": "invalid"},
    {"q": "剧情", "activity_key": ""},
    {"q": "剧情", "activity_key": " Night-Patrol"},
    {"q": "剧情", "activity_key": "A" * 81},
    {"q": "剧情", "activity_key": False},
])
def test_invalid_source_search_requests_fail_validation(owner, request_body):
    project = _project(owner)
    response = owner.post(_search_path(project), json=request_body)
    assert response.status_code == 422
