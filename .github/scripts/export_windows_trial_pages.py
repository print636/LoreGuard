"""Pack only the successful, public production dist of the one-shot trial push."""
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import zipfile

BASE = "c12b6207229692c3f86e51155a1267594843ebc8"
BASE_TREE = "b71ad7b1b214d9235f79f1c211d0a2e47c547725"
FRONT = "e598fcab5630cb64e134e363a4ad46a95bfdc342"
LOCK = "6f13388aa7811ea33b3f7eb3895d54a26708f420aa7ef373352bfc3064070add"
REF = "refs/heads/codex/windows-trial-pages-c12b6207"
SCRIPT = ".github/scripts/export_windows_trial_pages.py"
FILES = {"M\t.github/workflows/ci.yml", f"A\t{SCRIPT}"}
BUILD = "tsc && vite build"
ROOT_ENV_EXAMPLES = {
    ".env.example": "b63ba1780a366eeb47a5b25d7ed19a7998291beb",
    ".env.production.example": "7ed321e68bc16a5e3e53daa3fde4ae17304ca50f",
}
ASSET = re.compile(r"assets/[A-Za-z0-9_][A-Za-z0-9_-]{0,100}-[A-Za-z0-9_-]{6,30}\.(js|css)")
GUIDES = {
    "guides/author-trial.html": "bc84c3ae69317ae35341cb2695d60f9098597a62460165bec8e37bf7db26c349",
    "guides/example-review-report.html": "f342c4908786fa07d0a5ea4b0b896d975019dbb1a7bf8fd93a5e40cc73d2044b",
    "guides/tide-lantern-manuscripts.zip": "197690a501b665fb7bd7261dfd3014abedba125847ae55b674099e2c4935176b",
}
ZIP = "loreguard-windows-trial-pages.zip"
MARKER = "loreguard-windows-trial-pages-before-build.json"
LIMIT = 8 * 1024 * 1024


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(value):
    return sha256(value).hexdigest()


def encode(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=True, indent=2) + "\n").encode()


def scope(env):
    need(all(env.get(k) == v for k, v in {
        "GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted",
        "GITHUB_REPOSITORY": "print636/LoreGuard", "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": REF, "GITHUB_RUN_ATTEMPT": "1", "GITHUB_JOB": "test",
    }.items()), "only the reviewed first trial-branch push may export")
    need(re.fullmatch(r"[a-f0-9]{40}", env.get("GITHUB_SHA", "")) and
         re.fullmatch(r"[1-9][0-9]{0,19}", env.get("GITHUB_RUN_ID", "")), "missing run identity")
    need(not any(k.startswith("VITE_") for k in env) and env.get("NODE_ENV", "production") == "production",
         "unexpected frontend build environment")


def creation(event, env):
    need(type(event) is dict and event.get("created") is True and event.get("forced") is False
         and event.get("deleted") is False and event.get("before") == "0" * 40
         and event.get("after") == env["GITHUB_SHA"] and event.get("ref") == REF,
         "only a new unforced trial branch at the exact checkout may export")


def stat_id(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def plain(path, directory=False):
    s = path.lstat()
    need(not getattr(s, "st_file_attributes", 0) & 0x400 and
         (stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink == 1),
         "unexpected file type or link")
    return s


def checked_bytes(path):
    before = plain(path)
    need(0 < before.st_size <= LIMIT, "invalid asset size")
    # O_NOFOLLOW also closes the lstat/open gap on the hosted Linux runner.
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as f:
        need(stat.S_ISREG(os.fstat(f.fileno()).st_mode) and stat_id(os.fstat(f.fileno())) == stat_id(before),
             "asset changed before read")
        data = f.read(LIMIT + 1)
        need(len(data) == before.st_size and stat_id(os.fstat(f.fileno())) == stat_id(before), "asset changed")
    need(stat_id(plain(path)) == stat_id(before), "asset changed after read")
    return data


class Entry(HTMLParser):
    ATTRS = {"html": {"lang"}, "head": set(), "meta": {"charset", "name", "content"},
             "title": set(), "body": set(), "div": {"id"},
             "script": {"type", "src", "crossorigin"}, "link": {"rel", "href", "crossorigin"}}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs = []
        self.modules = 0
        self.roots = 0
        self.in_script = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        need(tag in self.ATTRS and len(values) == len(attrs) and set(values) <= self.ATTRS[tag],
             "unexpected index tag or attribute")
        if tag == "div" and values.get("id") == "root":
            self.roots += 1
        if tag == "script":
            need(not self.in_script and values.get("type") == "module", "unexpected index script")
            self.in_script = True
            self.modules += 1
            url, extension = values.get("src"), ".js"
        elif tag == "link":
            rel = values.get("rel")
            need(rel in ("stylesheet", "modulepreload"), "unexpected index link")
            url, extension = values.get("href"), ".css" if rel == "stylesheet" else ".js"
        else:
            return
        need(type(url) is str and url.startswith("/") and url.endswith(extension) and ASSET.fullmatch(url[1:]),
             "unsafe or unbuilt index asset reference")
        self.refs.append(url[1:])

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False

    def handle_data(self, data):
        need(not self.in_script or not data.strip(), "inline index script")


def collect(dist):
    plain(dist, directory=True)
    root_names = set()
    for p in dist.iterdir():
        need(len(root_names) < 3 and p.name in {"index.html", "assets", "guides"}, "unexpected dist root entry")
        root_names.add(p.name)
    need(len(root_names) == 3, "missing dist root entry")
    paths = ["index.html"]
    for folder in ("assets", "guides"):
        d = dist / folder
        plain(d, directory=True)
        for p in d.iterdir():
            need(len(paths) < 256, "too many dist entries")
            paths.append(f"{folder}/{p.name}")
    assets = {k for k in paths if k.startswith("assets/")}
    need(assets and all(ASSET.fullmatch(k) for k in assets) and set(paths) - assets == {"index.html", *GUIDES}
         and len({k.casefold() for k in paths}) == len(paths), "unexpected dist path")
    data = {}
    total = 0
    for name in sorted(paths):
        v = checked_bytes(dist / name)
        total += len(v)
        need(total <= 32 * 1024 * 1024, "dist byte budget")
        data[name] = v
    need(all(digest(data[k]) == v for k, v in GUIDES.items()), "public guide was modified")
    page = Entry()
    page.feed(data["index.html"].decode("utf-8", "strict"))
    page.close()
    need(page.modules == page.roots == 1 and not page.in_script and set(page.refs) <= assets,
         "incomplete production entry")
    return data


def package(dist, target, identity):
    data = collect(dist)
    files = [{"path": name, "bytes": len(v), "sha256": digest(v)} for name, v in data.items()]
    manifest = encode({"schema": 1, "scope": "public-static-pages-only", "build": identity,
                       "file_list_sha256": digest(encode(files)), "files": files})
    entries = {"manifest.json": manifest, **{"dist/" + name: v for name, v in data.items()}}
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED) as z:
        for name, value in entries.items():
            z.writestr(name, value)
    with zipfile.ZipFile(target) as z:
        need(z.namelist() == list(entries) and all(z.read(name) == value for name, value in entries.items()),
             "zip readback failed")
    return digest(manifest)


def call(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, stderr=subprocess.DEVNULL, timeout=15).decode("ascii").strip()


def build_identity(env, front):
    scope(env)
    git = lambda *a: call("git", *a)
    head = git("rev-parse", "HEAD")
    need(head == env["GITHUB_SHA"] and git("rev-list", "--parents", "-n", "1", head).split() == [head, BASE],
         "wrong candidate checkout or parent")
    need(git("rev-parse", f"{BASE}^{{tree}}") == BASE_TREE and git("rev-parse", "HEAD:frontend") == FRONT
         and set(git("diff", "--name-status", "--no-renames", BASE, head).splitlines()) == FILES,
         "unexpected tracked source change")
    need(not git("status", "--porcelain", "--untracked-files=no")
         and not git("ls-files", "--others", "--exclude-standard", "--", "frontend"),
         "checkout contains unexpected changes")
    for root in (Path.cwd(), front):
        for p in root.iterdir():
            if p.name == ".env" or p.name.startswith(".env."):
                need(root != front and p.name in ROOT_ENV_EXAMPLES, "dotenv would alter frontend build")
                plain(p)
                need(git("rev-parse", "HEAD:" + p.name) == ROOT_ENV_EXAMPLES[p.name], "unexpected dotenv example")
    need(digest((front / "pnpm-lock.yaml").read_bytes()) == LOCK
         and json.loads((front / "package.json").read_bytes())["scripts"]["build"] == BUILD, "build input drift")
    node, pnpm = call("node", "--version", cwd=front), call("pnpm", "--version", cwd=front)
    need(re.fullmatch(r"v22\.[0-9]+\.[0-9]+", node) and pnpm == "11.19.0", "unsupported build tool version")
    return {"repository": env["GITHUB_REPOSITORY"], "ref": REF, "commit": head, "tree": git("rev-parse", "HEAD^{tree}"),
            "source_main_commit": BASE, "source_main_tree": BASE_TREE, "frontend_tree": FRONT, "pnpm_lock_sha256": LOCK,
            "run_id": env["GITHUB_RUN_ID"], "attempt": 1, "job": "test", "node": node, "pnpm": pnpm,
            "command": "pnpm run build", "package_script": BUILD, "mode": "production"}


def main():
    need(len(sys.argv) == 2 and sys.argv[1] in ("before", "after") and sys.platform == "linux", "unsupported entry")
    need(Path.cwd() == Path(os.environ["GITHUB_WORKSPACE"]), "not the hosted workspace")
    front = Path.cwd() / "frontend"
    plain(front, directory=True)
    tmp = Path(os.environ["RUNNER_TEMP"])
    need(tmp.is_absolute() and tmp.resolve() == tmp, "ambiguous runner temporary path")
    plain(tmp, directory=True)
    scope(os.environ)
    event = Path(os.environ["GITHUB_EVENT_PATH"])
    need(event.is_absolute() and event.resolve() == event and event.is_relative_to(tmp), "ambiguous runner event path")
    creation(json.loads(checked_bytes(event)), os.environ)
    identity = build_identity(os.environ, front)
    if sys.argv[1] == "before":
        # A fresh output is required; even dangling links count as existing.
        need(not os.path.lexists(front / "dist") and not os.path.lexists(tmp / ZIP), "dist or ZIP already exists")
        with (tmp / MARKER).open("xb") as f:
            f.write(encode(identity))
    else:
        need(os.environ.get("LOREGUARD_BUILD_STEP") == "success" and checked_bytes(tmp / MARKER) == encode(identity),
             "missing exact prebuild or successful standard build")
        print("WINDOWS_TRIAL_PAGES_SEALED", package(front / "dist", tmp / ZIP, identity))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError, zipfile.BadZipFile):
        print("Windows trial pages not exported: preflight or artifact validation failed.", file=sys.stderr)
        raise SystemExit(1)
