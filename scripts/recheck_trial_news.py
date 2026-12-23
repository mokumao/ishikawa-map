"""非公開の収集結果から保留分だけを再取得し、変更点を別フォルダーに記録する。"""
import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from lxml import etree

import trial_ishikawa_news as trial


GROUPS = {
    "candidate": "日程候補に追加",
    "dated": "日程・会場を確認、初回公開日時のみ不明",
    "expired": "対象期間が終了",
    "safety": "安全情報・変更の確認が必要",
    "conflict": "日付・曜日の矛盾",
    "pending": "期間や対象の確認が必要",
    "failed": "再取得・再確認できず",
}
UNKNOWN = "原典の公開日時不明"
WEATHER = re.compile(
    r"天候により内容変更・中止の場合あり|天候による変更・中止について|"
    r"悪天候時は開催を中止し、事前にご連絡いたします。|"
    r"中止(?:となる場合があります|する場合があります)"
)
CHANGE = re.compile(r"取り[や止]め|振替|日程変更|休演|休館決定|開催しません|開催を取り消|満席|受付終了|休止中")


def slash_dates(body):
    """巡業の開催日欄にある全日程を検査。空欄や別形式との混在時は保留。"""
    field = re.search(r"巡業開催日\s*:?\s*(.*?)\s*■会場", body)
    if not field:
        return []
    pattern = re.compile(r"(20\d\d)/(\d{1,2})/(\d{1,2})\(([月火水木金土日])\)")
    rest = pattern.sub("", field[1])
    if re.sub(r"\s+|\d{1,2}:\d{2}|会場|開場|開演", "", rest):
        return []
    dates = []
    for y, m, d, weekday in pattern.findall(field[1]):
        day = date(int(y), int(m), int(d))
        if "月火水木金土日"[day.weekday()] != weekday:
            raise ValueError("巡業の日付と曜日が不一致")
        dates.append(day)
    return sorted(set(dates))


def month_over(row, body, today):
    """対象月の終了だけを判断する。月末を休所日にはしない。"""
    match = re.fullmatch(r"(\d{1,2})月の休所日について", row["title"])
    if not match or not row["publishedAt"] or "【休所日】" not in body:
        return False
    published = date.fromisoformat(row["publishedAt"][:10])
    month = int(match[1])
    if not 1 <= month <= 12 or "年末年始" in body or "翌月" in body:
        return False
    if set(map(int, re.findall(r"(\d+)月", body))) != {month}:
        return False
    first = date(published.year + int(published.month == 12 and month == 1), month, 1)
    if not -30 <= (first - published).days <= 31:
        return False
    days = re.findall(r"(\d{1,2})日?\(([月火水木金土日])\)", body)
    if not days or any("月火水木金土日"[first.replace(day=int(d)).weekday()] != w for d, w in days):
        return False
    return today >= (first.replace(day=28) + timedelta(days=4)).replace(day=1)


def end_time(body, day):
    match = re.search(rf"{day.year}年{day.month}月{day.day}日(?:\([月火水木金土日]\))?\s*"
                      r"(\d\d?:\d\d)\s*[~〜]\s*(\d\d?:\d\d)", body)
    if match:
        start, end = [datetime.strptime(t, "%H:%M").time() for t in match.groups()]
        if end > start:
            return datetime.combine(day, end, trial.JST)
    return None


def confirm_library(doc, rows):
    """同日の別催事、他館、終了済みの行事は照合結果に混ぜない。"""
    matches = []
    for h in doc.xpath("//*[@id='tmp_contents']//h3"):
        if trial.select(h, "preceding::h2[1]") != "石川図書館":
            continue
        table = h.xpath("following::*[self::table or self::h2 or self::h3][1]")
        if not table or table[0].tag != "table":
            continue
        detail = trial.text(table[0])
        if "石川図書館" not in detail or trial.ALERT.search(detail):
            continue
        dates = re.findall(r"(?:令和\d+|20\d\d)年\d+月\d+日(?:\([月火水木金土日]\))?", detail)
        if len(dates) != 1:
            continue
        day, _, issue = trial.period("日時 " + dates[0], single=True)
        title = trial.text(h)
        for row in rows:
            if (not issue and len(title) >= 6 and title in row["title"]
                    and "石川図書館" in row["localEvidence"] and str(day) == row["eventStartsAt"]):
                matches.append(row)
    return matches


def recheck(old, doc, now):
    i = int(old["sourceId"][3:]) - 1
    title = old["title"]
    row = dict(old, checkedAt=now.isoformat(timespec="seconds"), reviewReasons=[],
               eventStartsAt=None, eventEndsAt=None, expiresAt=None, relatedUrls=list(old["relatedUrls"]))
    today = now.date()
    if i == 8:
        body = "石川多目的ドーム"
        schedule = trial.bull_dates(doc)
        if trial.ALERT.search(trial.select(doc, "//dl[contains(@class,'togyu')]")):
            row["reviewReasons"].append("日程表に変更・中止の記載あり")
    else:
        body = trial.select(doc, trial.BODIES[i])
        if not body:
            raise ValueError("本文を取得できず")
        schedule = None
    if i in (0, 1):
        row["updatedAt"] = trial.stamp(trial.select(doc, "//*[@id='tmp_update']"))
    meta = doc.xpath("//meta[@property='article:published_time']/@content")
    if meta:
        published = datetime.fromisoformat(meta[0].replace("Z", "+00:00"))
        if not published.tzinfo or published > now:
            raise ValueError("公開日時の確認が必要")
        row["publishedAt"] = published.astimezone(trial.JST).isoformat()
    caution = WEATHER.sub("", body)
    warning = trial.ALERT.search(title + " " + caution) or CHANGE.search(title + " " + caution)
    if warning:
        row["reviewReasons"].append("中止・変更・安全情報の確認")
    trial.classify(row, i, caution, today, schedule=schedule)
    if row["status"] == "rejected":
        raise ValueError("石川の根拠を再確認できず")
    reasons = row["reviewReasons"] = list(dict.fromkeys(row["reviewReasons"]))
    note = ""
    days = []
    if i == 0 and "駐車場" in title and "巡業" in title:
        days = slash_dates(body)
        note = "巡業開催日欄にある全日程を確認"
    elif i == 5 and "式典" in title and "【式典概要】" in body:
        section = body.split("【式典概要】", 1)[1].split("会場", 1)[0]
        start, end, issue = trial.period(section, single=True)
        if not issue and start == end and end_time(section, end):
            days = [end]
            row["expiresAt"] = end_time(section, end).isoformat()
            note = "式典概要の日時を確認"
    elif i == 3 and not warning and month_over(row, body, today):
        row.update(status="expired", reviewReasons=[])
        note = "掲載時期・曜日と一致する休所案内の対象月が終了"
    if days:
        row.update(eventStartsAt=str(days[0]), eventEndsAt=str(days[-1]))
        row["expiresAt"] = row["expiresAt"] or f"{days[-1]}T23:59:59+09:00"
        reasons[:] = [s for s in reasons if s not in ("開催日・期間を特定できず", "有効期間を特定できず")]
        if datetime.fromisoformat(row["expiresAt"]) <= now:
            row["status"] = "expired"
        else:
            reasons.append("案内の適用対象を確認")
    if i == 2 and "星あそび" in title and row["eventEndsAt"]:
        ends = end_time(body, date.fromisoformat(row["eventEndsAt"]))
        if ends:
            row["expiresAt"] = ends.isoformat()
            if ends <= now:
                row["status"] = "expired"
        if not warning and caution != body:
            note = "天候による中止条件あり。予約の空き状況は未確認"
        if not ends or row["eventStartsAt"] != row["eventEndsAt"] or not meta:
            reasons.append("開催時間または公開日時を再確認")
    if i == 8:
        note = "次回以降の開催日を日程表で確認。別大会とは統合しない"
    if row["status"] == "expired":
        group = "expired"
    elif any("曜日" in s or "開始日より前" in s for s in reasons):
        group = "conflict"
    elif i == 1 and "行事案内" in title:
        group = "pending"
        note = "複数館の一覧。個別の行事ごとに照合"
    elif warning or any("中止" in s for s in reasons):
        group = "safety"
    elif reasons == [UNKNOWN] and row["eventStartsAt"] and row["eventEndsAt"] and row["localScore"] >= 60:
        group = "dated"
    elif not reasons and row["status"] == "collected" and row["eventEndsAt"] and row["publishedAt"]:
        group = "candidate"
    else:
        group = "pending"
    if group not in ("expired", "candidate"):
        row.update(status="review", confidence=60)
    row.update(group=group, note=note)
    return row


def run(previous, read, now):
    now = now.astimezone(trial.JST)
    rows, library = [], None
    for old in previous["items"]:
        if old["status"] != "review":
            continue
        try:
            i = int(old["sourceId"][3:]) - 1
            if i not in range(9) or not trial.same_site(trial.URLS[i], old["url"]):
                raise ValueError("個別の再取得対象外")
            doc = trial.page(read(old["url"]))
            row = recheck(old, doc, now)
            if i == 1 and "行事案内" in old["title"]:
                library = (doc, row)
        except (OSError, ValueError, etree.LxmlError) as exc:
            row = dict(old, group="failed", note=str(exc), contentCheck="unavailable",
                       checkedAt=now.isoformat(timespec="seconds"))
        rows.append(row)
    if library:
        doc, index = library
        for row in confirm_library(doc, [r for r in rows if r["group"] == "dated"]):
            if index["url"] not in row["relatedUrls"]:
                row["relatedUrls"].append(index["url"])
            row["note"] = "石川図書館の行事一覧とも題名・日付・会場が一致"
    return dict(checkedAt=now.isoformat(timespec="seconds"), baseline=previous["checkedAt"],
                totals=dict(Counter(r["group"] for r in rows)), items=rows)


def report(result):
    lines = ["# 石川ニュース　保留分の再確認", "", f"前回　{result['baseline']}　／　再確認　{result['checkedAt']}",
             "", f"前回保留の{len(result['items'])}件のみが対象です。公開や自動更新の設定変更はありません。",
             "初回公開日時が不明なものは引き続き保留です。市の更新日は初回公開日として扱っていません。",
             "", "| 再判定 | 件数 |", "|---|---:|"]
    for group, name in GROUPS.items():
        lines.append(f"| {name} | {result['totals'].get(group, 0)} |")
    for group, name in GROUPS.items():
        subset = [r for r in result["items"] if r["group"] == group]
        if not subset:
            continue
        lines += ["", "## " + name, ""]
        for row in sorted(subset, key=lambda r: r["eventStartsAt"] or "9999"):
            title = re.sub(r"([\[\]<>\\])", r"\\\1", row["title"])
            lines.append(f"- [{title}](<{row['url']}>)　{row['sourceName']}")
            if group == "failed":
                lines.append("  - " + row["note"])
                continue
            start, end = row["eventStartsAt"], row["eventEndsAt"]
            if row.get("remainingDates"):
                lines.append("  - 次回以降　" + "、".join(row["remainingDates"]))
            elif start and end and "ごみ収集" in title:
                lines.append(f"  - 家庭ごみ　年末最終 {start} ／ 年始再開 {end}")
            elif start:
                dates = start if start == end else start + " 〜 " + (end or "終了日未確認")
                if row["expiresAt"] and "23:59:59" not in row["expiresAt"]:
                    dates += " " + row["expiresAt"][11:16] + "終了"
                lines.append("  - " + dates)
            if row.get("updatedAt"):
                lines.append("  - 市の更新日　" + row["updatedAt"])
            notes = [row["note"], *row["reviewReasons"]]
            lines.append("  - " + " ／ ".join(filter(None, notes)))
            if "行事一覧とも" in row["note"]:
                lines.append(f"  - [市立図書館の行事一覧](<{row['relatedUrls'][-1]}>)")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="trial_ishikawa_news.py の results.json")
    parser.add_argument("--out", type=Path, required=True, help="リポジトリ外の新規フォルダー")
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists() or out.is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("リポジトリ外の未使用の出力先を指定してください")
    previous = json.loads(args.baseline.read_text(encoding="utf-8"))
    result = run(previous, trial.Reader(), datetime.now(trial.JST))
    out.mkdir(parents=True)
    (out / "review.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "report.md").write_text(report(result), encoding="utf-8")
    print(result["totals"])
    return int(bool(result["totals"].get("failed")))


if __name__ == "__main__":
    raise SystemExit(main())
