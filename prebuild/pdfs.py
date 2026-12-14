"""Datasheets, application notes, specs and papers found anywhere in the repo."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from .util import (
    Cache,
    GitHistory,
    Out,
    Repo,
    have,
    human_size,
    humanize,
    norm_part,
    run,
    sha1_file,
    slugify,
    unique_slug,
    warn,
)

CATEGORIES = {
    "datasheet": "Datasheet",
    "guide": "Guide / app note",
    "standard": "Spec / standard",
    "research": "Research paper",
    "reference": "Reference",
    "document": "Other document",
}

# Display name -> strings that identify it (in PDF metadata or first-page text).
MANUFACTURERS = [
    ("Texas Instruments", ["Texas Instruments", "www.ti.com"]),
    ("Analog Devices", ["Analog Devices", "analog.com", "Linear Technology"]),
    ("STMicroelectronics", ["STMicroelectronics", "STMICROELECTRONICS", "www.st.com"]),
    ("onsemi", ["onsemi", "ON Semiconductor", "www.onsemi.com"]),
    ("Microchip", ["Microchip Technology", "microchip.com"]),
    ("Maxim Integrated", ["Maxim Integrated", "maximintegrated.com"]),
    ("Nexperia", ["Nexperia", "nexperia.com"]),
    ("Diodes Incorporated", ["Diodes Incorporated", "www.diodes.com"]),
    ("Winbond", ["Winbond", "winbond.com"]),
    ("Raspberry Pi", ["Raspberry Pi"]),
    ("u-blox", ["u-blox", "u‑blox"]),
    ("HopeRF", ["HopeRF", "HOPE RF", "RFM95 HOPE"]),
    (
        "Monolithic Power Systems",
        ["Monolithic Power", "monolithicpower.com", "www.MonolithicPower"],
    ),
    ("Alpha & Omega", ["Alpha & Omega", "aosmd.com"]),
    (
        "Advanced Monolithic Systems",
        ["Advanced Monolithic Systems", "advanced-monolithic"],
    ),
    (
        "TE Connectivity",
        ["TE Connectivity", "MEAS Switzerland", "Measurement Specialties"],
    ),
    ("Infineon", ["Infineon"]),
    ("NXP", ["NXP Semiconductors"]),
    ("Bosch", ["Bosch Sensortec"]),
    ("Samtec", ["Samtec"]),
    ("Molex", ["Molex"]),
    ("Murata", ["Murata"]),
    ("TDK", ["TDK Corporation"]),
    ("Vishay", ["Vishay"]),
    ("Renesas", ["Renesas"]),
    ("Silicon Labs", ["Silicon Labs", "silabs.com"]),
    ("Espressif", ["Espressif"]),
    ("Nordic Semiconductor", ["Nordic Semiconductor"]),
    ("NASA", ["NASA", "Goddard Space Flight Center"]),
    ("Cal Poly CubeSat Program", ["Cal Poly", "California Polytechnic"]),
    ("AIAA", ["AIAA"]),
]

JUNK_TITLE = re.compile(
    r"microsoft word|alldatasheet|untitled|\.docx?$|\.indd|^document\d*$|^slide", re.I
)


def pdf_info(path) -> dict:
    info = {}

    try:
        for line in run(["pdfinfo", str(path)], timeout=60).splitlines():
            k, _, v = line.partition(":")
            info[k.strip().lower()] = v.strip()
    except Exception as e:
        warn(f"pdfinfo failed: {e}", "pdfs", str(path))

    return info


def first_page_text(path) -> str:
    try:
        return run(["pdftotext", "-l", "2", str(path), "-"], timeout=60)
    except Exception:
        return ""


SECTION_WORDS = re.compile(
    r"^(features|description|applications?|general description|product summary|"
    r"typical application|benefits|key features|overview|contents|introduction|"
    r"publication|revision|abstract)\b",
    re.I,
)
SKIP_LINE = re.compile(
    r"www\.|https?:|©|copyright|click here|data ?sheet|^rev(ision)?\b|^\d+$|"
    r"\b(19|20)\d\d\b|^page \d|confidential|preliminary",
    re.I,
)


def heading_lines(text: str, name: str) -> str:
    """The product line under the part number, e.g. '30V N-Channel MOSFET'."""
    lines = [l.strip() for l in text.splitlines() if l.strip()][:30]
    got: list[str] = []
    key = norm_part(name)[:6]

    for l in lines:
        if SECTION_WORDS.match(l):
            if got:
                break

            continue

        if SKIP_LINE.search(l) or len(l) < 3:
            if got:
                break

            continue

        if key and key in norm_part(l) and len(l) < 40 and not got:
            continue  # the part number itself

        if len(l) > 90 and not got:
            continue

        got.append(l)

        if len(got) == 3 or len(" ".join(got)) > 110:
            break

    text = " ".join(got)

    return text if len(text) >= 12 else ""


FAMILY = re.compile(r"\b([A-Z]{2,}[A-Z0-9]*?)(\d{2,}[A-Z0-9]*)((?:/\d{2,}[A-Z0-9]*)+)")
PARTNO = re.compile(r"\b[A-Z]{2,}[A-Z0-9\-]*\d{2,}[A-Z0-9\-]*\b")


def family_tokens(*texts: str) -> list[str]:
    """Part numbers named in a title: 'NCS210R, NCS211R' or 'RFM95/96/97/98'."""
    out = []

    for t in texts:
        for m in FAMILY.finditer(t or ""):
            out.append(m.group(1) + m.group(2))

            for tail in m.group(3).split("/")[1:]:
                out.append(m.group(1) + tail)

        out += PARTNO.findall(t or "")

    return out


def clean_stem(stem: str) -> str:
    s = stem
    s = re.sub(r"^RP-\d+-DS-\d+-", "", s, flags=re.I)
    s = re.sub(r"^(ds|datasheet)[_\- ]", "", s, flags=re.I)
    s = re.sub(r"^\d+[_\- ]", "", s)
    s = re.sub(r"[_\- ](datasheet|ds)$", "", s, flags=re.I)

    if re.fullmatch(r"[a-z0-9\-_.]+", s) and re.search(r"\d", s):
        s = s.upper()

    return s.replace("_", " ")


def tokens_for_matching(stem: str, name: str, extra: list[str] = ()) -> list[str]:
    toks = set()

    for t in re.split(r"[\s_\-+]+", stem) + re.split(r"[\s_\-+/]+", name) + list(extra):
        n = norm_part(t)

        if len(n) >= 4 and re.search(r"[A-Z]", n) and re.search(r"\d", n):
            toks.add(n)

    for whole in (clean_stem(stem), name):
        n = norm_part(whole)

        if len(n) >= 4 and re.search(r"[A-Z]", n) and re.search(r"\d", n):
            toks.add(n)

    return sorted(toks)


def find_manufacturer(*texts: str) -> str | None:
    blob = "\n".join(t for t in texts if t)

    for name, needles in MANUFACTURERS:
        for n in needles:
            if n in blob:
                return name

    return None


def describe(category: str, stem: str, info: dict, text: str) -> tuple[str, str]:
    """Returns (name, description)."""
    title = info.get("title", "").strip()
    subject = info.get("subject", "").strip()
    good_title = (
        title
        and not JUNK_TITLE.search(title)
        and norm_part(title) != norm_part(stem)
        and len(title) > 5
    )
    lines = [l.strip() for l in text.splitlines() if l.strip()]

    def text_line():
        for l in lines[:40]:
            l = re.sub(r"\s{2,}", " — ", l)

            if len(l) < 25 or re.search(
                r"www\.|©|copyright|rev\.|revision|page \d|^\d|data ?sheet$", l, re.I
            ):
                continue

            return l[:200]

        return ""

    if category == "datasheet":
        name = clean_stem(stem)
        desc = ""

        if good_title:
            m = re.match(r"^\s*Datasheet\s*-\s*([^-]+?)\s*-\s*(.+)$", title, re.I)

            if m:
                name, desc = m.group(1).strip(), m.group(2).strip()
            else:
                desc = title

        if norm_part(re.sub(r"\(.*?\)", "", desc)) == norm_part(name):
            desc = ""

        if not desc:
            desc = heading_lines(text, name)

        if (
            not desc
            and subject
            and not re.search(r"data ?sheet|search|download", subject, re.I)
        ):
            desc = subject

        if not desc:
            desc = text_line()

        # tidy: drop leading part number and trailing "datasheet (Rev. C)"
        desc = re.sub(
            r"\s*(data ?sheet)?\s*\((Rev\.?|Revision)[^)]*\)\s*$", "", desc, flags=re.I
        )
        desc = re.sub(r"\s+data ?sheet\s*$", "", desc, flags=re.I)
        lead = re.match(r"^([A-Z0-9][A-Za-z0-9/\-]*(?:xx|x)?)\s*[,:\-–—]\s*", desc)

        if lead and norm_part(lead.group(1))[:5] == norm_part(name)[:5]:
            desc = desc[lead.end() :]

        desc = re.sub(r"<[^>]+>", "", re.sub(r"\s+", " ", desc)).strip(" -–—,;")

        return name, desc[:1].upper() + desc[1:] if desc else ""

    # guides, specs, research
    name = title if good_title else ""

    if not name:
        name = clean_stem(stem) if re.search(r"\d", stem) else humanize(stem)
        name = name.replace("+", " ")

    desc = (
        subject
        if subject and len(subject) > 12 and not JUNK_TITLE.search(subject)
        else ""
    )

    if not desc and not good_title:
        desc = " ".join(lines[:4])[:200]

    if category == "research" and info.get("author") and not desc:
        desc = "By " + info["author"].replace(" ;", ";").strip(" ,;")

    return (
        re.sub(r"<[^>]+>", "", name),
        re.sub(r"<[^>]+>", "", re.sub(r"\s+", " ", desc)).strip(),
    )


class Pdfs:
    def __init__(
        self,
        repo: Repo,
        cfg: dict,
        subs,
        git: GitHistory,
        out: Out,
        cache: Cache,
        mode: str,
    ):
        self.repo, self.cfg, self.subs, self.git, self.out, self.cache = (
            repo,
            cfg,
            subs,
            git,
            out,
            cache,
        )
        self.mode = mode
        self.items: list[dict] = []
        self.pathmap: dict[str, str] = {}

    def category(self, rel: str) -> str:
        by_folder = self.cfg.get("pdfs", {}).get("category_by_folder", {})

        for part in reversed(PurePosixPath(rel).parent.parts):
            if part.lower() in by_folder:
                cat = by_folder[part.lower()]
                # A category named only in the config still gets a group on the
                # datasheets page, listed after the built-in ones.
                CATEGORIES.setdefault(cat, cat.replace("_", " ").replace("-", " ").capitalize())
                return cat

        return "document"

    def run(self) -> list[dict]:
        by_hash: dict[str, dict] = {}
        taken: set[str] = set()
        thumbs = self.cfg.get("pdfs", {}).get("thumbnails", True) and have("pdftoppm")

        for rel in self.repo.files:
            if not rel.lower().endswith(".pdf"):
                continue

            src = self.repo.abs(rel)
            h = sha1_file(src)
            owners = [k for k in self.subs.for_path(rel) if k != "flight-software"]

            if rel.startswith("documentation/"):
                owners = ["systems"]
            else:
                owners = [k for k in owners if k != "systems"]

            version = next(
                (p for p in rel.split("/") if re.fullmatch(r"v\d+", p)), None
            )
            loc = {
                "path": rel,
                "github": self.repo.blob_url(rel),
                "subsystems": owners,
                "version": version,
            }

            if h in by_hash:  # same file committed twice: one entry, several locations
                item = by_hash[h]
                item["locations"].append(loc)
                item["subsystems"] = list(dict.fromkeys(item["subsystems"] + owners))
                self.pathmap[rel] = item["href"]

                continue

            stem = PurePosixPath(rel).stem
            cat = self.category(rel)
            info = pdf_info(src) if have("pdfinfo") else {}
            text = first_page_text(src) if have("pdftotext") else ""
            name, desc = describe(cat, stem, info, text)
            slug = unique_slug(
                slugify(clean_stem(stem) if cat == "datasheet" else stem)[:60], taken
            )

            if self.mode == "copy":
                dst = f"pdfs/{rel}"
                from .util import copy

                copy(src, self.out.path(dst))
                href = self.out.url(dst)
            else:
                href = self.repo.blob_url(rel)

            item = {
                "id": f"ds-{slug}",
                "slug": slug,
                "name": name,
                "description": desc,
                "category": cat,
                "category_label": CATEGORIES.get(cat, cat),
                "manufacturer": find_manufacturer(
                    info.get("author", ""),
                    info.get("title", ""),
                    info.get("subject", ""),
                    info.get("creator", ""),
                    text[:4000],
                ),
                "pages": (
                    int(info["pages"]) if info.get("pages", "").isdigit() else None
                ),
                "size": human_size(src.stat().st_size),
                "bytes": src.stat().st_size,
                "filename": PurePosixPath(rel).name,
                "href": href,
                "hosted": self.mode == "copy",
                "locations": [loc],
                "subsystems": owners,
                "updated": self.git.updated.get(rel),
                "match_tokens": (
                    tokens_for_matching(
                        stem,
                        name,
                        family_tokens(
                            info.get("title", ""),
                            info.get("subject", ""),
                            "\n".join(text.splitlines()[:6]),
                        ),
                    )
                    if cat == "datasheet"
                    else []
                ),
                "used_on": [],
                "parts": [],
                "thumb": None,
            }

            if thumbs:
                item["thumb"] = self.thumbnail(src, h, slug)

            by_hash[h] = item
            self.pathmap[rel] = href
            self.items.append(item)

        order = list(CATEGORIES)
        self.items.sort(key=lambda d: (order.index(d["category"]), d["name"].lower()))

        return self.items

    def thumbnail(self, src, h: str, slug: str) -> str | None:
        key = h + "-thumb2"
        d = self.cache.get(key)

        if not d:
            d = self.cache.begin(key)

            try:
                run(
                    [
                        "pdftoppm",
                        "-f",
                        "1",
                        "-l",
                        "1",
                        "-scale-to",
                        "420",
                        "-png",
                        "-singlefile",
                        str(src),
                        str(d / "p"),
                    ],
                    timeout=120,
                )

                if have("magick"):
                    run(
                        [
                            "magick",
                            str(d / "p.png"),
                            "-quality",
                            "72",
                            str(d / "p.webp"),
                        ]
                    )
                    (d / "p.png").unlink()
            except Exception as e:
                warn(f"thumbnail failed: {e}", "pdfs", str(src))

            self.cache.done(key)

        for f in ("p.webp", "p.png"):
            if (d / f).exists():
                import shutil

                ext = f.split(".")[1]
                shutil.copy2(d / f, self.out.path(f"pdf-thumbs/{slug}.{ext}"))

                return self.out.url(f"pdf-thumbs/{slug}.{ext}")

        return None
