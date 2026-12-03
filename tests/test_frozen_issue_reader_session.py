"""Exercise both frozen issue sources through one ordinary authenticated ASGI client."""

from hashlib import sha256
from http.cookies import SimpleCookie
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import main, service
from app.auth import SESSION_COOKIE
from app.provider import OpenAICompatibleProvider
from tests.test_review_batch import _document, _project, _register, _required_auth


def test_signed_rule_only_review_reads_both_frozen_sources_in_same_author_session(monkeypatch, capsys):
    attempted = []

    def no_outbound(*_args, **_kwargs):
        attempted.append(True)
        raise AssertionError("this rule-only ASGI regression may not send requests")

    monkeypatch.setattr(OpenAICompatibleProvider, "complete", no_outbound)
    # TestClient uses in-process ASGI, not either default network transport.
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_outbound)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_outbound)
    assert not any(
        getattr(main.settings, option)
        for option in (
            "enable_model_extraction", "enable_review_agent", "enable_embeddings",
            "enable_character_consistency", "enable_evidence_investigator",
            "enable_issue_evidence_review",
        )
    )

    first_name = "tide-mirror-opening.md"
    second_name = "tide-mirror-inventory.md"
    first_line = "@fact subject=潮线镜 predicate=镜框材质 value=磨砂铜"
    second_line = "@fact subject=潮线镜 predicate=镜框材质 value=胡桃木"
    first_text = "开馆的人先检查库房的玻璃。\n" + first_line
    second_text = "晚班另开了一页盘点簿。\n\n" + second_line
    live_text = "管理员把复核结果记在新稿页上。\n" + second_line

    with _required_auth(), TestClient(main.app) as author, patch("app.main.dispatch_analysis") as dispatch:
        assert author.get("/api/v1/auth/me").status_code == 401
        author.headers.update(_register(author, "frozen-reader-author"))
        session_cookie = author.cookies.get(SESSION_COOKIE)
        if not session_cookie:
            raise AssertionError("the temporary authenticated session was not issued")

        def assert_original_session(response):
            sent = SimpleCookie(response.request.headers.get("cookie", "")).get(SESSION_COOKIE)
            if sent is None or sent.value != session_cookie:
                raise AssertionError("the request did not carry the original temporary session")

        identity = author.get("/api/v1/auth/me")
        assert identity.status_code == 200
        assert_original_session(identity)
        assert identity.json()["mode"] == "required"
        assert identity.json()["workspace"]["kind"] == "personal"

        project_id = _project(author)["id"]
        history = _document(
            author, project_id, name="tide-mirror-history.md", role="chapter",
            publication="published", content="旧登记册挂在东仓入口。",
        )
        first = _document(
            author, project_id, name=first_name, role="chapter", publication="draft", content=first_text,
        )
        second = _document(
            author, project_id, name=second_name, role="chapter", publication="draft", content=second_text,
        )
        intent = {"mode": "draft_review", "target_document_ids": [first["id"], second["id"]]}
        launch = f"/api/v1/projects/{project_id}/analysis-runs"
        response = author.post(launch + "/input-plan", json=intent)
        assert response.status_code == 200
        assert_original_session(response)
        plan = response.json()
        assert {(item["document_id"], item["document_version"]) for item in plan["targets"]} == {
            (first["id"], 1), (second["id"], 1),
        }
        assert [(item["document_id"], item["document_version"]) for item in plan["backgrounds"]] == [
            (history["id"], 1),
        ]

        response = author.post(
            launch, json={**intent, "expected_review_plan_signature": plan["plan_signature"]},
        )
        assert response.status_code == 202
        assert_original_session(response)
        run_id = response.json()["id"]
        dispatch.assert_called_once_with(run_id)

        current = _document(
            author, project_id, name=first_name, role="chapter", publication="draft",
            content=live_text, replace_document_id=first["id"],
        )
        assert current["id"] != first["id"]
        assert current["version"] == 2 and current["active"] and current["content"] == live_text
        assert current["superseded_document_ids"] == [first["id"]]

        # The real worker gets the persisted signed v1 inputs, not the now-active v2.
        service.execute_analysis(run_id, raise_on_failure=True)
        run_url = f"/api/v1/analysis-runs/{run_id}"
        response = author.get(run_url)
        assert response.status_code == 200
        assert_original_session(response)
        report = response.json()
        assert report["id"] == run_id and report["project_id"] == project_id
        assert report["status"] == "completed" and report["input_snapshot_available"]
        assert (report["prompt_tokens"], report["completion_tokens"]) == (0, 0)
        if main.settings.character_review_requires_opt_in:
            assert report["review_batch"]["character_review_enabled"] is False
        else:
            # Legacy instances expose no per-run role choice.
            assert "character_review_enabled" not in report["review_batch"]
        assert {
            (source["document_id"], source["document_version"], source["batch_role"])
            for source in report["input_documents"]
        } == {(history["id"], 1, "background"), (first["id"], 1, "target"), (second["id"], 1, "target")}

        response = author.get(run_url + "/issues")
        assert response.status_code == 200
        assert_original_session(response)
        issue, = response.json()
        assert issue["report_class"] == "formal" and issue["category"] == "fact_conflict"
        expected = {
            first["id"]: (first_name, first_text, 2, first_line),
            second["id"]: (second_name, second_text, 3, second_line),
        }
        assert len(issue["evidence"]) == 2
        assert {item["document_id"] for item in issue["evidence"]} == expected.keys()
        for index, citation in enumerate(issue["evidence"]):
            name, original, line_number, line_text = expected[citation["document_id"]]
            response = author.get(run_url + "/evidence-preview", params={
                "kind": "issue", "item_id": issue["id"], "evidence_index": index,
            })
            assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
            assert_original_session(response)
            reader = response.json()
            assert reader["run"] == {"id": run_id, "project_id": project_id}
            assert reader["reference"] == {
                "kind": "issue", "item_id": issue["id"], "evidence_index": index,
                "document_id": citation["document_id"], "document_name": name,
                "line_start": line_number, "line_end": line_number, "text": line_text,
            }
            source = reader["source"]
            assert source["source_run_id"] == run_id and source["provenance"] == "run_input"
            assert source["availability"] == "full_context" and source["document_version"] == 1
            assert source["content_sha256"] == sha256(original.encode("utf-8")).hexdigest()
            assert [row["text"] for row in reader["lines"]] == original.splitlines()
            assert [(row["line_number"], row["text"]) for row in reader["lines"] if row["is_evidence"]] == [
                (line_number, line_text),
            ]

        dispatch.assert_called_once_with(run_id)
        assert not attempted

    with capsys.disabled():
        print("P64 ordinary signed review: same-session ASGI HTTP dual frozen-source assertions passed")
