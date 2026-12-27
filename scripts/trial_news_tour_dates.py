"""市の案内先の観光闘牛日程を読み、通常・特別開催の時間を同じ欄で照合する。"""
import argparse
from datetime import date, datetime
import json
from pathlib import Path
import re
from urllib.parse import urljoin

import trial_ishikawa_news as site
from trial_news_pdf_links import ROOT
from trial_news_twenty import RISK

CITY = "https://www.city.uruma.lg.jp/1007003000/contents/1408.html"
URL = site.URLS[8]
DATE = re.compile(r"(?:(20\d{2})年\s*)?(\d{1,2})月(\d{1,2})日\(([月火水木金土日])(?:・祝)?\)")


def dates(value):
    result = []
    year = None
    pos = 0
    for m in DATE.finditer(value):
        if value[pos:m.start()].strip() not in ("", "/"):
            raise ValueError("日程欄に未確認の文言があります")
        year = int(m[1]) if m[1] else year
        if year is None:
            raise ValueError("開催年を特定できません")
        when = date(year, int(m[2]), int(m[3]))
        if "月火水木金土日"[when.weekday()] != m[4]:
            raise ValueError("日程の曜日が不一致です")
        if result and when <= result[-1]:
            raise ValueError("日付が重複または逆順です")
        result.append(when)
        pos = m.end()
    if not result or value[pos:].strip():
        raise ValueError("日程を認識できません")
    return result


def times(body, special):
    if special:
        pairs = re.findall(r"開始\s*(\d{1,2}:\d{2})\s*[~〜]\s*(\d{1,2}:\d{2})", body)
    else:
        pairs = [(v, None) for v in re.findall(r"(\d{1,2}:\d{2})\s*プログラム開始", body)]
    if len(pairs) != 1:
        raise ValueError("日程欄の開始時刻が不明です")
    start, end = [datetime.strptime(t, "%H:%M").time() if t else None for t in pairs[0]]
    if end and end <= start:
        raise ValueError("開始と終了の順序が不正です")
    return start, end


def calendar(root, now):
    if RISK.search(site.text(root)) or re.search(r"会場変更|時間変更|日程変更|振替", site.text(root)):
        raise ValueError("変更や中止の可能性を確認してください")
    result = {}
    for block in root.xpath("//dl[contains(concat(' ',normalize-space(@class),' '),' togyu ')]"):
        places = block.xpath("./dt[normalize-space()='会場']/following-sibling::*[1][self::dd]")
        if not places:
            continue
        if len(places) != 1 or not re.fullmatch(r"(?:うるま市)?石川多目的ドーム(?:\(闘牛場\))?", site.text(places[0])):
            raise ValueError("会場が石川多目的ドームに限定されていません")
        for header in block.xpath("./dt"):
            label = site.text(header)
            special = "特別開催" in label
            if label != "日程" and not special:
                continue
            boxes = header.xpath("./following-sibling::*[1][self::dd]")
            if len(boxes) != 1 or len(boxes[0].xpath("./span")) != 1:
                raise ValueError("日程表の構造を確認してください")
            days = dates(site.select(boxes[0], "./span"))
            start, end = times(site.text(boxes[0]), special)
            if special:
                headline = "・".join((str(d.month) + "月" if not i or days[i-1].month != d.month else "")
                                    + str(d.day) + "日" for i, d in enumerate(days))
                if label.replace(" ", "") != headline + "特別開催":
                    raise ValueError("特別開催の見出しと日付が不一致です")
            for d in days:
                if d in result:
                    raise ValueError("同じ日に複数の案内があります")
                begins = datetime.combine(d, start, site.JST)
                finish = datetime.combine(d, end, site.JST) if end else None
                result[d] = dict(title="観光闘牛" + ("（特別開催）" if special else ""),
                                 venue="石川多目的ドーム", eventStartsAt=begins.isoformat(timespec="minutes"),
                                 eventEndsAt=finish.isoformat(timespec="minutes") if finish else None,
                                 status="pastStart" if begins <= now else "review", autoPublish=False)
    if not result or sorted(result) != site.bull_dates(root):
        raise ValueError("日程の取りこぼしを確認してください")
    return [result[key] for key in sorted(result)]


def collect(reader, now):
    city = site.page(reader(CITY))
    if not any(urljoin(CITY, anchor.get("href")) == URL for anchor in city.xpath("//a[@href]")):
        raise ValueError("市の案内から原典へ到達できません")
    rows = calendar(site.page(reader(URL)), now)
    return dict(checkedAt=now.isoformat(timespec="seconds"), url=URL, relatedUrls=[CITY],
                nextEvent=next((row for row in rows if row["status"] == "review"), None),
                items=rows, autoPublish=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    result = collect(site.Reader(), datetime.now(site.JST))
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print("日程数", len(result["items"]), "次回", (result["nextEvent"] or {}).get("eventStartsAt"))


if __name__ == "__main__":
    main()
