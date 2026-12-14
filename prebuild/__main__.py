"""Knowledge base build step

    python3 -m prebuild                      # build data + assets for the site
    python3 -m prebuild --source ../cubesat  # point at a checkout
    python3 -m prebuild --fast               # quick renders while working on the site
    python3 -m prebuild codeowners [--write] # print / write .github/CODEOWNERS
    python3 -m prebuild headers [--write]    # print / insert suggested document headers

Reads the cubesat repository, writes JSON for the static site generator to
site/_data/kb/ and generated files (renders, schematics, models, thumbnails)
to generated/.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time
from pathlib import Path

import yaml

from .cad import Cad, Firmware
from .docs import TYPE_LABELS, Docs
from .github import build_issues, fetch
from .graph import build_graph
from .kicad import KiCad
from .parts import build_parts
from .pdfs import CATEGORIES, Pdfs
from .subsystems import Subsystems
from .util import (
    ROOT,
    Cache,
    GitHistory,
    Out,
    Repo,
    log,
    step,
    warn,
    warnings,
    write_json,
)


def load_config(args) -> tuple[dict, Repo]:
    cfg = yaml.safe_load((ROOT / "kb.config.yml").read_text()) or {}
    src = (
        args.source
        or os.environ.get("KB_SOURCE")
        or cfg.get("source", {}).get("path", "../cubesat")
    )
    path = (ROOT / src).resolve() if not Path(src).is_absolute() else Path(src)

    if not path.is_dir():
        sys.exit(f"source repo not found at {path} (use --source or KB_SOURCE)")

    scfg = cfg.get("source", {})
    repo = Repo(
        path=path,
        slug=os.environ.get("KB_REPO") or scfg.get("repo", "osusat/cubesat"),
        branch=os.environ.get("KB_BRANCH") or scfg.get("branch", "main"),
        ignore=cfg.get("ignore", []),
    )

    return cfg, repo


def build(args) -> None:
    t0 = time.time()
    cfg, repo = load_config(args)
    pdf_mode = (
        args.pdfs
        or os.environ.get("KB_PDFS")
        or cfg.get("pdfs", {}).get("publish", "copy")
    )
    out_dir = ROOT / "generated"

    if out_dir.exists():
        shutil.rmtree(out_dir)

    out = Out(out_dir)
    cache = Cache(ROOT / ".cache")
    data_dir = ROOT / "site/_data/kb"

    step(f"Reading {repo.path}")

    repo.scan()
    git = GitHistory(repo.path)

    log(f"{len(repo.files)} files, commit {git.head[:10] or 'unknown'}")

    subs = Subsystems.load(repo, cfg)

    log(
        f"{len(subs.items)} subsystems from {'the repo' if subs.from_repo else 'the built-in default'}"
    )

    step("Documents and standards")

    docs = Docs(repo, cfg, subs, git, out)
    doc_items = docs.run()

    log(
        f"{len(doc_items)} documents ({sum(d['has_header'] for d in doc_items)} with a header)"
    )

    step("KiCad projects")

    kicad = KiCad(repo, cfg, subs, git, out, cache, pdf_mode, fast=args.fast)
    boards = kicad.run()

    mark_current(boards)

    step("Datasheets and reference PDFs")

    pdfs = Pdfs(repo, cfg, subs, git, out, cache, pdf_mode)
    pdf_items = pdfs.run()

    log(f"{len(pdf_items)} unique PDFs")

    step("Parts catalog")

    parts = build_parts(boards, pdf_items)

    log(
        f"{len(parts)} distinct parts, {sum(1 for p in parts if p['datasheets'])} matched to a datasheet in the repo"
    )

    step("CAD")

    cad = Cad(repo, cfg, subs, git, out, cache, {b["dir"] for b in boards})
    cad_items = cad.run()

    log(f"{len(cad_items)} STEP models")

    step("Firmware")

    fw = Firmware(repo, cfg, subs, git, out, docs.pathmap).run()

    log(f"{len(fw)} firmware projects")

    step("GitHub issues")

    issues = []
    fetched = None

    if cfg.get("github", {}).get("issues", True) and not args.offline:
        raw, fetched = fetch(
            repo.slug, cache.root, cfg.get("github", {}).get("cache_minutes", 60)
        )

        issues = build_issues(raw, subs)

    graph = build_graph(subs, doc_items)

    # where every repo file ends up, so links inside documents keep working
    pathmap = {}
    for m in (kicad.pathmap, cad.pathmap, pdfs.pathmap, docs.pathmap):
        pathmap.update(m)

    for f in fw:
        pathmap.setdefault(f["path"], f"firmware/#{f['id']}")

    # roll-ups per subsystem
    for s in subs.items:
        k = s["key"]
        s["counts"] = {
            "docs": sum(k in d["subsystems"] for d in doc_items),
            "boards": sum(k in b["subsystems"] for b in boards if b["kind"] == "board"),
            "datasheets": sum(k in p["subsystems"] for p in pdf_items),
            "issues": sum(k in i["subsystems"] and not i["is_pr"] for i in issues),
            "good_first": sum(
                k in i["subsystems"] and i["good_first"] and not i["is_pr"]
                for i in issues
            ),
            "reviews": sum(k in i["subsystems"] and i["design_review"] for i in issues),
            "cad": sum(k in c["subsystems"] for c in cad_items),
            "firmware": sum(k in f["subsystems"] for f in fw),
        }

        info = next(
            (
                d
                for d in doc_items
                if d["type"] == "subsystem-info" and k in d["subsystems"]
            ),
            None,
        )

        s["info_doc"] = info["url"] if info else None
        s["summary"] = info["summary"] if info else ""
        s["exists"] = (
            any(f.startswith(p.split("*")[0]) for p in s["paths"] for f in repo.files)
            if s["paths"]
            else False
        )

    health = build_health(subs, doc_items, boards, pdf_items, parts, issues, graph)
    build_info = {
        "built": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "commit": git.head,
        "commit_short": git.head[:7],
        "commit_date": git.head_date[:10],
        "commit_url": (
            f"https://github.com/{repo.slug}/commit/{git.head}" if git.head else None
        ),
        "repo": repo.slug,
        "repo_url": f"https://github.com/{repo.slug}",
        "branch": repo.branch,
        "kicad": kicad.version,
        "pdf_mode": pdf_mode,
        "issues_fetched": fetched,
        "subsystems_file": cfg.get("subsystems_file", "governance/subsystems.yml"),
        "subsystems_from_repo": subs.from_repo,
        "seconds": round(time.time() - t0),
        "site": cfg.get("site", {}),
        "type_labels": TYPE_LABELS,
        "pdf_categories": CATEGORIES,
        "contributing_doc": docs.pathmap.get(
            cfg.get("onboarding", {}).get("contributing_doc", "")
        ),
        "new_issue": f"https://github.com/{repo.slug}/issues/new/choose",
        "subsystems_edit": f"https://github.com/{repo.slug}/{'edit' if subs.from_repo else 'new'}/{repo.branch}/"
        + (
            cfg.get("subsystems_file", "governance/subsystems.yml")
            if subs.from_repo
            else "governance"
        ),
    }

    step("Writing data")

    if data_dir.exists():
        shutil.rmtree(data_dir)

    for name, data in {
        "build": build_info,
        "subsystems": subs.items,
        "docs": doc_items,
        "boards": boards,
        "datasheets": pdf_items,
        "parts": parts,
        "cad": cad_items,
        "firmware": fw,
        "issues": issues,
        "graph": graph,
        "health": health,
        "pathmap": pathmap,
    }.items():
        write_json(data_dir / f"{name}.json", data)

    write_json(out_dir / "api/subsystems.json", subs.public_json())

    (out_dir / "api/CODEOWNERS").write_text(subs.codeowners())

    write_json(data_dir / "warnings.json", warnings())

    print(f"\nDone in {round(time.time() - t0)}s with {len(warnings())} warnings.")


def _vkey(v: str | None) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")) or (0,)


def mark_current(boards: list[dict]) -> None:
    """Flag each subsystem's current main boards (shown on the home page):
    newest version only, inside a hardware/ folder (not accessories),
    and only the largest of NU size variants (1U/2U/3U).
    """
    for b in boards:
        b["current"] = False

    main = [
        b for b in boards if b["kind"] == "board" and "hardware" in b["dir"].split("/")
    ]

    by_sub: dict = {}

    for b in main:
        by_sub.setdefault(b["subsystem"], []).append(b)

    for group in by_sub.values():
        newest = max(_vkey(b["version"]) for b in group)
        group = [b for b in group if _vkey(b["version"]) == newest]
        sized = [
            b for b in group if re.fullmatch(r"\d+u", b["dir"].rsplit("/", 1)[-1], re.I)
        ]

        if sized:
            biggest = max(sized, key=lambda b: int(b["dir"].rsplit("/", 1)[-1][:-1]))
            group = [b for b in group if b not in sized or b is biggest]

        for b in group:
            b["current"] = True


def build_health(subs, docs, boards, pdfs, parts, issues, graph) -> dict:
    by_id = {p["id"]: p for p in pdfs}

    return {
        "no_delegates": [s["key"] for s in subs.items if not s["delegates"]],
        "docs_without_header": [d["url"] for d in docs if not d["has_header"]],
        "interfaces_without_icd": [e["id"] for e in graph["edges"] if not e["icd"]],
        "boards_without_renders": [
            b["url"] for b in boards if b["has_pcb"] and not b["renders"]
        ],
        "unused_datasheets": [
            p["id"] for p in pdfs if p["category"] == "datasheet" and not p["used_on"]
        ],
        "parts_without_datasheet": [
            p["id"]
            for p in parts
            if not p["minor"]
            and not p["datasheets"]
            and not p["datasheet_url"]
            and p["kind"] in ("IC", "module", "transistor", "connector")
        ],
        "issues_without_subsystem": [
            i["number"] for i in issues if not i["subsystems"] and not i["is_pr"]
        ],
    }


def codeowners(args) -> None:
    cfg, repo = load_config(args)
    subs = Subsystems.load(repo, cfg)
    text = subs.codeowners()

    if args.write:
        dst = repo.abs(".github/CODEOWNERS")
        dst.parent.mkdir(exist_ok=True)
        dst.write_text(text)

        print(f"wrote {dst}")
    else:
        print(text)


def headers(args) -> None:
    cfg, repo = load_config(args)
    repo.scan()
    git = GitHistory(repo.path)
    subs = Subsystems.load(repo, cfg)
    out = Out(ROOT / ".cache/tmp-out")

    for d in Docs(repo, cfg, subs, git, out).run():
        if d["has_header"]:
            continue

        if args.write:
            p = repo.abs(d["path"])
            p.write_text(d["suggested_header"] + "\n" + p.read_text())

            print(f"added header: {d['path']}")
        else:
            print(f"# {d['path']}\n{d['suggested_header']}")


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="prebuild",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "command",
        nargs="?",
        default="build",
        choices=["build", "codeowners", "headers"],
    )
    ap.add_argument("--source", help="path to the cubesat checkout")
    ap.add_argument(
        "--pdfs",
        choices=["copy", "link"],
        help="copy PDFs onto the site, or link to GitHub",
    )
    ap.add_argument(
        "--fast", action="store_true", help="low quality renders (quick previews)"
    )
    ap.add_argument("--offline", action="store_true", help="skip GitHub issues")
    ap.add_argument(
        "--write",
        action="store_true",
        help="codeowners/headers: write into the source repo",
    )
    args = ap.parse_args()
    {"build": build, "codeowners": codeowners, "headers": headers}[args.command](args)


if __name__ == "__main__":
    main()
