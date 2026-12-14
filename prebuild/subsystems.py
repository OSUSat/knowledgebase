"""The subsystem registry (governance/subsystems.yml) and who-owns-what lookups."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from .util import ROOT, Repo, glob_match, log, warn


class Subsystems:
    def __init__(self, items: list[dict], source: str, from_repo: bool):
        self.items = items
        self.by_key = {s["key"]: s for s in items}
        self.source = source  # path of the file that was read
        self.from_repo = from_repo  # False when using the built-in default

    # ------------------------------------------------------------------ loading
    @classmethod
    def load(cls, repo: Repo, cfg: dict) -> "Subsystems":
        rel = cfg.get("subsystems_file", "governance/subsystems.yml")
        p = repo.abs(rel)
        from_repo = p.exists()

        if not from_repo:
            p = ROOT / cfg.get("subsystems_fallback", "defaults/subsystems.yml")
            log(f"{rel} not found in the repo yet — using {p.relative_to(ROOT)}")

        raw = yaml.safe_load(p.read_text()) or {}
        items = []

        for key, s in raw.items():
            s = dict(s or {})
            s["key"] = key
            s.setdefault("name", key)
            s.setdefault("short", s["name"])
            s.setdefault("description", "")

            gh = [h.lstrip("@") for h in (s.get("delegates_github") or [])]
            dc = list(s.get("delegates_discord") or [])
            s["delegates_github"], s["delegates_discord"] = gh, dc

            # pair them up for display: the RFC keeps two parallel lists
            n = max(len(gh), len(dc))
            s["delegates"] = [
                {
                    "github": gh[i] if i < len(gh) else None,
                    "discord": dc[i] if i < len(dc) else None,
                }
                for i in range(n)
            ]

            s.setdefault("label", f"subsystem: {key}")
            s["paths"] = list(s.get("paths") or [f"{key}/**"])
            s["keywords"] = list(s.get("keywords") or [])
            s["interfaces"] = [i for i in (s.get("interfaces") or []) if i.get("to")]
            s["url"] = f"subsystems/{key}/"
            items.append(s)

        for s in items:
            for i in s["interfaces"]:
                if i["to"] not in {x["key"] for x in items}:
                    warn(
                        f"{s['key']}: interface to unknown subsystem '{i['to']}'",
                        "subsystems",
                    )

        return cls(items, str(p), from_repo)

    # ------------------------------------------------------------------ lookups
    def for_path(self, rel: str) -> list[str]:
        """Every subsystem whose `paths` cover this repo path."""
        return [
            s["key"]
            for s in self.items
            if any(glob_match(rel, pat) for pat in s["paths"])
        ]

    def tags_in(self, text: str) -> list[str]:
        """Subsystems named in [TAGS] in a title, e.g. '[Design Review] [EPS]: ...'."""
        found = []

        for tag in re.findall(r"\[([^\]]+)\]", text or ""):
            t = tag.strip().lower()

            for s in self.items:
                names = {s["key"], s["short"].lower(), s["name"].lower()}

                if t in names and s["key"] not in found:
                    found.append(s["key"])

        return found

    def keywords_in(self, text: str) -> list[str]:
        """Subsystems whose keywords appear in text. ALL-CAPS keywords are case sensitive."""
        found = []

        for s in self.items:
            for kw in s["keywords"] + [s["short"], s["name"]]:
                if not kw:
                    continue

                flags = 0 if (kw.isupper() and len(kw) <= 5) else re.IGNORECASE

                if re.search(
                    rf"(?<![A-Za-z0-9]){re.escape(kw)}(?![A-Za-z0-9])",
                    text or "",
                    flags,
                ):
                    found.append(s["key"])

                    break

        return found

    # ------------------------------------------------------------------ outputs
    def codeowners(self) -> str:
        """`.github/CODEOWNERS` as described in RFC 2."""
        lines = [
            "# Generated from governance/subsystems.yml by the knowledge base build.",
            "# Do not edit by hand: change the delegates in subsystems.yml instead.",
            "",
        ]

        for s in self.items:
            owners = []

            if s.get("github_team"):
                owners.append("@" + s["github_team"].lstrip("@"))

            owners += ["@" + h for h in s["delegates_github"]]
            lines.append(f"# {s['name']}")

            for pat in s["paths"]:
                p = "/" + pat.replace("/**", "/")

                if p.startswith("/*"):
                    p = p[1:]

                lines.append(f"{p:<40} {' '.join(owners) or '# no delegates yet'}")

            lines.append("")

        return "\n".join(lines)

    def public_json(self) -> list[dict]:
        """What the Discord bot (or anything else) can read from the site."""
        keep = (
            "key",
            "name",
            "short",
            "description",
            "delegates_github",
            "delegates_discord",
            "github_team",
            "discord_role",
            "label",
            "url",
        )

        return [{k: s.get(k) for k in keep} for s in self.items]
