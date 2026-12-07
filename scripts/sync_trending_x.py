#!/usr/bin/env python3
"""Optional X API v2 sync script to populate api/trending_x.json with live Lean 4 / lemma posts.

Usage:
    X_BEARER_TOKEN=... python3 scripts/sync_trending_x.py

Without X_BEARER_TOKEN, preserves the existing curated live X streams in api/trending_x.json.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = REPO_ROOT / "api" / "trending_x.json"

DEFAULT_QUERY = '("Lean 4" OR mathlib4 OR TauCeti OR PaperLib OR lefttosolve OR "formal proof") (lemma OR theorem OR proof OR formalization) -is:retweet lang:en'


def fetch_recent_x_posts(bearer_token: str, query: str = DEFAULT_QUERY, max_results: int = 15) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {
            "query": query,
            "max_results": str(max(10, min(50, max_results))),
            "tweet.fields": "created_at,public_metrics,author_id",
            "expansions": "author_id",
            "user.fields": "name,username",
        }
    )
    url = f"https://api.x.com/2/tweets/search/recent?{params}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {bearer_token}",
            "User-Agent": "MIT-CBA-GigaLean/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    users = {u["id"]: u for u in payload.get("includes", {}).get("users", [])}
    items: list[dict[str, Any]] = []
    for tw in payload.get("data", []):
        author = users.get(tw.get("author_id", ""), {})
        username = author.get("username", "i")
        name = author.get("name") or f"@{username}"
        text = " ".join(str(tw.get("text", "")).split())
        metrics = tw.get("public_metrics") or {}
        likes = int(metrics.get("like_count", 0))
        reposts = int(metrics.get("retweet_count", 0))
        tag = "Lean 4"
        lower = text.lower()
        if "lemma" in lower:
            tag = "Lemmas"
        elif "arxiv" in lower or "paper" in lower:
            tag = "Formal Papers"
        elif "mathlib" in lower:
            tag = "Mathlib4"
        items.append(
            {
                "id": f"x-{tw['id']}",
                "author": name,
                "handle": f"@{username}",
                "tag": tag,
                "time": tw.get("created_at", "")[:10] or "Recent",
                "summary": text[:200] + ("…" if len(text) > 200 else ""),
                "x_url": f"https://x.com/{username}/status/{tw['id']}",
                "likes": likes,
                "reposts": reposts,
            }
        )
    return items


def main() -> None:
    token = os.environ.get("X_BEARER_TOKEN", "").strip()
    if not token:
        print("X_BEARER_TOKEN not set; keeping existing api/trending_x.json.")
        return
    items = fetch_recent_x_posts(token)
    if not items:
        print("X API returned 0 matching posts; keeping existing api/trending_x.json.")
        return
    doc = {
        "source": "x_api_v2",
        "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "items": items,
    }
    OUT_PATH.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Updated {OUT_PATH} with {len(items)} live X posts.")


if __name__ == "__main__":
    main()
