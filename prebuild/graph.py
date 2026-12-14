"""Layout for the subsystem map diagram. The SVG itself is drawn by the site template."""

from __future__ import annotations

import math

NODE_W, NODE_H = 150, 50
LAYOUTS = {  # name: (width, height, rx, ry, node width)
    "wide": (900, 560, 350, 215, 150),
    "tall": (480, 760, 164, 300, 126),
}


def build_graph(subs, docs: list[dict]) -> dict:
    keys = [s["key"] for s in subs.items]
    doc_by_path = {d["path"]: d for d in docs}
    edges: dict[tuple, dict] = {}

    def add(a, b, what=None, icd=None):
        if a == b or a not in keys or b not in keys:
            return

        k = tuple(sorted((a, b)))
        e = edges.setdefault(k, {"a": k[0], "b": k[1], "what": [], "icd": None})

        if what and what not in e["what"]:
            e["what"].append(what)

        if icd and not e["icd"]:
            d = doc_by_path.get(icd)
            e["icd"] = {
                "path": icd,
                "url": d["url"] if d else None,
                "title": d["title"] if d else icd,
            }

    for s in subs.items:
        for i in s["interfaces"]:
            add(s["key"], i["to"], i.get("what"), i.get("icd"))

    for d in docs:  # ICDs that declare two or more subsystems connect them
        if d["type"] == "icd" and not d["program_wide"]:
            ss = [x for x in d["subsystems"] if x != "systems"]

            for i in range(len(ss)):
                for j in range(i + 1, len(ss)):
                    k = tuple(sorted((ss[i], ss[j])))

                    if k in edges:
                        add(ss[i], ss[j], None, d["path"])

    degree = {k: 0 for k in keys}

    for a, b in edges:
        degree[a] += 1
        degree[b] += 1

    center = max(keys, key=lambda k: degree[k]) if edges else None
    ring = [k for k in keys if k != center]

    layouts = {}

    for name, (w, h, rx, ry, nw) in LAYOUTS.items():
        cx, cy = w / 2, h / 2
        pos = {}

        if center:
            pos[center] = (cx, cy)

        n = len(ring)

        for i, k in enumerate(ring):
            ang = -math.pi / 2 + 2 * math.pi * i / max(n, 1)
            pos[k] = (
                round(cx + rx * math.cos(ang), 1),
                round(cy + ry * math.sin(ang), 1),
            )

        paths = {}

        for a, b in edges:
            (x1, y1), (x2, y2) = pos[a], pos[b]

            if center in (a, b):
                paths[f"{a}|{b}"] = f"M{x1},{y1} L{x2},{y2}"
            else:
                mx, my = (x1 + x2) / 2, (y1 + y2) / 2
                qx, qy = mx + (mx - cx) * 0.45, my + (my - cy) * 0.45
                paths[f"{a}|{b}"] = f"M{x1},{y1} Q{qx:.1f},{qy:.1f} {x2},{y2}"

        layouts[name] = {
            "width": w,
            "height": h,
            "pos": pos,
            "paths": paths,
            "node_w": nw,
        }

    edge_list = []

    for (a, b), e in edges.items():
        e["key"] = f"{a}|{b}"
        e["id"] = f"if-{a}-{b}"
        edge_list.append(e)

    edge_list.sort(
        key=lambda e: (e["a"] != center and e["b"] != center, e["a"], e["b"])
    )

    return {
        "center": center,
        "nodes": keys,
        "edges": edge_list,
        "layouts": layouts,
        "node_w": NODE_W,
        "node_h": NODE_H,
    }
