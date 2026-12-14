"""Markdown documents and the standards registry (RFC 2, "Standards Registry")."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import PurePosixPath

import yaml

from .util import GitHistory, Out, Repo, copy, humanize, slugify, unique_slug, warn

TYPE_LABELS = {
    "standard": "Standard",
    "design-guideline": "Design guideline",
    "checklist": "Checklist",
    "template": "Template",
    "icd": "ICD",
    "atp": "ATP",
    "trade-study": "Trade study",
    "process": "Process",
    "rfc": "RFC",
    "spec": "Specification",
    "research": "Research",
    "design-review": "Design review",
    "bom": "BOM",
    "guide": "Guide",
    "subsystem-info": "Subsystem info",
    "readme": "Readme",
    "document": "Document",
}
# Order types appear in filters: the ones reviewers use most first.
TYPE_ORDER = list(TYPE_LABELS)

STATUS_WORDS = {
    "approved": "active",
    "active": "active",
    "final": "active",
    "accepted": "active",
    "draft": "draft",
    "unapproved": "draft",
    "proposed": "draft",
    "in review": "draft",
    "superseded": "superseded",
    "deprecated": "superseded",
    "obsolete": "superseded",
}

HEADER_FIELDS = ("title", "type", "subsystems", "status", "authors", "updated")
GENERIC_TITLES = {"subsystem info", "request for comment", "readme", "overview"}


def parse_front_matter(text: str) -> tuple[dict | None, str]:
    if text.startswith("---"):
        m = re.match(r"^---\s*\n(.*?)\n---\s*(\n|$)", text, re.S)

        if m:
            try:
                data = yaml.safe_load(m.group(1)) or {}

                if isinstance(data, dict):
                    return data, text[m.end() :]
            except yaml.YAMLError as e:
                warn(f"front matter does not parse: {e}", "docs")

    return None, text


def meta_lines(body: str) -> dict:
    """'- Author: X' / '- Approval Status: Draft' lines near the top of a document."""
    found = {}

    for line in body.splitlines()[:40]:
        m = re.match(r"^\s*[-*]\s*([A-Za-z][A-Za-z ]{1,30}):\s*(.+?)\s*$", line)

        if m:
            found.setdefault(m.group(1).strip().lower(), m.group(2).strip())

    return found


def parse_date(text: str) -> str | None:
    text = (text or "").strip()

    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass

    return None


def plain(md: str) -> str:
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", md)
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)
    md = re.sub(r"\[\^[^\]]*\]", "", md)
    md = re.sub(r"[*_`>#]+", "", md)
    md = re.sub(r"<[^>]+>", "", md)

    return re.sub(r"\s+", " ", md).strip()


def summary_of(body: str) -> str:
    in_code = False
    para: list[str] = []

    for line in body.splitlines():
        s = line.strip()

        if s.startswith("```"):
            in_code = not in_code
            continue

        if in_code:
            continue

        if not s:
            if para:
                break
            continue

        if s.startswith(("#", "|", "-", "*", "<", "!", ">", "1.", "[^")) or re.match(
            r"^\d+\.", s
        ):
            if para:
                break
            continue

        para.append(s)

    text = plain(" ".join(para))

    if len(text) > 240:
        text = text[:240].rsplit(" ", 1)[0] + "…"

    return text


def strip_title(body: str) -> tuple[str, list[str]]:
    """Remove leading H1(s) that duplicate the page title. Returns (body, removed titles)."""
    removed = []
    lines = body.splitlines()
    i = 0

    while i < len(lines):
        s = lines[i].strip()

        if not s:
            i += 1
            continue

        m = re.match(r"^#\s+(.+?)\s*#*$", s)

        if m and len(removed) < 2:
            removed.append(m.group(1).strip())
            i += 1
            continue

        break

    return "\n".join(lines[i:]), removed


def doc_slug(rel: str) -> str:
    p = PurePosixPath(rel)
    parts = [x for x in p.parent.parts if x != "documentation"]
    stem = p.stem

    if stem.lower() == "readme":
        stem = ""

    segs = [slugify(x) for x in parts] + ([slugify(stem)] if stem else [])

    return "/".join(segs) or "readme"


class Docs:
    def __init__(self, repo: Repo, cfg: dict, subs, git: GitHistory, out: Out):
        self.repo, self.cfg, self.subs, self.git, self.out = repo, cfg, subs, git, out
        self.items: list[dict] = []
        self.pathmap: dict[str, str] = {}  # repo path -> site url

    def candidates(self) -> list[str]:
        dcfg = self.cfg.get("docs", {})
        folders = set(dcfg.get("folders", ["documentation"]))
        out = []

        for rel in self.repo.files:
            if not rel.lower().endswith(".md"):
                continue

            parts = rel.split("/")

            if any(p in folders for p in parts[:-1]):
                out.append(rel)
            elif dcfg.get("include_readmes", True) and parts[-1].lower() == "readme.md":
                out.append(rel)

        return out

    def context_title(self, rel: str, title: str, dtype: str | None = None) -> str:
        """Short names get their subsystem / version: 'r1' -> 'Backplane design review R1'."""
        owners = [
            k
            for k in self.subs.for_path(rel)
            if k not in ("systems", "flight-software")
        ]
        prefix = self.subs.by_key[owners[0]]["short"] if owners else ""
        version = next((p for p in rel.split("/") if re.fullmatch(r"v\d+", p)), "")
        kind = (
            TYPE_LABELS.get(dtype, "").lower() if dtype and dtype != "document" else ""
        )
        lead = " ".join(
            x
            for x in (
                prefix,
                version if version.lower() not in title.lower() else "",
                kind,
            )
            if x
        )

        return f"{lead}: {title}" if kind else f"{lead} {title}".strip()

    def infer_type(self, rel: str) -> str:
        dcfg = self.cfg.get("docs", {})
        p = PurePosixPath(rel)
        by_name = dcfg.get("type_by_name", {})

        for name, t in by_name.items():
            if p.stem.lower() == name.lower():
                return t

        by_folder = dcfg.get("type_by_folder", {})

        for part in reversed(p.parent.parts):
            if part in by_folder:
                return by_folder[part]

        return "document"

    def run(self) -> list[dict]:
        taken: set[str] = set()
        icd_subs: dict[str, set] = {}

        for s in self.subs.items:
            for i in s["interfaces"]:
                if i.get("icd"):
                    icd_subs.setdefault(i["icd"], set()).update({s["key"], i["to"]})

        for rel in self.candidates():
            raw = self.repo.abs(rel).read_text(errors="replace")
            header, body = parse_front_matter(raw)
            header = header or {}
            meta = meta_lines(body)
            body, removed = strip_title(body)
            inferred = []

            # title
            title = header.get("title") or meta.get("title")

            if not title:
                inferred.append("title")
                real = [t for t in removed if t.lower() not in GENERIC_TITLES]
                title = real[0] if real else (removed[0] if removed else None)

                if len(real) == 2:  # "# Project kickoff" + "# EPS Subsystem"
                    title = f"{real[1]}: {real[0]}"

                if not title or title.lower() in GENERIC_TITLES:
                    stem = PurePosixPath(rel).stem

                    if stem.lower() == "readme":
                        stem = PurePosixPath(rel).parent.name or "Repository"

                    title = humanize(stem)

                if PurePosixPath(rel).stem == "subsystem_info":
                    owner = self.subs.for_path(rel)

                    if owner:
                        title = f"{self.subs.by_key[owner[0]]['name']} — subsystem info"

                if " " not in title and re.search(r"[-_]", title):  # "# eps-firmware"
                    title = self.context_title(
                        rel, humanize(PurePosixPath(rel).parent.name)
                    )

                elif len(title) <= 12 and not removed:  # file called r1.md
                    title = self.context_title(rel, title, self.infer_type(rel))

            if not header.get("title") and re.search(
                r"\[[A-Za-z ]+\]", str(title)
            ):  # template placeholders
                title = humanize(PurePosixPath(rel).stem) + " template"
                inferred.append("title")

            # type
            dtype = header.get("type")

            if dtype not in TYPE_LABELS:
                if dtype:
                    warn(f"unknown document type '{dtype}'", "docs", rel)

                inferred.append("type")
                dtype = self.infer_type(rel)

            # subsystems
            subs = header.get("subsystems")
            program_wide = False

            if isinstance(subs, str):
                subs = [subs]

            if subs:
                bad = [s for s in subs if s not in self.subs.by_key and s != "all"]

                for b in bad:
                    warn(f"unknown subsystem '{b}' in header", "docs", rel)

                program_wide = "all" in subs
                subs = [s for s in subs if s in self.subs.by_key]
            else:
                inferred.append("subsystems")
                owners = [k for k in self.subs.for_path(rel) if k != "systems"]

                if owners:
                    subs = owners
                else:
                    subs = sorted(icd_subs.get(rel, set()))
                    subs += [
                        k
                        for k in self.subs.keywords_in(title)
                        if k not in subs and k != "systems"
                    ]

                    if not subs:
                        program_wide = True

                    if rel.startswith("documentation/") and dtype in (
                        "icd",
                        "spec",
                        "rfc",
                        "process",
                        "atp",
                    ):
                        subs = ["systems"] + [s for s in subs if s != "systems"]

            # status
            status = header.get("status")

            if status not in ("draft", "active", "superseded"):
                inferred.append("status")
                word = (meta.get("status") or meta.get("approval status") or "").lower()
                status = next((v for k, v in STATUS_WORDS.items() if k in word), None)

                if not status:
                    status = (
                        "draft"
                        if re.search(r"^\s*status:\s*draft", body, re.I | re.M)
                        else "active"
                    )

            # authors
            authors = header.get("authors")

            if isinstance(authors, str):
                authors = [authors]

            if not authors:
                inferred.append("authors")
                a = meta.get("author") or meta.get("authors")

                if a and "[" not in a:
                    authors = [
                        x.strip() for x in re.split(r",|&| and ", a) if x.strip()
                    ]
                else:
                    authors = self.git.authors.get(rel, [])

            seen_a: set = set()
            authors = [
                x for x in authors if not (x.lower() in seen_a or seen_a.add(x.lower()))
            ]

            # updated
            updated = header.get("updated")

            if isinstance(updated, datetime) or hasattr(updated, "isoformat"):
                updated = updated.isoformat()[:10]

            if not updated:
                inferred.append("updated")
                updated = (
                    self.git.updated.get(rel)
                    or parse_date(meta.get("updated", ""))
                    or parse_date(meta.get("last revised date", ""))
                )

            slug = unique_slug(doc_slug(rel), taken)
            url = f"docs/{slug}/"
            self.pathmap[rel] = url

            # copy images the document uses
            for img in re.findall(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)", body):
                if re.match(r"^[a-z]+:", img) or img.startswith("#"):
                    continue

                target = str(PurePosixPath(rel).parent / img.split("#")[0])
                target = _normpath(target)
                src = self.repo.abs(target)

                if src.is_file():
                    copy(src, self.out.path(f"files/{target}"))
                    self.pathmap[target] = self.out.url(f"files/{target}")

            has_h1 = bool(re.search(r"^#\s", body, re.M))
            words = len(plain(body).split())

            self.items.append(
                {
                    "path": rel,
                    "slug": slug,
                    "url": url,
                    "id": "doc-" + slug.replace("/", "-"),
                    "title": str(title).strip(),
                    "type": dtype,
                    "type_label": TYPE_LABELS.get(dtype, dtype),
                    "subsystems": subs,
                    "program_wide": program_wide,
                    "status": status,
                    "authors": authors,
                    "updated": updated,
                    "summary": header.get("summary") or summary_of(body),
                    "has_header": bool(header),
                    "inferred": inferred,
                    "demote": has_h1,
                    "words": words,
                    "minutes": max(1, round(words / 220)),
                    "body": body,
                    "github": self.repo.blob_url(rel),
                    "edit": self.repo.edit_url(rel),
                    "has_mermaid": "```mermaid" in body,
                    "suggested_header": suggested_header(
                        title, dtype, subs, program_wide, status, authors, updated
                    ),
                }
            )

        order = {t: i for i, t in enumerate(TYPE_ORDER)}
        self.items.sort(key=lambda d: (order.get(d["type"], 99), d["title"].lower()))

        return self.items


def suggested_header(title, dtype, subs, program_wide, status, authors, updated) -> str:
    data = {
        "title": str(title),
        "type": dtype,
        "subsystems": ["all"] if program_wide and not subs else list(subs),
        "status": status,
        "authors": list(authors or []),
        "updated": updated or "",
    }

    return (
        "---\n"
        + yaml.safe_dump(
            data, sort_keys=False, allow_unicode=True, default_flow_style=None
        ).strip()
        + "\n---\n"
    )


def _normpath(p: str) -> str:
    import posixpath

    return posixpath.normpath(p)
