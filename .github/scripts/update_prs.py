#!/usr/bin/env python3
"""Fetch external PRs authored by the profile owner and update README.md."""

from __future__ import annotations

import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README_PATH = ROOT / "README.md"

BADGE_START = "<!-- OSS_BADGE:START -->"
BADGE_END = "<!-- OSS_BADGE:END -->"
SECTION_START = "<!-- OSS_SECTION:START -->"
SECTION_END = "<!-- OSS_SECTION:END -->"

PREFIX_RE = re.compile(
    r"^(?:\[[^\]]+\]\s*|(?:feat|fix|docs|test|tests|refactor|chore|ci|build|perf|style|render)(?:\([^)]+\))?:\s*)",
    re.IGNORECASE,
)


def github_get_json(url: str, token: str | None) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "profile-pr-updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_external_prs(username: str, token: str | None) -> list[dict]:
    items: list[dict] = []
    page = 1
    query = f"type:pr author:{username} -user:{username}"

    while True:
        params = urllib.parse.urlencode(
            {
                "q": query,
                "sort": "updated",
                "order": "desc",
                "per_page": 100,
                "page": page,
            }
        )
        data = github_get_json(f"https://api.github.com/search/issues?{params}", token)
        batch = data.get("items", [])
        if not batch:
            break
        items.extend(batch)
        if len(items) >= data.get("total_count", 0) or len(batch) < 100:
            break
        page += 1

    prs: list[dict] = []
    owner_prefix = f"{username.lower()}/"
    for item in items:
        repo_url = item.get("repository_url", "")
        repo = repo_url.removeprefix("https://api.github.com/repos/")
        if not repo or repo.lower().startswith(owner_prefix):
            continue

        pr_info = item.get("pull_request") or {}
        is_merged = pr_info.get("merged_at") is not None
        is_open = item.get("state") == "open"
        if not (is_merged or is_open):
            continue

        prs.append(
            {
                "repo": repo,
                "number": item["number"],
                "title": item["title"],
                "url": item["html_url"],
                "merged": is_merged,
                "open": is_open,
                "draft": bool(item.get("draft")),
                "updated_at": item.get("updated_at", ""),
                "created_at": item.get("created_at", ""),
            }
        )

    return prs


def clean_title(raw: str) -> str:
    text = PREFIX_RE.sub("", raw.strip()).rstrip(".")
    if text and text[0].islower() and ":" not in text.split(" ", 1)[0]:
        text = text[0].upper() + text[1:]
    return html.escape(text)


def build_badge_html(merged_count: int, open_count: int) -> str:
    badge_msg = f"{merged_count}%20Merged%20%7C%20{open_count}%20Open"
    return (
        '    <a href="#open-source">\n'
        f'      <img src="https://img.shields.io/badge/Open%20Source-{badge_msg}-059669'
        '?style=for-the-badge&labelColor=0D1117&logo=git&logoColor=34D399" '
        'alt="Open Source PRs" />\n'
        "    </a>"
    )


def format_status_badges(merged_count: int, open_count: int) -> str:
    badges: list[str] = []
    if merged_count > 0:
        label = "MERGED" if merged_count == 1 else f"{merged_count}%20MERGED"
        badges.append(
            f'<img src="https://img.shields.io/badge/{label}-8957E5?style=flat-square" alt="Merged" />'
        )
    if open_count > 0:
        label = "OPEN" if open_count == 1 else f"{open_count}%20OPEN"
        badges.append(
            f'<img src="https://img.shields.io/badge/{label}-238636?style=flat-square" alt="Open" />'
        )
    return " ".join(badges)


def build_section_html(prs: list[dict]) -> str:
    grouped: dict[str, list[dict]] = {}
    for pr in prs:
        grouped.setdefault(pr["repo"], []).append(pr)

    # Sort repositories by most recently updated PR descending, with merged-containing or multi-PR repos surfaced cleanly.
    repo_entries = sorted(
        grouped.items(),
        key=lambda kv: max(p["updated_at"] for p in kv[1]),
        reverse=True,
    )

    total_prs = len(prs)
    total_repos = len(repo_entries)
    merged_total = sum(1 for p in prs if p["merged"])
    open_total = sum(1 for p in prs if p["open"])

    rows: list[str] = []
    for repo, repo_prs in repo_entries:
        repo_prs_sorted = sorted(
            repo_prs,
            key=lambda p: (0 if p["open"] else 1, -p["number"]),
        )
        merged_cnt = sum(1 for p in repo_prs_sorted if p["merged"])
        open_cnt = sum(1 for p in repo_prs_sorted if p["open"])

        repo_url = f"https://github.com/{html.escape(repo)}"
        repo_cell = f'<a href="{repo_url}"><b>{html.escape(repo)}</b></a>'

        pr_lines = []
        for p in repo_prs_sorted:
            draft_note = " <i>(draft)</i>" if p["draft"] and p["open"] else ""
            pr_link = f'<a href="{html.escape(p["url"])}"><code>#{p["number"]}</code></a>'
            prefix = "• " if len(repo_prs_sorted) > 1 else ""
            pr_lines.append(f"{prefix}{pr_link} {clean_title(p['title'])}{draft_note}")

        summary_cell = "<br/>".join(pr_lines)
        status_cell = format_status_badges(merged_cnt, open_cnt)

        rows.append(
            "    <tr>\n"
            f"      <td>{repo_cell}</td>\n"
            f"      <td>{summary_cell}</td>\n"
            f'      <td align="center">{status_cell}</td>\n'
            "    </tr>"
        )

    pr_word = "Pull Request" if total_prs == 1 else "Pull Requests"
    repo_word = "open-source repository" if total_repos == 1 else "open-source repositories"
    summary_line = (
        f"> **{total_prs} {pr_word}** across **{total_repos} {repo_word}**"
        f" — **{merged_total} Merged** & **{open_total} Open**"
    )

    table_html = (
        "<table>\n"
        "  <thead>\n"
        "    <tr>\n"
        '      <th align="left">Repository</th>\n'
        '      <th align="left">Pull Requests</th>\n'
        '      <th align="center">Status</th>\n'
        "    </tr>\n"
        "  </thead>\n"
        "  <tbody>\n"
        + "\n".join(rows)
        + "\n  </tbody>\n"
        "</table>"
    )
    return f"{summary_line}\n\n{table_html}"


def replace_block(content: str, start_marker: str, end_marker: str, replacement: str) -> str:
    pattern = re.compile(
        rf"({re.escape(start_marker)}\r?\n).*?(\r?\n[ \t]*{re.escape(end_marker)})",
        re.DOTALL,
    )
    if not pattern.search(content):
        raise ValueError(f"Missing markers {start_marker} / {end_marker} in {README_PATH}")
    return pattern.sub(lambda m: f"{m.group(1)}{replacement}{m.group(2)}", content, count=1)


def main() -> int:
    username = os.environ.get("GITHUB_USER", "Mjlonir29")
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")

    try:
        prs = fetch_external_prs(username, token)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"GitHub API error {exc.code}: {body}", file=sys.stderr)
        return 1

    merged_total = sum(1 for p in prs if p["merged"])
    open_total = sum(1 for p in prs if p["open"])

    readme = README_PATH.read_text(encoding="utf-8")
    updated = replace_block(readme, BADGE_START, BADGE_END, build_badge_html(merged_total, open_total))
    updated = replace_block(updated, SECTION_START, SECTION_END, build_section_html(prs))

    if updated != readme:
        README_PATH.write_text(updated, encoding="utf-8", newline="\n")
        print(f"Updated README.md ({merged_total} merged, {open_total} open across {len({p['repo'] for p in prs})} repos).")
    else:
        print("README.md already up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
