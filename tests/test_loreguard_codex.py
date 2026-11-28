"""Local handoff contracts; the real Codex model is never invoked in this suite."""
import json
import stat
from pathlib import Path
from subprocess import CompletedProcess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from scripts import loreguard_codex as handoff


STALE = "她在旧稿沿用红章，向石桥告别。\n"
CURRENT = "第一章\n\n她在当前稿改用墨章，并把纸鹤收进口袋。\r\n"
DRAFT = "第一章\n\n她在当前稿把墨章交给守桥人，并把纸鹤收进口袋。\r\n"
TARGET = "001-渡桥.md"


def make_packet(path, *, member=TARGET, body=STALE):
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for filename, heading in handoff.PACKET_MARKERS.items():
            archive.writestr(filename, f"{heading}\n\n冻结审查：请核对交接。")
        archive.writestr(member, body)
    return path


@pytest.fixture
def case(tmp_path, monkeypatch):
    packet = make_packet(tmp_path / "packet.zip")
    working = tmp_path / "当前稿.md"
    working.write_bytes(CURRENT.encode())
    output = tmp_path / "修订稿.md"
    profile = tmp_path / "codex-home"
    profile.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(profile))
    monkeypatch.setenv("OPENAI_API_KEY", "test-only-not-sent")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setattr(handoff, "find_codex", lambda _path: tmp_path / "fake-codex")
    args = ["draft", str(packet), "--target", TARGET, "--working-copy", str(working),
            "--instruction", "把墨章交给守桥人", "--output", str(output)]
    return packet, working, output, profile, args


def test_inspection_and_refused_inputs_never_start_codex(case, monkeypatch, capsys):
    packet, working, output, profile, args = case

    def forbidden(*_args, **_kwargs):
        pytest.fail("Codex started before local checks")

    monkeypatch.setattr(handoff.subprocess, "run", forbidden)
    assert handoff.main(["inspect", str(packet)]) == 0
    info = capsys.readouterr().out
    assert TARGET in info and "修订任务.md" in info and "资料目录.md" in info
    assert "红章" not in info
    assert handoff.main(args) == 2
    wrong_target = args.copy()
    wrong_target[3] = "修订任务.md"
    assert handoff.main([*wrong_target, "--run"]) == 2
    (profile / "AGENTS.md").write_text("Test-only instruction; never sent.")
    assert handoff.main([*args, "--run"]) == 2
    assert "全局 AGENTS" in capsys.readouterr().err
    working.write_bytes(b"x" * handoff.MAX_UTF8_BYTES)
    assert handoff.main([*args, "--run"]) == 2
    assert "96 KiB" in capsys.readouterr().err
    output.write_bytes(b"existing")
    assert handoff.main([*args, "--run"]) == 2
    assert output.read_bytes() == b"existing"


@pytest.mark.parametrize("defect", ["path", "symlink", "binary", "budget"])
def test_invalid_archives_are_not_read_as_a_revision_packet(tmp_path, defect):
    member = TARGET
    body = STALE
    if defect == "path":
        member = "../" + TARGET
    elif defect == "symlink":
        member = ZipInfo(TARGET)
        member.create_system = 3
        member.external_attr = (stat.S_IFLNK | 0o777) << 16
    elif defect == "binary":
        body = b"\x00\x01"
    else:
        # Compression makes archive bytes tiny but expands beyond the input budget.
        body = b"x" * handoff.MAX_UTF8_BYTES
    packet = make_packet(tmp_path / "invalid.zip", member=member, body=body)
    with pytest.raises(handoff.HandoffError):
        handoff.read_packet(packet)
    assert not (tmp_path.parent / TARGET).exists()


def response_stub(response: dict, *, collide=None):
    def fake_run(command, **kwargs):
        assert command[1:7] == ["--ask-for-approval", "never", "exec", "--sandbox", "read-only", "--skip-git-repo-check"]
        assert "--ignore-user-config" in command and "--ephemeral" in command
        assert all(feature in command for feature in ("shell_tool", "hooks", "computer_use", "plugins"))
        assert command[-1] == "-" and kwargs["shell"] is False
        assert kwargs["stdout"] == kwargs["stderr"] == handoff.subprocess.DEVNULL
        assert "OPENAI_API_KEY" not in kwargs["env"] and "OPENAI_BASE_URL" not in kwargs["env"]
        cwd = kwargs["cwd"]
        schema_path = Path(command[command.index("--output-schema") + 1])
        assert list(cwd.iterdir()) == [schema_path]
        assert json.loads(schema_path.read_text())["additionalProperties"] is False
        assert Path(command[command.index("--cd") + 1]) == cwd
        assert all("当前稿.md" not in argument and "packet.zip" not in argument for argument in command)
        payload = kwargs["input"].decode().removeprefix(handoff.PROMPT)
        assert len(kwargs["input"]) <= handoff.MAX_UTF8_BYTES
        data = json.loads(payload)
        assert data["target"] == TARGET and data["working_copy"] == CURRENT
        assert data["revision_goal"] == "把墨章交给守桥人"
        assert {item["name"]: item["text"] for item in data["frozen_context"]}[TARGET] == STALE
        Path(command[command.index("--output-last-message") + 1]).write_text(json.dumps(response), encoding="utf-8")
        if collide is not None:
            collide.write_bytes(b"existing created during run")
        return CompletedProcess(command, 0)

    return fake_run


def test_draft_uses_only_selected_inputs_and_never_overwrites(case, monkeypatch, capsys):
    packet, working, output, _profile, args = case
    original = packet.read_bytes()
    calls = []
    reply = {"status": "revised", "draft": DRAFT, "note": "私有故事说明不得输出"}
    fake = response_stub(reply)

    def record(command, **kwargs):
        calls.append(kwargs["cwd"])
        return fake(command, **kwargs)

    monkeypatch.setattr(handoff.subprocess, "run", record)
    assert handoff.main([*args, "--run"]) == 0
    assert len(calls) == 1 and not calls[0].exists()
    assert output.read_bytes() == DRAFT.encode()
    assert packet.read_bytes() == original and working.read_bytes() == CURRENT.encode()
    out = capsys.readouterr()
    assert "纸鹤" not in out.out and "私有故事" not in out.out
    output.unlink()
    monkeypatch.setattr(handoff.subprocess, "run", response_stub(reply, collide=output))
    assert handoff.main([*args, "--run"]) == 2
    assert output.read_bytes() == b"existing created during run"
    assert not list(output.parent.glob(".loreguard-*.tmp"))


@pytest.mark.parametrize("reply", [
    {"status": "needs_context", "draft": "", "note": "证据不足"},
    {"status": "revised", "draft": STALE, "note": "原样退回旧稿"},
    {"status": "revised", "draft": CURRENT, "note": "没有修改"},
    {"status": "revised", "draft": "```markdown\n封装的内容\n```", "note": ""},
    {"status": "revised", "draft": DRAFT, "note": "", "unexpected": "不受信任字段"},
])
def test_invalid_or_unusable_codex_result_never_produces_a_draft(case, monkeypatch, reply):
    _packet, _working, output, _profile, args = case
    monkeypatch.setattr(handoff.subprocess, "run", response_stub(reply))
    assert handoff.main([*args, "--run"]) == 2
    assert not output.exists()
