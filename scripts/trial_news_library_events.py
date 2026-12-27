"""石川図書館の行事一覧と個別告知を照合する試験。公開データは更新しない。"""
import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urljoin

import trial_ishikawa_news as site
import trial_news_twenty as sources
from trial_news_pdf_links import ROOT

INDEX = sources.SOURCES[20][1]
FOLDER = INDEX.rsplit("/", 1)[0] + "/"
VENUE = "石川図書館"
DATE = r"(?:20\d\d|令和\d{1,2})年\d{1,2}月\d{1,2}日\([月火水木金土日](?:曜日)?\)"
TIME = r"(?:午前|午後)\d{1,2}時(?:\d{1,2}分|半)?"
SINGLE = re.compile(rf"({DATE})({TIME})~(?:\(約\d+分\))?")
SHARED = re.compile(rf"1({DATE})2({DATE})いずれも({TIME})~")
SEPARATE = re.compile(rf"1({DATE})({TIME})~2({DATE})({TIME})~")
CHANGE = re.compile(r"中止|延期|変更|休止|休館|見送り|取りやめ|未定|振替|受付終了|満員|開催終了|終了しました")
PLACE = re.compile(r"(?:うるま市立)?石川図書館(?:\([0-9\-ー−]{9,16}\))?")


def compact(s):
    return re.sub(r"\s+", "", site.clean(s)).replace("〜", "~")


def stamp(date, time):
    day = sources.day(date)
    if "月火水木金土日"[day.weekday()] != date.split("(")[1][0]:
        raise ValueError("曜日と日付が不一致")
    m = re.fullmatch(r"(午前|午後)(\d{1,2})時(?:(\d{1,2})分|(半))?", time)
    if not m or not 1 <= int(m[2]) <= 12:
        raise ValueError("時刻を確認できません")
    hour = int(m[2]) % 12 + (12 if m[1] == "午後" else 0)
    minute = int(m[3] or (30 if m[4] else 0))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=site.JST)


def dates(value):
    value = compact(value)
    if m := SINGLE.fullmatch(value):
        return [stamp(m[1], m[2])]
    if m := SHARED.fullmatch(value):
        times = [stamp(m[1], m[3]), stamp(m[2], m[3])]
    elif m := SEPARATE.fullmatch(value):
        times = [stamp(m[1], m[2]), stamp(m[3], m[4])]
    else:
        raise ValueError("日時の形式を確認してください")
    if times[0] >= times[1]:
        raise ValueError("複数日程が重複または逆順です")
    return times


def key(title):
    title = re.sub(r"^(令和\d+年度)?(?:冬の行事)?", "", compact(title))
    return re.sub(r"のお知らせ!?\(石川図書館\)$", "", title)


def linked_notices(root):
    links = {}
    for anchor in root.xpath("//a[@href]"):
        label = site.text(anchor)
        url = urljoin(INDEX, anchor.get("href"))
        if not compact(label).endswith("(石川図書館)") or not re.fullmatch(re.escape(FOLDER) + r"(?:p)?\d+\.html", url):
            continue
        if "お知らせ" in label and url != INDEX:
            links.setdefault(key(label), set()).add(url)
    return links


def section_rows(root):
    contents = root.xpath("//*[@id='tmp_contents']")
    if len(contents) != 1:
        raise ValueError("一覧の本文領域が不明です")
    active = False
    seen = 0
    heading = None
    result = {}
    for node in contents[0].xpath(".//h2|.//h3|.//table"):
        if node.tag == "h2":
            active = site.text(node) == VENUE
            seen += int(active)
            heading = None
        elif active and node.tag == "h3":
            heading = site.text(node)
        elif active and heading:
            result.setdefault(key(heading), []).append((heading, node))
            heading = None
    if seen != 1 or not result:
        raise ValueError("石川館の行事欄を特定できません")
    return result


def read_table(table):
    rows = table.xpath(".//tr")
    if len(rows) != 2 or CHANGE.search(compact(site.text(table))):
        raise ValueError("行事表の行数または変更情報を確認してください")
    headers = rows[0].xpath("./th|./td")
    if headers and headers[0].get("rowspan") == "2" and not site.text(headers[0]):
        headers = headers[1:]
    labels = [compact(site.text(h)) for h in headers]
    fields = rows[1].xpath("./th|./td")
    if labels != ["参加対象", "日時", "場所"] or len(fields) != 3:
        raise ValueError("行事表の見出しと欄が不一致です")
    if compact(site.text(fields[2])) != VENUE:
        raise ValueError("会場が石川図書館と一致しません")
    # 日時欄の末尾の申込条件と問合せ電話番号は保存しない。
    value = compact(site.text(fields[1]))
    when, _, note = value.partition("申込不要")
    if re.search(r"\d+月|\d+日|\d+時|\d:\d|午前|午後|会場|場所", note):
        raise ValueError("別日程または会場の注記があります")
    return dates(when)


def read_notice(root, expected):
    title = site.select(root, "//h1")
    body = compact(site.select(root, "//*[@id='tmp_contents']"))
    if (key(title) != expected or not compact(title).endswith("(石川図書館)")
            or CHANGE.search(compact(title) + body)):
        raise ValueError("行事名または変更情報の照合が必要です")
    lines = [compact(site.text(n)) for n in root.xpath("//*[@id='tmp_contents']//p") if site.text(n)]
    places = [i for i, line in enumerate(lines) if line.startswith("場所:")]
    starts = [i for i, line in enumerate(lines) if line.startswith("日時:")]
    if len(places) != 1 or len(starts) != 1 or not 1 <= places[0] - starts[0] <= 2:
        raise ValueError("個別告知の日時と場所が不明です")
    if not PLACE.fullmatch(lines[places[0]][3:]):
        raise ValueError("個別告知の会場が不一致です")
    stamp_lines = "".join(lines[starts[0]:places[0]])[3:]
    if len(re.findall(r"\d+月\d+日", body)) != len(re.findall(r"\d+月\d+日", stamp_lines)):
        raise ValueError("個別告知に別の日付があります")
    return dates(stamp_lines)


def collect(reader, now):
    root = site.page(reader(INDEX))
    listing = section_rows(root)
    notices = linked_notices(root)
    checked = now.isoformat(timespec="seconds")
    if not notices or len(notices) > 12:
        raise ValueError("個別のお知らせリンクを確認してください")
    matches, issues = [], []
    blocked = False
    for name, urls in sorted(notices.items()):
        if blocked:
            issues.append({"title": name, "reason": "取得制限のため中断", "failed": True})
            continue
        if len(urls) != 1 or len(listing.get(name, [])) != 1:
            issues.append({"title": name, "reason": "一覧と個別告知を一意に照合できません"})
            continue
        title, table = listing[name][0]
        url = next(iter(urls))
        try:
            if CHANGE.search(compact(title)):
                raise ValueError("一覧の表題に開催変更の可能性があります")
            times = read_table(table)
            doc = site.page(reader(url))
            if times != read_notice(doc, name):
                raise ValueError("一覧と個別告知の日時が一致しません")
            updated = site.stamp(site.select(doc, "//*[@id='tmp_update']"))
        except sources.ERRORS as exc:
            blocked = getattr(exc, "code", None) in (403, 429)
            failed = not isinstance(exc, ValueError)
            reason = "原典を取得できません" if failed else str(exc)
            issues.append({"title": title, "url": url, "reason": reason, "failed": failed})
            continue
        for when in times:
            starts = when.isoformat(timespec="minutes")
            fingerprint = sha256(f"{name}|{VENUE}|{starts}".encode()).hexdigest()
            matches.append(dict(
                id=fingerprint[:20], fingerprint=fingerprint, title=title, url=url,
                relatedUrls=[INDEX], sourceId="IS-20", sourceName="うるま市立図書館", sourceType="official",
                localEvidence=[VENUE], venue=VENUE, localScore=75, confidence=90, category="event",
                publishedAt=None, updatedAt=updated, discoveredAt=checked, checkedAt=checked,
                eventStartsAt=starts, eventEndsAt=None, status="expired" if when <= now else "review",
                reviewReasons=["開始時刻を経過"] if when <= now else ["初回公開日時が不明。公開前に変更を再確認"],
                autoPublish=False,
            ))
    return dict(checkedAt=checked, indexUrl=INDEX,
                indexUpdatedAt=site.stamp(site.select(root, "//*[@id='tmp_update']")),
                listedTitles=len(listing), linkedNotices=len(notices),
                items=matches, issues=issues, autoPublish=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    result = collect(sources.Reader(), datetime.now(site.JST))
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print("照合済み日程", len(result["items"]), "要確認", len(result["issues"]), "自動掲載なし")
    if any(x.get("failed") for x in result["issues"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
