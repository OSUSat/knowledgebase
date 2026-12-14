"""Small helpers shared by every part of the build step."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent  # the knowledgebase repo


# --------------------------------------------------------------------------- logging

_warnings: list[dict] = []


def log(msg: str) -> None:
    print(f"  {msg}", flush=True)


def step(msg: str) -> None:
    print(f"\n▸ {msg}", flush=True)


def warn(msg: str, area: str = "build", path: str | None = None) -> None:
    """Record a problem. Warnings end up on the site's build health page."""
    _warnings.append({"area": area, "message": msg, "path": path})
    print(f"  ! {msg}", file=sys.stderr, flush=True)


def warnings() -> list[dict]:
    return list(_warnings)


# --------------------------------------------------------------------------- text


def slugify(text: str) -> str:
    text = text.lower().replace("&", " and ").replace("+", " plus ")
    text = re.sub(r"[^a-z0-9]+", "-", text)

    return text.strip("-") or "item"


def humanize(name: str) -> str:
    """battery_contact_l -> Battery contact L, test-board -> Test board."""
    words = re.split(r"[_\-\s]+", name)
    out = []

    for i, w in enumerate(words):
        if not w:
            continue

        if len(w) <= 2 or re.search(r"\d", w) or w.isupper():
            out.append(w.upper())
        else:
            out.append(w.capitalize() if i == 0 else w.lower())

    return " ".join(out)


def norm_part(text: str) -> str:
    """Normalise a part number for matching: LTC4162-L -> LTC4162L."""
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def unique_slug(base: str, taken: set[str]) -> str:
    slug, n = base, 2

    while slug in taken:
        slug = f"{base}-{n}"
        n += 1

    taken.add(slug)

    return slug


# --------------------------------------------------------------------------- files


def sha1_file(path: Path, extra: str = "") -> str:
    h = hashlib.sha1(extra.encode())

    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)

    return h.hexdigest()


def sha1_text(*parts: str) -> str:
    h = hashlib.sha1()

    for p in parts:
        h.update(p.encode())

    return h.hexdigest()


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"

        n /= 1024

    return f"{n} B"


def glob_match(rel: str, pattern: str) -> bool:
    """fnmatch where ** may also match zero directories."""
    if fnmatch.fnmatch(rel, pattern):
        return True

    if "**/" in pattern and fnmatch.fnmatch(rel, pattern.replace("**/", "")):
        return True

    if pattern.endswith("/**") and rel == pattern[:-3]:
        return True

    return False


@dataclass
class Repo:
    """The source repository being documented."""

    path: Path
    slug: str  # owner/name on GitHub
    branch: str
    ignore: list[str]
    files: list[str] = field(
        default_factory=list
    )  # every non-ignored file, posix, relative

    def scan(self) -> None:
        out = []

        for dirpath, dirnames, filenames in os.walk(self.path):
            rel_dir = os.path.relpath(dirpath, self.path)
            rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            keep = []

            for d in dirnames:
                rd = f"{rel_dir}/{d}" if rel_dir else d

                if d == ".git" or self.ignored(rd + "/x"):
                    continue

                keep.append(d)

            dirnames[:] = sorted(keep)

            for fn in sorted(filenames):
                rf = f"{rel_dir}/{fn}" if rel_dir else fn

                if not self.ignored(rf):
                    out.append(rf)

        self.files = out

    def ignored(self, rel: str) -> bool:
        return any(glob_match(rel, p) for p in self.ignore)

    def abs(self, rel: str) -> Path:
        return self.path / rel

    def blob_url(self, rel: str) -> str:
        return f"https://github.com/{self.slug}/blob/{self.branch}/{quote_path(rel)}"

    def tree_url(self, rel: str) -> str:
        return f"https://github.com/{self.slug}/tree/{self.branch}/{quote_path(rel)}"

    def raw_url(self, rel: str) -> str:
        return f"https://raw.githubusercontent.com/{self.slug}/{self.branch}/{quote_path(rel)}"

    def edit_url(self, rel: str) -> str:
        return f"https://github.com/{self.slug}/edit/{self.branch}/{quote_path(rel)}"


def quote_path(rel: str) -> str:
    from urllib.parse import quote

    return quote(rel, safe="/")


def top_dir(rel: str) -> str:
    return rel.split("/", 1)[0]


def parent(rel: str) -> str:
    return str(PurePosixPath(rel).parent)


# --------------------------------------------------------------------------- git


class GitHistory:
    """Last-changed date and authors for every file, from one `git log` pass."""

    def __init__(self, repo: Path):
        self.updated: dict[str, str] = {}
        self.authors: dict[str, list[str]] = {}
        self.head = ""
        self.head_date = ""

        try:
            self.head = run(["git", "-C", str(repo), "rev-parse", "HEAD"]).strip()
            self.head_date = run(
                ["git", "-C", str(repo), "log", "-1", "--format=%cI"]
            ).strip()
            out = run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "log",
                    "--name-only",
                    "--no-merges",
                    "--format=@@%cI\t%an",
                ]
            )
        except Exception as e:  # not a git checkout: fine, dates come from mtime
            warn(f"git history unavailable ({e})", "git")

            return

        date = author = ""

        for line in out.splitlines():
            if line.startswith("@@"):
                date, _, author = line[2:].partition("\t")

                continue

            if not line.strip():
                continue

            self.updated.setdefault(line, date[:10])
            lst = self.authors.setdefault(line, [])

            if author and author not in lst:
                lst.append(author)


# --------------------------------------------------------------------------- processes


def run(
    cmd: list[str], cwd: Path | None = None, timeout: int = 600, env: dict | None = None
) -> str:
    res = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, **(env or {})},
    )

    if res.returncode != 0:
        raise RuntimeError(
            f"{cmd[0]} failed ({res.returncode}): {(res.stderr or res.stdout).strip()[-400:]}"
        )

    return res.stdout


def have(tool: str) -> bool:
    return shutil.which(tool) is not None


# --------------------------------------------------------------------------- output


class Out:
    """Where generated assets go. Asset URLs are site-root relative (no leading /)."""

    def __init__(self, root: Path, url_prefix: str = "g"):
        self.root = root
        self.url_prefix = url_prefix
        root.mkdir(parents=True, exist_ok=True)

    def path(self, rel: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)

        return p

    def url(self, rel: str) -> str:
        return f"{self.url_prefix}/{quote_path(rel)}"


class Cache:
    """Content-addressed cache for slow steps (renders, conversions)."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def dir(self, key: str) -> Path:
        return self.root / key[:2] / key

    def get(self, key: str) -> Path | None:
        d = self.dir(key)

        return d if (d / ".ok").exists() else None

    def begin(self, key: str) -> Path:
        d = self.dir(key)

        if d.exists():
            shutil.rmtree(d)

        d.mkdir(parents=True)

        return d

    def done(self, key: str) -> Path:
        d = self.dir(key)
        (d / ".ok").write_text("")

        return d


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str))


def copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)

    if (
        not dst.exists()
        or dst.stat().st_size != src.stat().st_size
        or dst.stat().st_mtime < src.stat().st_mtime
    ):
        shutil.copy2(src, dst)
