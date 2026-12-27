"""Googleニュース経由の保留記事を配信元の公開一覧と照合する非公開試験。"""
import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
from urllib.parse import urljoin
from urllib.request import Request
import time

import trial_ishikawa_news as site
from trial_news_pdf_links import ROOT
from trial_news_twenty import ERRORS, RISK, day

HOME = "https://okinawa-uruma.goguynet.jp/"
ARTICLE = re.compile(re.escape(HOME) + r"20\d{2}/\d\d/\d\d/[a-z0-9_-]+/")
SUFFIX = " - 地域ニュースサイト号外NET"
LEAD = re.compile(
    r"^(20\d\d年\d{1,2}月\d{1,2}日\([月火水木金土日]\))、うるま市(石川体育館|石川会館|石川多目的ドーム)"
    r"で「([^」]{2,60})」が開催されます。[^。]{0,65}時間は(\d{1,2})時(?:(\d{1,2})分)?から"
    r"(\d{1,2})時(?:(\d{1,2})分)?までです。"
)


def read(url):
    if url != HOME and not ARTICLE.fullmatch(url):
        raise ValueError("地域版の対象外URL")
    req = Request(url, headers={"User-Agent": "IshikawaMapNewsTrial/1.0 (+https://github.com/mokumao/ishikawa-map)"})
    with site.Reader().opener.open(req, timeout=15) as response:
        result = response.read(2_000_001)
        if response.geturl() != url or len(result) > 2_000_000:
            raise ValueError("記事のURLまたはサイズを確認してください")
        return result


def verify(doc, url, title, posted):
    titles = doc.xpath("//article//h1")
    bodies = doc.xpath("//article//div[@class='singleBox01']")
    published = doc.xpath("//article//time[contains(concat(' ', @class, ' '), ' published ')]/@datetime")
    if len(titles) != 1 or site.text(titles[0]) != title or len(bodies) != 1 or len(published) != 1:
        raise ValueError("記事本文または見出しが一致しません")
    if doc.xpath("//meta[@property='og:url']/@content") != [url]:
        raise ValueError("配信元URLが一致しません")
    actual = datetime.strptime(published[0], "%Y-%m-%d %H:%M").replace(tzinfo=site.JST)
    if not url.startswith(HOME + actual.strftime("%Y/%m/%d/")) or actual != posted:
        raise ValueError("配信日時が一致しません")
    if RISK.search(title + site.text(bodies[0])) or re.search("振替|会場変更|日程変更|取りやめ", site.text(bodies[0])):
        raise ValueError("中止・変更情報を確認してください")
    lead = site.select(bodies[0], "./p[1]")
    match = LEAD.match(lead)
    if not match or match[2] not in title or title.count(match[1].split("(")[0]) != 1:
        raise ValueError("本文の開催日と会場を特定できません")
    date = day(match[1])
    if "月火水木金土日"[date.weekday()] != match[1][-2]:
        raise ValueError("曜日と日付が一致しません")
    start = datetime(date.year, date.month, date.day, int(match[4]), int(match[5] or 0), tzinfo=site.JST)
    end = start.replace(hour=int(match[6]), minute=int(match[7] or 0))
    if end <= start:
        raise ValueError("時間の逆転")
    return dict(venue=match[2], name=match[3], eventStartsAt=start.isoformat(timespec="minutes"),
                eventEndsAt=end.isoformat(timespec="minutes"), publishedAt=actual.isoformat(timespec="minutes"))


def collect(snapshot, now, reader=read):
    links = defaultdict(set)
    for anchor in site.page(reader(HOME)).xpath("//a[@href][.//h1]"):
        url = urljoin(HOME, anchor.get("href"))
        if ARTICLE.fullmatch(url):
            links[site.select(anchor, ".//h1")].add(url)
    if not links:
        raise ValueError("地域版の一覧が取得できません")
    grouped = defaultdict(list)
    for row in snapshot["candidates"]:
        title = site.clean(row["title"])
        if title.endswith(SUFFIX) and row.get("status") in ("review", "duplicate"):
            grouped[title.removesuffix(SUFFIX)].append(row)
    hits, issues = [], []
    blocked = False
    for title, rows in grouped.items():
        if not any(row["status"] == "review" for row in rows):
            continue
        try:
            if len(links[title]) != 1:
                raise ValueError("配信元の最新一覧に一致する記事がありません")
            if blocked:
                raise OSError("アクセス制限")
            if len(hits) + len(issues) >= 8:
                raise ValueError("試験の件数上限")
            if not rows[0].get("publishedAt") or len({r.get("publishedAt") for r in rows}) != 1:
                raise ValueError("取得経路間で配信日時が一致しません")
            posted = datetime.fromisoformat(rows[0]["publishedAt"])
            url = next(iter(links[title]))
            if reader is read:
                time.sleep(1.3)
            info = verify(site.page(reader(url)), url, title, posted)
            hits.append(dict(info, url=url, paths=len(rows), sourceIds=sorted({row["sourceId"] for row in rows}),
                             status="review" if datetime.fromisoformat(info["eventEndsAt"]) > now else "expired",
                             reason="地域報道の本文を照合。主催者による最新の開催状況は未確認",
                             autoPublish=False))
        except ERRORS as exc:
            blocked = blocked or getattr(exc, "code", None) in (403, 429)
            failed = not isinstance(exc, ValueError)
            issues.append(dict(ids=[x["id"] for x in rows], failed=failed,
                               reason="取得失敗" if failed else str(exc)))
    return dict(checkedAt=now.isoformat(timespec="seconds"), items=hits, issues=issues, autoPublish=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    result = collect(json.loads(args.snapshot.read_text("utf-8-sig")), datetime.now(site.JST))
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print("配信元と照合", len(result["items"]), "保留・取得失敗", len(result["issues"]), "自動掲載なし")
    if any(row.get("failed") for row in result["issues"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
