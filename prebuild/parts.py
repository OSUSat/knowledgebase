"""One catalog of every component on every board, cross-linked with the datasheet library."""

from __future__ import annotations

import re

from .kicad import MINOR_KINDS
from .util import norm_part, slugify, unique_slug


def _base(n: str) -> str:
    m = re.match(r"[A-Z]+\d+", n)

    return m.group(0) if m else ""


def _matches(tok: str, cand: str) -> bool:
    if not cand or len(cand) < 4:
        return False

    if cand.startswith(tok) or (tok.startswith(cand) and len(cand) >= 5):
        return True

    b = _base(tok)

    return len(b) >= 6 and b == _base(cand)


def build_parts(boards: list[dict], datasheets: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}

    for b in boards:
        if b["kind"] != "board":
            continue  # templates and reusable sub-sheets would double count

        for row in b["bom"]:
            minor = row["kind"] in MINOR_KINDS
            ident = row["mpn"] or row["value"]
            key = norm_part(ident) + ("|" + row["footprint"] if minor else "")

            if not norm_part(ident):
                continue

            g = groups.get(key)

            if not g:
                g = groups[key] = {
                    "name": row["value"] or row["mpn"],
                    "mpn": row["mpn"],
                    "manufacturer": row["manufacturer"],
                    "description": row["description"],
                    "kind": row["kind"],
                    "minor": minor,
                    "footprints": [],
                    "lcsc": row["lcsc"],
                    "datasheet_url": "",
                    "boards": [],
                    "qty": 0,
                    "datasheets": [],
                    "subsystems": [],
                }

            g["qty"] += row["qty"]

            for k in ("mpn", "manufacturer", "description", "lcsc"):
                if not g[k] and row[k]:
                    g[k] = row[k]

            if row["footprint"] and row["footprint"] not in g["footprints"]:
                g["footprints"].append(row["footprint"])

            if not g["datasheet_url"] and row["datasheet"].startswith("http"):
                g["datasheet_url"] = row["datasheet"]

            g["boards"].append(
                {
                    "slug": b["slug"],
                    "title": b["title"],
                    "url": b["url"],
                    "refs": row["refs"],
                }
            )

            if b["subsystem"] and b["subsystem"] not in g["subsystems"]:
                g["subsystems"].append(b["subsystem"])

    # match against the datasheet library
    sheets = [d for d in datasheets if d["match_tokens"]]

    for g in groups.values():
        if g["minor"]:
            continue

        cands = {norm_part(g["name"]), norm_part(g["mpn"])}
        url_name = (
            norm_part(re.sub(r"\.pdf.*$", "", g["datasheet_url"].rsplit("/", 1)[-1]))
            if g["datasheet_url"]
            else ""
        )

        for d in sheets:
            hit = any(
                _matches(t, c) for t in d["match_tokens"] for c in cands if c
            ) or (
                url_name
                and any(len(t) >= 5 and t in url_name for t in d["match_tokens"])
            )

            if hit:
                g["datasheets"].append(d["id"])

                if not d["manufacturer"] and g["manufacturer"]:
                    d["manufacturer"] = g["manufacturer"]

                weak = not d["description"] or norm_part(d["description"]) in (
                    norm_part(d["name"]),
                    norm_part(d["manufacturer"] or "-"),
                )

                if weak and g["description"]:
                    d["description"] = g["description"]

                d["parts"].append(g["name"])

                for bref in g["boards"]:
                    d["used_on"].append(bref)

    taken: set[str] = set()
    parts = sorted(
        groups.values(),
        key=lambda g: (g["minor"], g["kind"] != "IC", g["name"].lower()),
    )

    for g in parts:
        g["id"] = "part-" + unique_slug(
            slugify(
                g["name"]
                + ("-" + g["footprints"][0] if g["minor"] and g["footprints"] else "")
            )[:60],
            taken,
        )
        g["board_count"] = len({x["slug"] for x in g["boards"]})

    # tidy datasheet side
    for d in datasheets:
        seen, merged = {}, []

        for u in d["used_on"]:
            if u["slug"] in seen:
                seen[u["slug"]]["refs"] = sorted(
                    set(seen[u["slug"]]["refs"] + u["refs"]), key=_refkey
                )
            else:
                seen[u["slug"]] = dict(u, refs=sorted(u["refs"], key=_refkey))
                merged.append(seen[u["slug"]])

        d["used_on"] = merged
        d["parts"] = sorted(set(d["parts"]))

    # attach datasheet ids to board BOM rows so board pages can link them
    by_name = {}

    for g in parts:
        for b in g["boards"]:
            by_name[(b["slug"], norm_part(g["mpn"] or g["name"]))] = g

    for b in boards:
        for row in b["bom"]:
            g = by_name.get((b["slug"], norm_part(row["mpn"] or row["value"])))
            row["part_id"] = g["id"] if g else None
            row["datasheets"] = g["datasheets"] if g else []

    return parts


def _refkey(ref: str):
    m = re.match(r"([A-Za-z#]+)(\d*)", ref)

    return (m.group(1), int(m.group(2) or 0)) if m else (ref, 0)
