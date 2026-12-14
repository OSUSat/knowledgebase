"""Open issues and design reviews from GitHub, tied to subsystems."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request

from .util import log, warn


def fetch(repo_slug: str, cache_dir, max_age_min: int) -> tuple[list[dict], str | None]:
    """Returns (raw issues, fetched-at ISO time). Falls back to the cache when offline."""
    cache = cache_dir / "github-issues.json"

    if cache.exists() and (time.time() - cache.stat().st_mtime) < max_age_min * 60:
        data = json.loads(cache.read_text())

        return data["issues"], data["fetched"]

    headers = {"Accept": "application/vnd.github+json", "User-Agent": "kb-builder"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")

    if token:
        headers["Authorization"] = f"Bearer {token}"

    issues: list[dict] = []

    try:
        for page in range(1, 11):
            url = f"https://api.github.com/repos/{repo_slug}/issues?state=open&per_page=100&page={page}"

            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers), timeout=20
            ) as r:
                batch = json.load(r)

            issues += batch

            if len(batch) < 100:
                break

        fetched = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        cache.write_text(json.dumps({"fetched": fetched, "issues": issues}))

        log(f"{len(issues)} open issues and pull requests")

        return issues, fetched
    except Exception as e:
        if cache.exists():
            data = json.loads(cache.read_text())
            warn(
                f"GitHub unreachable ({e}); using issues cached at {data['fetched']}",
                "github",
            )

            return data["issues"], data["fetched"]

        warn(f"GitHub unreachable ({e}); issues are left out", "github")

        return [], None


TAG_NOISE = re.compile(r"^\s*(\[[^\]]*\]\s*:?\s*)+")


def build_issues(raw: list[dict], subs) -> list[dict]:
    out = []
    label_to_sub = {s["label"].lower(): s["key"] for s in subs.items if s.get("label")}

    for i in raw:
        labels = [l["name"] for l in i.get("labels", [])]
        title = i.get("title", "")
        matched_by = "label"
        ss = [label_to_sub[l.lower()] for l in labels if l.lower() in label_to_sub]

        if not ss:
            ss, matched_by = subs.tags_in(title), "title tag"

        if not ss:
            ss, matched_by = subs.keywords_in(title), "keyword"

        if not ss:
            matched_by = None

        low = [l.lower() for l in labels]
        clean = TAG_NOISE.sub("", title).strip() or title
        out.append(
            {
                "number": i["number"],
                "title": title,
                "clean_title": clean,
                "url": i["html_url"],
                "is_pr": "pull_request" in i,
                "labels": labels,
                "good_first": "good first issue" in low,
                "help_wanted": "help wanted" in low,
                "design_review": "design-review" in low
                or title.lower().startswith("[design review"),
                "needs_review": "needs-review" in low,
                "subsystems": ss,
                "matched_by": matched_by,
                "comments": i.get("comments", 0),
                "assigned": bool(i.get("assignees")),
                "author": (i.get("user") or {}).get("login"),
                "created": (i.get("created_at") or "")[:10],
                "updated": (i.get("updated_at") or "")[:10],
            }
        )

    out.sort(key=lambda x: -x["number"])

    return out
