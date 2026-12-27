"""石川ニュースの闘牛候補を原典別に分け直す試験。履歴・公開ファイルは更新しない。"""
from collections import defaultdict
from hashlib import sha256
import json
import re
from pathlib import Path
import argparse

from trial_ishikawa_news import clean
from trial_news_bull_audit import BLOG, VENUE, details
from trial_news_review import TOUR
from trial_news_tour_dates import URL


def text_key(s):
    return re.sub(r"\s+", "", clean(s))


def identify(row):
    """過去に上書きされた識別値や開催日を使用しない。"""
    if row.get("manualDecision"):
        return ("manual", row["id"])
    if row.get("sourceId") == BLOG:
        try:
            name, when = details(row["title"], row.get("summary") or "")
        except (ValueError, OverflowError):
            return ("uncertain", row["id"])
        return ("match", name, when.isoformat(timespec="minutes"), VENUE)
    if row.get("sourceId") == TOUR:
        if row.get("scheduleGroup") != "tourist-bullfighting-calendar" or row.get("url") != URL:
            return ("uncertain", row["id"])
        return ("calendar", URL)
    if row.get("eventStartsAt") or not row.get("url") or not row.get("title"):
        return ("uncertain", row["id"])
    # 日程なしの履歴記事は完全に同じリンクと見出しだけを一緒にする。
    return ("archive", row["url"], text_key(row["title"]))


def regroup(rows):
    buckets = defaultdict(list)
    if len({x["id"] for x in rows}) != len(rows):
        raise ValueError("候補IDが重複しています")
    for row in rows:
        buckets[identify(row)].append(row)
    groups = []
    for key, articles in sorted(buckets.items()):
        ordered = sorted(articles, key=lambda v: (v.get("checkedAt") or "", v.get("publishedAt") or "",
                                                   v["id"]), reverse=True)
        rep = ordered[0]
        ids = [r["id"] for r in ordered]
        digest = sha256(json.dumps(key, ensure_ascii=False).encode("utf8")).hexdigest()[:20]
        groups.append(dict(kind=key[0], groupId=digest, title=rep["title"], articleIds=ids,
                           startsAt=key[2] if key[0] == "match" else None, autoPublish=False))
    return groups


def assess(snapshot, audit):
    if snapshot["updated"] != audit["snapshotUpdated"]:
        raise ValueError("異なる取得回の記録です")
    old_groups = defaultdict(list)
    for row in snapshot["candidates"]:
        if row.get("fingerprint"):
            old_groups[row["fingerprint"]].append(row)
    links = {r["id"]: r["url"] for r in snapshot["candidates"]}
    verified = {row["id"]: row for row in audit["items"]}
    output = []
    for rows in old_groups.values():
        if not any(r.get("sourceId") == BLOG for r in rows):
            continue
        if len({row["eventStartsAt"][:10] for row in rows if row.get("eventStartsAt")}) < 2:
            continue
        groups = regroup(rows)
        for group in groups:
            group["confirmedId"] = None
            if group["kind"] != "match":
                continue
            consistent = [v for cid in group["articleIds"] if (v := verified.get(cid))
                          and links.get(cid) == v.get("url")
                          and v.get("venue") == VENUE and v.get("eventStartsAt") == group["startsAt"]
                          and v.get("status") == "review" and v.get("autoPublish") is False
                          and text_key(group["title"]).endswith(text_key(v["title"]))]
            if len(consistent) == 1:
                group["confirmedId"] = consistent[0]["id"]
        output.append(dict(originalCount=len(rows), groupCount=len(groups), groups=groups))
    return dict(snapshotUpdated=snapshot["updated"], conflicts=output, autoPublish=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("audit", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    result = assess(json.loads(args.snapshot.read_text("utf-8-sig")), json.loads(args.audit.read_text("utf8")))
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print("混在したグループ数", len(result["conflicts"]), "公開なし")


if __name__ == "__main__":
    main()
