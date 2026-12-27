"""保存された闘牛候補を原典と再照合する非公開試験。過去の統合結果を掲載根拠にしない。"""
import argparse
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from urllib.request import Request

import trial_ishikawa_news as site
from trial_news_pdf_links import ROOT
from trial_news_review import BLOG
from trial_news_twenty import DATE, ERRORS, RISK, day

VENUE = "石川多目的ドーム"
BLOG_URL = re.compile(r"https://togyu\.ti-da\.net/e\d+\.html")
HOLD = re.compile(r"取り止め|取りやめ|見送る|見合わせ|日程変更|会場変更|時刻変更|時間変更|取消|順延|中断|開催せず|今帰仁闘牛場")


def read_post(url):
    if not BLOG_URL.fullmatch(url):
        raise ValueError("対象外の告知URL")
    req = Request(url, headers={"User-Agent": "IshikawaMapNewsTrial/1.0 (+https://github.com/mokumao/ishikawa-map)"})
    with site.Reader().opener.open(req, timeout=15) as response:
        body = response.read(2_000_001)
        if response.geturl() != url or len(body) > 2_000_000:
            raise ValueError("原典のURLまたはサイズが不正です")
        return body


def key_of(title):
    value = re.sub(r"\s+", "", site.clean(title))
    if RISK.search(value) or HOLD.search(value):
        raise ValueError("開催見送り・変更・別会場の可能性")
    match = re.fullmatch(rf"({DATE})(.{{2,65}}闘牛大会)", value)
    if not match:
        raise ValueError("表題で開催日と大会名を確認できません")
    return day(match[1]), match[2]


def details(title, body):
    date, name = key_of(title)
    body = site.clean(body)
    if HOLD.search(body) or RISK.search(body):
        raise ValueError("原文に開催変更や別会場の記載があります")
    if len(re.findall(r"(?:日時|場所)\s*:", body)) != 2:
        raise ValueError("複数の日時または会場が含まれています")
    pattern = (rf"^(.{{1,105}}?)日時:\s*({DATE})\s+時間:\s*(\d{{1,2}})時(?:(\d{{1,2}})分)?"
               r"試合開始\s+場所:\s*(?:うるま市)?石川多目的ドーム(?=\s|$)")
    match = re.match(pattern, body)
    if not match or not re.sub(r"\s+", "", match[1]).endswith(name) or day(match[2]) != date:
        raise ValueError("日時・大会名・会場が表題と一致しません")
    return name, datetime(date.year, date.month, date.day, int(match[3]), int(match[4] or 0), tzinfo=site.JST)


def verify(raw, original):
    doc = site.page(raw)
    titles = doc.xpath("//h2[@class='title']")
    posts = doc.xpath("//div[@class='main-post']/div[@class='ssp_body']")
    if len(titles) != 1 or len(posts) != 1:
        raise ValueError("告知本文を一意に識別できません")
    title = site.text(titles[0])
    if key_of(title) != key_of(original["title"]):
        raise ValueError("保存後に大会名や開催日が変更されました")
    name, when = details(title, site.text(posts[0]))
    return name, when


def audit(snapshot, now, read=read_post):
    candidates = snapshot["candidates"]
    grouped = defaultdict(list)
    for row in candidates:
        if row.get("fingerprint"):
            grouped[row["fingerprint"]].append(row)
    conflicts = []
    for group in grouped.values():
        dates = sorted({row["eventStartsAt"][:10] for row in group if row.get("eventStartsAt")})
        if len(dates) > 1:
            conflicts.append({"count": len(group), "dates": dates,
                              "published": [row["title"] for row in group if row["status"] == "published"]})

    # まとめられた履歴、既存の開催日・施設ID・掲載状態は判定材料にしない。
    checks, issues = defaultdict(list), []
    for row in candidates:
        if row.get("sourceId") != BLOG:
            continue
        try:
            if not BLOG_URL.fullmatch(row["url"]):
                raise ValueError("対象外のURL")
            date, name = key_of(row["title"])
            if date < now.date():
                continue
            checks[(date, name)].append(row)
        except ValueError as exc:
            issues.append(dict(id=row["id"], title=row["title"], reason=str(exc), autoPublish=False))
    if len(checks) > 8:
        raise ValueError("原典照合は一度に8大会まで")
    matches = []
    blocked = False
    for (date, name), rows in sorted(checks.items()):
        rows.sort(key=lambda row: (row.get("publishedAt") or "", row["id"]), reverse=True)
        row = rows[0]
        try:
            if blocked:
                raise OSError("アクセス制限")
            if read is read_post:
                time.sleep(1.2)
            _, when = verify(read(row["url"]), row)
            related = []
            for old in rows[1:]:
                if details(old["title"], old.get("summary") or "") != (name, when):
                    raise ValueError("同じ大会の別記事と日時または会場が不一致")
                if old["url"] != row["url"] and old["url"] not in related:
                    related.append(old["url"])
        except ERRORS as exc:
            blocked = blocked or getattr(exc, "code", None) in (403, 429)
            failed = not isinstance(exc, ValueError)
            issues.append(dict(id=row["id"], title=row["title"], failed=failed,
                               reason="原典を取得できません" if failed else str(exc), autoPublish=False))
            continue
        starts = when.isoformat(timespec="minutes")
        fingerprint = sha256(f"{name}|{VENUE}|{starts}".encode("utf8")).hexdigest()[:20]
        matches.append(dict(id=row["id"], title=name, venue=VENUE, eventStartsAt=starts,
                            url=row["url"], fingerprint=fingerprint, checkedAt=now.isoformat(timespec="seconds"),
                            status="review" if when > now else "pastStart", autoPublish=False,
                            previous=row["status"], archivedRelatedUrls=related))
    sources = [s.get("status") for s in snapshot.get("sourceResults", []) if s.get("id") == BLOG]
    return dict(snapshotUpdated=snapshot.get("updated"), checkedAt=now.isoformat(timespec="seconds"),
                candidateCount=len(candidates), feedStatus=sources, conflictingGroups=conflicts,
                items=matches, issues=issues, autoPublish=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    result = audit(json.loads(args.snapshot.read_text("utf-8-sig")), datetime.now(site.JST))
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print("開催日が混在する組", len(result["conflictingGroups"]), "原典照合済み", len(result["items"]))
    if any(row.get("failed") for row in result["issues"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
