"""The public author guide may only carry the selected original manuscript bytes."""
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "frontend" / "public" / "guides"
ZIP = PUBLIC / "tide-lantern-manuscripts.zip"
FILES = {
    "01-潮灯馆设定.md": "01-lantern-rules.md",
    "02-主线-馆门开锁.md": "02-main-history.md",
    "03-潮灯夜巡旧章.md": "03-lantern-watch-history.md",
    "04-春汐巡游旧章.md": "04-spring-parade-history.md",
    "05-潮灯夜巡晚班.md": "05-lantern-watch-draft.md",
    "06-待作者确认的一页.md": "06-pending-note.md",
    "04-春汐巡游旧章-回传.md": "04-spring-parade-revised.md",
    "05-潮灯夜巡晚班-回传.md": "05-lantern-watch-revised.md",
}


def test_trial_zip_only_has_the_exact_original_eight_files():
    with ZipFile(ZIP) as archive:
        assert archive.testzip() is None
        assert archive.namelist() == list(FILES)
        for packaged, original in FILES.items():
            assert archive.read(packaged) == (ROOT / "examples" / "activity-review" / original).read_bytes()


def test_static_guide_is_read_only_and_downloads_same_repository_package():
    class Guide(HTMLParser):
        def __init__(self):
            super().__init__()
            self.links = []
            self.source_sha = None

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            assert tag not in {"form", "script", "iframe", "object"}
            assert not any(name.startswith("on") or name in {"src", "srcset", "formaction"} for name in attrs)
            if tag == "a":
                self.links.append((attrs["href"], "download" in attrs))
            if tag == "meta" and attrs.get("name") == "generator-source-sha256":
                assert self.source_sha is None
                self.source_sha = attrs["content"]

    markdown = ROOT / "docs" / "author-trial.md"
    guide = Guide()
    guide.feed((PUBLIC / "author-trial.html").read_text(encoding="utf-8"))
    assert guide.source_sha == sha256(markdown.read_bytes()).hexdigest()
    assert guide.links == [("../app", False), ("./tide-lantern-manuscripts.zip", True)]
    assert f"](../frontend/public/guides/{ZIP.name})" in markdown.read_text(encoding="utf-8")
    assert "[剧情策划试用入口](author-trial.md)" in (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
