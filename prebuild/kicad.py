"""KiCad projects: renders, 3D models, schematics and BOMs (RFC 2, "Produced artifacts")."""

from __future__ import annotations

import csv
import io
import re
import shutil
from pathlib import Path, PurePosixPath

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
    sha1_text,
    slugify,
    unique_slug,
    warn,
)

# Reference prefix -> what the part is
REF_KINDS = {
    "LOGO": "graphic",
    "FB": "ferrite",
    "TP": "test point",
    "JP": "jumper",
    "MH": "mounting hole",
    "SW": "switch",
    "BT": "battery",
    "NT": "net tie",
    "FID": "fiducial",
    "R": "resistor",
    "C": "capacitor",
    "L": "inductor",
    "D": "diode",
    "Q": "transistor",
    "U": "IC",
    "IC": "IC",
    "J": "connector",
    "P": "connector",
    "Y": "crystal",
    "X": "crystal",
    "F": "fuse",
    "H": "mounting hole",
    "G": "graphic",
    "K": "relay",
    "M": "module",
    "A": "module",
    "E": "antenna",
    "AE": "antenna",
    "S": "switch",
    "T": "transformer",
    "RN": "resistor network",
}

MINOR_KINDS = {
    "resistor",
    "capacitor",
    "inductor",
    "ferrite",
    "test point",
    "jumper",
    "mounting hole",
    "graphic",
    "net tie",
    "fiducial",
}

BOM_FIELDS = (
    "Reference,Value,Footprint,${QUANTITY},${DNP},Datasheet,Description,"
    "MANUFACTURER_PART_NUMBER,MPN,MP,Manufacturer Part Number,MANUFACTURER,Manufacturer,MF,"
    "LCSC PN,LCSC,Digikey,Package"
)

BOM_LABELS = "refs,value,footprint,qty,dnp,datasheet,description,mpn1,mpn2,mpn3,mpn4,mfr1,mfr2,mfr3,lcsc1,lcsc2,digikey,package"


def ref_kind(ref: str) -> str:
    prefix = re.match(r"^[A-Za-z#]+", ref or "")
    p = prefix.group(0).upper() if prefix else ""

    for k in sorted(REF_KINDS, key=len, reverse=True):
        if p == k:
            return REF_KINDS[k]

    return "other"


def kicad_version() -> str:
    try:
        return run(["kicad-cli", "--version"]).strip()
    except Exception:
        return ""


# ------------------------------------------------------------------ .kicad_pcb parsing


def _blocks(text: str, head: str):
    """Yield top-level-ish s-expression blocks that start with `(head`."""
    for m in re.finditer(r"\(" + head + r"\b", text):
        depth, i = 0, m.start()

        while i < len(text):
            c = text[i]

            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1

                if depth == 0:
                    yield text[m.start() : i + 1]

                    break
            elif c == '"':
                i += 1

                while i < len(text) and text[i] != '"':
                    i += 2 if text[i] == "\\" else 1

            i += 1


def pcb_stats(pcb: Path) -> dict:
    text = pcb.read_text(errors="replace")
    stats: dict = {}
    layers = next(_blocks(text, "layers"), "")
    stats["layers"] = (
        len(re.findall(r'"[^"]*\.Cu"\s+(?:signal|power|mixed|jumper)', layers)) or None
    )
    xs, ys = [], []

    for kind in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly", "gr_curve"):
        for b in _blocks(text, kind):
            if '"Edge.Cuts"' not in b:
                continue

            pts = [
                (float(a), float(c))
                for a, c in re.findall(
                    r"\((?:start|end|mid|center|xy)\s+(-?[\d.]+)\s+(-?[\d.]+)", b
                )
            ]

            if kind == "gr_circle" and len(pts) >= 2:
                (cx, cy), (ex, ey) = pts[0], pts[1]
                r = ((ex - cx) ** 2 + (ey - cy) ** 2) ** 0.5
                pts = [(cx - r, cy - r), (cx + r, cy + r)]

            for x, y in pts:
                xs.append(x)
                ys.append(y)

    if xs:
        stats["width_mm"] = round(max(xs) - min(xs), 1)
        stats["height_mm"] = round(max(ys) - min(ys), 1)

    stats["footprints"] = len(re.findall(r"^\s*\(footprint\s+\"", text, re.M))

    m = re.search(r"\(thickness\s+([\d.]+)\)", text)
    stats["thickness_mm"] = float(m.group(1)) if m else None

    m = re.search(r'\(title\s+"([^"]*)"', text)
    stats["title_block"] = m.group(1) if m and m.group(1) else None

    m = re.search(r'\(rev\s+"([^"]*)"', text)
    stats["rev"] = m.group(1) if m and m.group(1) else None

    return stats


def sheet_files(sch: Path, seen: set | None = None) -> list[Path]:
    """The root schematic and every sub-sheet it pulls in (they may live elsewhere)."""
    seen = seen if seen is not None else set()

    if sch in seen or not sch.exists():
        return []

    seen.add(sch)
    out = [sch]

    for name in re.findall(
        r'\(property\s+"Sheet ?file"\s+"([^"]+)"', sch.read_text(errors="replace")
    ):
        out += sheet_files((sch.parent / name).resolve(), seen)

    return out


def sheet_order(sch: Path) -> list[str]:
    """Sheet names in the order they are placed, depth first."""
    names: list[str] = []

    def walk(p: Path, depth: int):
        if depth > 8 or not p.exists():
            return

        text = p.read_text(errors="replace")

        for block in _blocks(text, "sheet"):
            n = re.search(r'\(property\s+"Sheet ?name"\s+"([^"]*)"', block)
            f = re.search(r'\(property\s+"Sheet ?file"\s+"([^"]*)"', block)

            if n:
                names.append(n.group(1))

            if f:
                walk((p.parent / f.group(1)).resolve(), depth + 1)

    walk(sch, 0)

    return names


# ------------------------------------------------------------------ the step


class KiCad:
    def __init__(
        self,
        repo: Repo,
        cfg: dict,
        subs,
        git: GitHistory,
        out: Out,
        cache: Cache,
        pdf_mode: str,
        fast: bool = False,
    ):
        self.repo, self.cfg, self.subs, self.git, self.out, self.cache = (
            repo,
            cfg,
            subs,
            git,
            out,
            cache,
        )
        self.kcfg = cfg.get("kicad", {})
        self.pdf_mode = pdf_mode
        self.fast = fast
        self.items: list[dict] = []
        self.pathmap: dict[str, str] = {}
        self.version = kicad_version() if have("kicad-cli") else ""

        if not self.version:
            warn(
                "kicad-cli not found: boards are listed without renders, schematics or BOMs",
                "kicad",
            )

        self.gltf = ROOT / "node_modules/.bin/gltf-transform"

    def projects(self) -> list[str]:
        return [f for f in self.repo.files if f.endswith(".kicad_pro")]

    def describe(self, pro_rel: str) -> dict:
        p = PurePosixPath(pro_rel)
        d = p.parent
        parts = list(d.parts)
        kind = "board"

        if "templates" in parts:
            kind = "template"
        elif "subsheets" in parts:
            kind = "subsheet"

        version = next((x for x in parts if re.fullmatch(r"v\d+(\.\d+)?", x)), None)
        owners = [
            k
            for k in self.subs.for_path(pro_rel)
            if k not in ("systems", "flight-software")
        ]
        main = owners[0] if owners else None
        tail = [
            x
            for x in parts[1:]
            if x not in ("hardware", version, "kicad", "templates", "subsheets")
        ]
        tail = list(dict.fromkeys(tail))

        if kind == "board" and main:
            title = self.subs.by_key[main]["short"] + (f" {version}" if version else "")

            if tail:
                title += " · " + humanize(tail[-1])
        else:
            title = humanize(p.stem)

        slug = (
            slugify("-".join([parts[0]] + ([version] if version else []) + tail))
            if kind == "board"
            else slugify(f"{kind}-{p.stem}")
        )

        return {
            "dir": str(d),
            "project": p.stem,
            "kind": kind,
            "version": version,
            "subsystems": owners,
            "subsystem": main,
            "title": title,
            "slug": slug,
        }

    def run(self) -> list[dict]:
        taken: set[str] = set()

        for pro in self.projects():
            info = self.describe(pro)
            info["slug"] = unique_slug(info["slug"], taken)
            d = info["dir"]
            stem = info["project"]
            pcb = self.repo.abs(f"{d}/{stem}.kicad_pcb")
            sch = self.repo.abs(f"{d}/{stem}.kicad_sch")

            board = {
                **info,
                "url": f"hardware/{info['slug']}/",
                "id": f"board-{info['slug']}",
                "pro": pro,
                "has_pcb": pcb.exists(),
                "has_sch": sch.exists(),
                "github": self.repo.tree_url(d),
                "updated": max(
                    (
                        self.git.updated.get(f, "")
                        for f in self.repo.files
                        if f.startswith(d + "/")
                        and f.endswith((".kicad_pcb", ".kicad_sch"))
                    ),
                    default="",
                )
                or None,
                "renders": [],
                "glb": None,
                "schematics": [],
                "schematic_pdf": None,
                "bom": [],
                "stats": {},
                "step_export": None,
            }

            log(f"{board['title']}  ({d})")

            if pcb.exists():
                try:
                    board["stats"] = pcb_stats(pcb)
                except Exception as e:
                    warn(f"could not read board outline: {e}", "kicad", pro)

            for f in self.repo.files:
                if (
                    f.startswith(d + "/")
                    and f.count("/") == d.count("/") + 1
                    and f.lower().endswith((".step", ".stp"))
                    and "/." not in "/" + f.rsplit("/", 1)[1]
                ):
                    board["step_export"] = {"path": f, "url": self.repo.blob_url(f)}

            if self.version:
                self.build_assets(board, pcb, sch)

            board["part_count"] = sum(r["qty"] for r in board["bom"])
            board["unique_parts"] = len(board["bom"])

            for f in (pro, f"{d}/{stem}.kicad_sch", f"{d}/{stem}.kicad_pcb", d):
                self.pathmap[f] = board["url"]

            self.items.append(board)

        kind_order = {"board": 0, "subsheet": 1, "template": 2}
        sub_order = {s["key"]: i for i, s in enumerate(self.subs.items)}

        self.items.sort(
            key=lambda b: (
                kind_order[b["kind"]],
                sub_order.get(b["subsystem"], 99),
                -(int(b["version"][1:].split(".")[0]) if b["version"] else 0),
                b["title"],
            )
        )

        return self.items

    # -------------------------------------------------------------- assets
    def build_assets(self, board: dict, pcb: Path, sch: Path) -> None:
        dest = f"boards/{board['slug']}"
        settings = (
            repr(self.kcfg)
            + self.version
            + self.pdf_mode
            + ("fast" if self.fast else "")
        )

        if pcb.exists():
            key = sha1_text(sha1_file(pcb), settings, "pcb3")
            cached = self.cache.get(key)

            if not cached:
                cached = self.cache.begin(key)
                self.render_pcb(pcb, cached)
                self.cache.done(key)

            for view in self.kcfg.get("views", []):
                for ext in ("webp", "png"):
                    f = cached / f"{view['name']}.{ext}"

                    if f.exists():
                        shutil.copy2(f, self.out.path(f"{dest}/{f.name}"))
                        board["renders"].append(
                            {
                                "name": view["name"],
                                "label": view.get("label", view["name"].title()),
                                "url": self.out.url(f"{dest}/{f.name}"),
                                "width": view.get("width", 1600),
                                "height": view.get("height", 900),
                            }
                        )

                        break

            glb = cached / "board.glb"

            if glb.exists():
                shutil.copy2(glb, self.out.path(f"{dest}/board.glb"))
                board["glb"] = {
                    "url": self.out.url(f"{dest}/board.glb"),
                    "size": human_size(glb.stat().st_size),
                }

            poster = cached / "angle.webp"
            board["poster"] = (
                self.out.url(f"{dest}/angle.webp") if poster.exists() else None
            )

        if sch.exists():
            files = sheet_files(sch.resolve())
            key = sha1_text(*[sha1_file(f) for f in files], settings, "sch4")
            cached = self.cache.get(key)

            if not cached:
                cached = self.cache.begin(key)
                self.export_sch(sch, cached)
                self.cache.done(key)

            order = sheet_order(sch)
            svgs = (
                sorted((cached / "svg").glob("*.svg"))
                if (cached / "svg").exists()
                else []
            )
            stem = sch.stem
            sheets = []

            for f in svgs:
                name = f.stem[len(stem) + 1 :] if f.stem.startswith(stem + "-") else ""
                label = name.split("-")[-1] if name else "Top level"
                rank = (
                    order.index(label) + 1
                    if label in order
                    else (0 if not name else 999)
                )
                safe = slugify(f.stem)
                shutil.copy2(f, self.out.path(f"{dest}/sch/{safe}.svg"))
                thumb = cached / "thumb" / (f.stem + ".webp")
                item = {
                    "name": label,
                    "path": name.replace("-", " / ") if name else "",
                    "url": self.out.url(f"{dest}/sch/{safe}.svg"),
                    "rank": rank,
                    "id": f"sheet-{slugify(name or 'top')}",
                }

                if thumb.exists():
                    shutil.copy2(thumb, self.out.path(f"{dest}/sch/{safe}.webp"))
                    item["thumb"] = self.out.url(f"{dest}/sch/{safe}.webp")

                sheets.append(item)

            board["schematics"] = sorted(sheets, key=lambda s: (s["rank"], s["name"]))
            pdf = cached / "schematic.pdf"

            if pdf.exists() and self.pdf_mode == "copy":
                shutil.copy2(
                    pdf, self.out.path(f"{dest}/{board['slug']}-schematic.pdf")
                )
                board["schematic_pdf"] = {
                    "url": self.out.url(f"{dest}/{board['slug']}-schematic.pdf"),
                    "size": human_size(pdf.stat().st_size),
                }

            bom = cached / "bom.csv"

            if bom.exists():
                board["bom"] = parse_bom(bom.read_text(errors="replace"))

    def render_pcb(self, pcb: Path, out: Path) -> None:
        if self.kcfg.get("renders", True):
            for view in self.kcfg.get("views", []):
                png = out / f"{view['name']}.png"
                cmd = [
                    "kicad-cli",
                    "pcb",
                    "render",
                    "-o",
                    str(png),
                    "--side",
                    view.get("side", "top"),
                    "--width",
                    str(view.get("width", 1600)),
                    "--height",
                    str(view.get("height", 900)),
                    "--quality",
                    "basic" if self.fast else view.get("quality", "high"),
                    "--background",
                    "transparent",
                ]

                if view.get("rotate"):
                    cmd += ["--rotate", view["rotate"]]

                if view.get("zoom"):
                    cmd += ["--zoom", str(view["zoom"])]

                try:
                    run(cmd + [str(pcb)], timeout=900)

                    if have("magick"):
                        run(
                            [
                                "magick",
                                str(png),
                                "-trim",
                                "+repage",
                                "-bordercolor",
                                "none",
                                "-border",
                                "2%",
                                "-quality",
                                "82",
                                str(png.with_suffix(".webp")),
                            ]
                        )
                        png.unlink()
                except Exception as e:
                    warn(f"render '{view['name']}' failed: {e}", "kicad", str(pcb))

        if self.kcfg.get("glb", True):
            raw = out / "raw.glb"

            try:
                run(
                    [
                        "kicad-cli",
                        "pcb",
                        "export",
                        "glb",
                        "-f",
                        "-o",
                        str(raw),
                        "--include-silkscreen",
                        "--include-soldermask",
                        "--subst-models",
                        str(pcb),
                    ],
                    timeout=900,
                )

                if self.gltf.exists():
                    run(
                        [
                            str(self.gltf),
                            "optimize",
                            str(raw),
                            str(out / "board.glb"),
                            "--compress",
                            "quantize",
                            "--texture-compress",
                            "false",
                            "--simplify-error",
                            "0.0005",
                        ],
                        timeout=900,
                    )
                    raw.unlink()
                else:
                    raw.rename(out / "board.glb")
            except Exception as e:
                warn(f"3D model export failed: {e}", "kicad", str(pcb))

    def export_sch(self, sch: Path, out: Path) -> None:
        if self.kcfg.get("schematics", True):
            svg = out / "svg"
            svg.mkdir()

            try:
                run(
                    ["kicad-cli", "sch", "export", "svg", "-o", str(svg), str(sch)],
                    timeout=600,
                )
                thumbs = out / "thumb"
                thumbs.mkdir()

                for f in svg.glob("*.svg"):
                    _svg_thumb(f, thumbs / (f.stem + ".webp"))
            except Exception as e:
                warn(f"schematic export failed: {e}", "kicad", str(sch))

            if self.pdf_mode == "copy":
                try:
                    run(
                        [
                            "kicad-cli",
                            "sch",
                            "export",
                            "pdf",
                            "-o",
                            str(out / "schematic.pdf"),
                            str(sch),
                        ],
                        timeout=600,
                    )
                except Exception as e:
                    warn(f"schematic PDF failed: {e}", "kicad", str(sch))

        if self.kcfg.get("bom", True):
            try:
                run(
                    [
                        "kicad-cli",
                        "sch",
                        "export",
                        "bom",
                        "-o",
                        str(out / "bom.csv"),
                        "--fields",
                        BOM_FIELDS,
                        "--labels",
                        BOM_LABELS,
                        "--ref-range-delimiter",
                        "",
                        str(sch),
                    ],
                    timeout=600,
                )
            except Exception as e:
                warn(f"BOM export failed: {e}", "kicad", str(sch))


def _svg_thumb(svg: Path, webp: Path) -> None:
    try:
        if have("rsvg-convert"):
            png = webp.with_suffix(".png")
            run(
                ["rsvg-convert", "-w", "720", "-b", "white", "-o", str(png), str(svg)],
                timeout=120,
            )

            if have("magick"):
                run(["magick", str(png), "-quality", "78", str(webp)])
                png.unlink()
            else:
                png.rename(webp.with_suffix(".png"))
        elif have("magick"):
            run(
                [
                    "magick",
                    "-density",
                    "40",
                    "-background",
                    "white",
                    str(svg),
                    "-flatten",
                    "-resize",
                    "720x",
                    "-quality",
                    "78",
                    str(webp),
                ],
                timeout=120,
            )
    except Exception as e:
        warn(f"schematic thumbnail failed: {e}", "kicad", str(svg))


def parse_bom(text: str) -> list[dict]:
    """One row per symbol from kicad-cli, grouped here by value + footprint + MPN.

    (kicad-cli's own grouping joins differing fields with commas, which mangles
    descriptions that contain commas.)"""
    grouped: dict[tuple, dict] = {}

    for row in _bom_rows(text):
        key = (row["value"], row["footprint"], row["mpn"], row["dnp"])
        g = grouped.get(key)

        if not g:
            grouped[key] = row
            continue

        g["refs"] += [r for r in row["refs"] if r not in g["refs"]]
        g["qty"] = len(g["refs"])

        for k in ("datasheet", "description", "manufacturer", "lcsc", "digikey"):
            if not g[k] and row[k]:
                g[k] = row[k]

    from .parts import _refkey

    rows = sorted(grouped.values(), key=lambda r: _refkey(r["refs"][0]))

    for r in rows:
        r["refs"] = sorted(r["refs"], key=_refkey)

    return rows


def _bom_rows(text: str) -> list[dict]:
    rows = []

    for r in csv.DictReader(io.StringIO(text)):
        refs = [x for x in (r.get("refs") or "").split(",") if x]

        if not refs:
            continue

        first = lambda *ks: next(
            (r[k].strip() for k in ks if (r.get(k) or "").strip()), ""
        )
        lcsc = first("lcsc1", "lcsc2").split(",")[0].strip()
        ds = first("datasheet")

        if ds in ("~", "-"):
            ds = ""

        fp = first("footprint")
        rows.append(
            {
                "refs": refs,
                "qty": int(r.get("qty") or len(refs) or 0),
                "value": first("value"),
                "footprint": fp.split(":", 1)[-1],
                "footprint_lib": fp.split(":", 1)[0] if ":" in fp else "",
                "dnp": bool((r.get("dnp") or "").strip()),
                "datasheet": ds,
                "description": first("description")[:220],
                "mpn": first("mpn1", "mpn2", "mpn3", "mpn4"),
                "manufacturer": first("mfr1", "mfr2", "mfr3"),
                "lcsc": lcsc if re.fullmatch(r"C\d+", lcsc) else "",
                "digikey": first("digikey"),
                "kind": ref_kind(refs[0]),
            }
        )

    return rows
