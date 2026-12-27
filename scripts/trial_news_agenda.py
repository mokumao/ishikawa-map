"""石川ニュースの保留候補を同じ判定時刻で並べる。公開・予約・本番への書き込みなし。"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from trial_ishikawa_news import JST, clean
from trial_news_pdf_links import ROOT

FILES = {
    "library": "all-rows.json",
    "notices": "events.json",
    "matches": "diagnosis.json",
    "media": "media.json",
    "calendar": "tour-dates.json",
}
HOSTS = {
    "library": "www.city.uruma.lg.jp",
    "notices": "www.city.uruma.lg.jp",
    "matches": "togyu.ti-da.net",
    "media": "okinawa-uruma.goguynet.jp",
    "calendar": "www.lequio-tourist.okinawa",
}


def parse_time(raw):
    value = datetime.fromisoformat(raw)
    if value.tzinfo is None:
        raise ValueError("タイムゾーンのない日時")
    return value.astimezone(JST)


def key(text):
    return re.sub(r"\s+", "", clean(text)).replace("’", "'")


def event_time(item, field, alias):
    times = {parse_time(item[k]) for k in (field, alias) if item.get(k) is not None}
    if len(times) > 1:
        raise ValueError("同じ記録に異なる日時があります")
    return next(iter(times), None)


def inspect(kind, item, report, now):
    if item.get("autoPublish") is not False or item.get("status") not in ("review", "expired", "pastStart"):
        raise ValueError("対象外の判定状態")
    checked = parse_time(item.get("checkedAt") or report["checkedAt"])
    if checked > now or now - checked > timedelta(hours=24):
        raise ValueError("取得から24時間超または未来の記録")
    start = event_time(item, "eventStartsAt", "startsAt")
    ending = event_time(item, "eventEndsAt", "endsAt")
    if start is None or (ending and ending <= start):
        raise ValueError("開始日時が未設定または日時の逆転")
    if start <= now:
        return None
    if item["status"] != "review":
        raise ValueError("過去扱いの日時が未来です")
    title = item.get("title") or item["name"]
    venue = item["venue"]
    if not title or venue not in ("石川図書館", "石川多目的ドーム", "石川体育館", "石川会館") or re.search("中止|延期|見送り|取りやめ", title):
        raise ValueError("名称・会場・開催状況を確認してください")
    if kind == "library" and item.get("checks") != dict(title=True, date=True, weekday=True, time=True):
        raise ValueError("表と画像の照合が未完了です")
    url = item.get("url") or report["url"]
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOSTS[kind] or not parts.path.startswith("/"):
        raise ValueError("原典URLが不正です")
    related_urls = []
    for related in [*report.get("relatedUrls", []), *item.get("relatedUrls", [])]:
        source = urlsplit(related)
        if source.scheme != "https" or source.netloc not in set(HOSTS.values()):
            raise ValueError("関連URLが不正です")
        if related != url and related not in related_urls:
            related_urls.append(related)
    if kind == "library":
        url += "#page=" + str(int(item["page"]))
    return dict(title=title, venue=venue, startsAt=start.isoformat(timespec="minutes"),
                endsAt=ending.isoformat(timespec="minutes") if ending else None, url=url, group=kind, checkedAt=checked.isoformat(timespec="seconds"),
                status="review", autoPublish=False, relatedUrls=related_urls)


def merge(reports, now):
    """開始済みを除外。日程表は直近1件に絞り、同日同名の時刻の衝突は隔離する。"""
    if now.tzinfo is None:
        raise ValueError("判定時刻にタイムゾーンが必要です")
    errors, groups, counts = [], defaultdict(list), {}
    for kind in FILES:
        report = reports.get(kind)
        try:
            if kind == "library":
                items = report
                if not isinstance(items, list) or not items:
                    raise ValueError("月刊資料がありません")
                report = {}
            else:
                if not isinstance(report, dict) or report.get("autoPublish") is not False:
                    raise ValueError("試験結果がありません")
                items = report["items"]
                if not isinstance(items, list):
                    raise ValueError("入力の形式を確認してください")
                checked = parse_time(report["checkedAt"])
                if checked > now or now - checked > timedelta(hours=24):
                    raise ValueError("古い集計または未来の記録です")
                if any(r.get("failed") for r in report.get("issues", [])):
                    raise ValueError("取得に失敗した情報源があります")
            selected = []
            pending = len(report.get("issues", []))
            for item in items:
                if kind == "library" and item.get("status") == "failed":
                    raise ValueError("図書館資料の取得またはOCR失敗")
                if item.get("autoPublish") is not False:
                    raise ValueError("公開不可の指定を確認できません")
                if item.get("status") == "duplicate":
                    continue
                if kind == "library" and not (item.get("startsAt") or item.get("eventStartsAt")):
                    pending += 1
                    continue
                row = inspect(kind, item, report, now)
                if row:
                    selected.append(row)
            if kind == "calendar":
                if len({r["startsAt"][:10] for r in selected}) != len(selected):
                    raise ValueError("観光闘牛の日程表に同じ日の案内が複数あります")
                selected = sorted(selected, key=lambda r: r["startsAt"])[:1]
            for r in selected:
                groups[key(r["title"]), key(r["venue"]), r["startsAt"][:10]].append(r)
            counts[kind] = dict(future=len(selected), pending=pending)
        except (TypeError, KeyError, ValueError, AttributeError) as exc:
            errors.append(dict(group=kind, reason=str(exc) if isinstance(exc, ValueError) else "データ形式を確認"))
    rows = []
    for matches in groups.values():
        if len({(r["startsAt"], r["endsAt"]) for r in matches}) > 1:
            errors.append(dict(group=matches[0]["group"], reason="同じ会場・行事・日で時刻が競合"))
            continue
        row = matches[0]
        for other in matches[1:]:
            for url in [other["url"], *other["relatedUrls"]]:
                if url != row["url"] and url not in row["relatedUrls"]:
                    row["relatedUrls"].append(url)
        rows.append(row)
    rows.sort(key=lambda r: (r["startsAt"], r["title"]))
    return dict(asOf=now.isoformat(timespec="seconds"), counts=counts, issues=errors,
                complete=not errors, items=rows, autoPublish=False)


def read_folder(folder):
    result = {}
    for kind, name in FILES.items():
        try:
            result[kind] = json.loads((folder / name).read_text("utf-8-sig"))
        except (OSError, ValueError):
            result[kind] = None
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="検証済みJSONの保管場所")
    parser.add_argument("out", type=Path)
    parser.add_argument("--as-of", help="過去の結果の再現用。タイムゾーン付きのISO日時")
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    now = parse_time(args.as_of) if args.as_of else datetime.now(JST)
    report = merge(read_folder(args.folder), now)
    with args.out.open("x", encoding="utf8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
    print("保留日程", len(report["items"]), "取得・集計エラー", len(report["issues"]), "掲載なし")
    if not report["complete"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
