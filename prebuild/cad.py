"""STEP files: mechanical parts and component models, converted for the 3D viewer."""

from __future__ import annotations

import re
import shutil
from pathlib import PurePosixPath

from .util import (
    ROOT,
    Cache,
    GitHistory,
    Out,
    Repo,
    have,
    human_size,
    humanize,
    log,
    run,
    sha1_file,
    slugify,
    unique_slug,
    warn,
)

MODEL_DIRS = {"models", "3dmodels", "3d", "3dshapes", "footprints"}


class Cad:
    def __init__(
        self,
        repo: Repo,
        cfg: dict,
        subs,
        git: GitHistory,
        out: Out,
        cache: Cache,
        board_dirs: set[str],
    ):
        self.repo, self.cfg, self.subs, self.git, self.out, self.cache = (
            repo,
            cfg,
            subs,
            git,
            out,
            cache,
        )
        self.board_dirs = board_dirs
        self.items: list[dict] = []
        self.pathmap: dict[str, str] = {}
        self.gltf = ROOT / "node_modules/.bin/gltf-transform"
        self.can_convert = (
            have("node") and (ROOT / "node_modules/occt-import-js").exists()
        )

        if not self.can_convert:
            warn(
                "STEP conversion needs `npm install` (occt-import-js); CAD is listed without 3D previews",
                "cad",
            )

    def run(self) -> list[dict]:
        by_hash: dict[str, dict] = {}
        taken: set[str] = set()
        max_mb = float(self.cfg.get("cad", {}).get("max_step_mb", 20))

        for rel in self.repo.files:
            if not rel.lower().endswith((".step", ".stp")):
                continue

            p = PurePosixPath(rel)

            if p.stem == "" or p.name.startswith("."):
                continue

            if str(p.parent) in self.board_dirs:
                continue  # a board's STEP export: shown on the board page

            src = self.repo.abs(rel)
            h = sha1_file(src)
            owners = [
                k
                for k in self.subs.for_path(rel)
                if k not in ("systems", "flight-software")
            ]

            loc = {"path": rel, "github": self.repo.blob_url(rel), "subsystems": owners}

            if h in by_hash:
                by_hash[h]["locations"].append(loc)
                by_hash[h]["subsystems"] = list(
                    dict.fromkeys(by_hash[h]["subsystems"] + owners)
                )

                continue

            kind = (
                "component"
                if any(x.lower() in MODEL_DIRS for x in p.parent.parts)
                else "mechanical"
            )

            size = src.stat().st_size
            slug = unique_slug(slugify(p.stem), taken)
            item = {
                "id": f"cad-{slug}",
                "slug": slug,
                "name": p.stem if kind == "component" else humanize(p.stem),
                "kind": kind,
                "size": human_size(size),
                "locations": [loc],
                "subsystems": owners,
                "updated": self.git.updated.get(rel),
                "download": self.repo.raw_url(rel),
                "glb": None,
            }

            if self.can_convert and size <= max_mb * 1024 * 1024:
                item["glb"] = self.convert(src, h, slug)
            elif size > max_mb * 1024 * 1024:
                item["too_big"] = True

            by_hash[h] = item

            self.pathmap[rel] = f"cad/#{item['id']}"
            self.items.append(item)

        self.items.sort(key=lambda c: (c["kind"] != "mechanical", c["name"].lower()))

        return self.items

    def convert(self, src, h: str, slug: str) -> dict | None:
        key = h + "-glb2"
        d = self.cache.get(key)

        if not d:
            d = self.cache.begin(key)
            log(f"converting {src.name}")

            try:
                run(
                    [
                        "node",
                        str(ROOT / "scripts/step2glb.mjs"),
                        str(src),
                        str(d / "raw.glb"),
                    ],
                    timeout=900,
                )

                if self.gltf.exists():
                    run(
                        [
                            str(self.gltf),
                            "optimize",
                            str(d / "raw.glb"),
                            str(d / "model.glb"),
                            "--compress",
                            "quantize",
                            "--texture-compress",
                            "false",
                        ],
                        timeout=900,
                    )
                    (d / "raw.glb").unlink()
                else:
                    (d / "raw.glb").rename(d / "model.glb")

            except Exception as e:
                warn(f"STEP conversion failed: {e}", "cad", str(src))

            self.cache.done(key)

        f = d / "model.glb"

        if not f.exists():
            return None

        shutil.copy2(f, self.out.path(f"cad/{slug}.glb"))

        return {
            "url": self.out.url(f"cad/{slug}.glb"),
            "size": human_size(f.stat().st_size),
        }


class Firmware:
    """Firmware projects: folders called firmware with a build file."""

    BUILD_FILES = (
        "CMakeLists.txt",
        "Makefile",
        "platformio.ini",
        "west.yml",
        "Cargo.toml",
        "meson.build",
    )

    def __init__(
        self, repo: Repo, cfg: dict, subs, git: GitHistory, out: Out, docs_pathmap: dict
    ):
        self.repo, self.cfg, self.subs, self.git, self.out = repo, cfg, subs, git, out
        self.docs_pathmap = docs_pathmap
        self.items: list[dict] = []

    def run(self) -> list[dict]:
        files = set(self.repo.files)
        dirs = sorted(
            {
                str(PurePosixPath(f).parent)
                for f in self.repo.files
                if PurePosixPath(f).parent.name == "firmware"
                and PurePosixPath(f).name in self.BUILD_FILES
            }
        )

        for d in dirs:
            owners = [k for k in self.subs.for_path(d + "/x") if k not in ("systems",)]
            hw = [k for k in owners if k != "flight-software"]
            version = next((p for p in d.split("/") if re.fullmatch(r"v\d+", p)), None)
            title = (
                (self.subs.by_key[hw[0]]["short"] if hw else humanize(d.split("/")[0]))
                + (f" {version}" if version else "")
                + " firmware"
            )
            src = [
                f
                for f in self.repo.files
                if f.startswith(d + "/")
                and f.endswith((".c", ".h", ".cpp", ".hpp", ".rs", ".py"))
            ]
            modules = sorted(
                {f[len(d) + 1 :].split("/")[0] for f in src if "/" in f[len(d) + 1 :]}
            )
            build = next((b for b in self.BUILD_FILES if f"{d}/{b}" in files), None)
            readme = next(
                (
                    self.docs_pathmap[f]
                    for f in (f"{d}/README.md", f"{d}/readme.md")
                    if f in self.docs_pathmap
                ),
                None,
            )
            doxyfile = next(
                (
                    f
                    for f in self.repo.files
                    if f.endswith("/Doxyfile")
                    and f.startswith(d.rsplit("/", 1)[0] + "/")
                ),
                None,
            )
            slug = slugify(title)

            item = {
                "id": f"fw-{slug}",
                "slug": slug,
                "title": title,
                "path": d,
                "subsystems": owners,
                "version": version,
                "build": build,
                "source_files": len(src),
                "modules": modules,
                "has_tests": any(m in ("tests", "test") for m in modules),
                "readme": readme,
                "github": self.repo.tree_url(d),
                "doxyfile": doxyfile,
                "api_docs": None,
                "updated": max((self.git.updated.get(f, "") for f in src), default="")
                or None,
            }

            if doxyfile and self.cfg.get("firmware", {}).get("doxygen", True):
                item["api_docs"] = self.doxygen(doxyfile, slug)

            self.items.append(item)

        return self.items

    def doxygen(self, doxyfile: str, slug: str) -> str | None:
        if not have("doxygen"):
            warn(
                "doxygen is not installed: firmware API docs are skipped (CI installs it)",
                "firmware",
                doxyfile,
            )

            return None

        import subprocess

        src = self.repo.abs(doxyfile)
        outdir = self.out.path(f"api/{slug}/.keep").parent
        conf = (
            src.read_text(errors="replace")
            + f"\nOUTPUT_DIRECTORY={outdir}\nHTML_OUTPUT=.\nGENERATE_LATEX=NO\nQUIET=YES\nWARN_LOGFILE=/dev/null\n"
        )

        try:
            subprocess.run(
                ["doxygen", "-"],
                input=conf,
                text=True,
                cwd=src.parent,
                capture_output=True,
                timeout=900,
                check=True,
            )

        except Exception as e:
            warn(f"doxygen failed: {e}", "firmware", doxyfile)

            return None
        return (
            self.out.url(f"api/{slug}/index.html")
            if (outdir / "index.html").exists()
            else None
        )
