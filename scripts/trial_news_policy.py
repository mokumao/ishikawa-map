"""石川ニュースの掲載条件を非公開で比較する。公開用ファイル・既存の試験結果は使い回さない。"""
import argparse
from collections import Counter
from datetime import date, datetime, time
from functools import lru_cache
import json
from pathlib import Path
import re

import recheck_trial_news as review
import trial_ishikawa_news as trial

EVENT = re.compile("はたちの集い|芝居|講座|講演会|演奏会|発表会|おはなし会|工作教室|上映会|音楽会|公演|説明会")
RESTRICTED = re.compile("交通規制|駐車場について|ごみ収集|休館|休所|工事|通行|利用停止|安全|見合わ|再調整|開催未定|災害|防災|不審者|募集締切")


def city_venue(row, doc):
    """問い合わせ先や駐車場の所在地は会場の根拠にしない。"""
    body = trial.select(doc, "//*[@id='tmp_contents']")
    # 市の単日行事。日付のほか会場と開始時刻が明記されていること。
    if not set(EVENT.findall(row["title"])).intersection(EVENT.findall(body)):
        return None
    if RESTRICTED.search(row["title"] + " " + body):
        return None
    labels = re.findall(r"(?:開催)?(?:場所|会場)\s*:?\s*(?:うるま市(?:立)?)?"
                        r"(石川会館|石川図書館|石川多目的ドーム|石川体育館|石川歴史民俗資料館)(?=[\s(]|$)", body)
    if len(labels) != 1 or not ({labels[0], "うるま市石川"} & set(row["localEvidence"])):
        return None
    date_fields = re.findall(r"(?:開催日(?:時)?|日時)\s*:?\s*((?:令和\d+|20\d\d)年\d+月\d+日"
                             r"(?:\([月火水木金土日](?:曜日)?\))?)([^。]*?)(?=場所|会場|。|$)", body)
    if len(date_fields) != 1 or len(re.findall(r"(?:開催日時?|日時)\s*:?\s*(?:令和\d+|20\d\d)年", body)) != 1:
        return None
    day, details = date_fields[0]
    if not re.search(r"(?:[01]?\d|2[0-3])(?:時|:[0-5]\d)", details):
        return None
    start, _, issue = trial.period("日時 " + day, single=True)
    if issue or str(start) != row["eventStartsAt"] or re.search(r"\d+月\d+日|翌日|ほか|他会場|問合|問い合わせ", details):
        return None
    return labels[0]


def next_show(doc, now):
    """会場と開催日が同じ日程表にある回だけを扱う。時間は特別開催と通常で別々。"""
    shows = {}
    for dl in doc.xpath("//dl[contains(@class,'togyu')]"):
        venue = trial.select(dl, "./dt[normalize-space()='会場']/following-sibling::dd[1]")
        if "石川多目的ドーム" not in venue:
            continue
        for dt in dl.xpath("./dt"):
            if trial.text(dt) != "日程" and "特別開催" not in trial.text(dt):
                continue
            body = trial.select(dt, "./following-sibling::dd[1]")
            end = re.search(r"開始\s*\d\d?:\d\d\s*[~〜]\s*(\d\d?):(\d\d)", body)
            cutoff = time(int(end[1]), int(end[2])) if end else time(23, 59, 59)
            year = None
            for y, m, d, w in re.findall(r"(?:(20\d\d)年\s*)?(\d\d?)月(\d\d?)日(?:\(([月火水木金土日]))?", body):
                year = int(y) if y else year
                if not year:
                    raise ValueError("日程の年が不明")
                day = date(year, int(m), int(d))
                if w and "月火水木金土日"[day.weekday()] != w:
                    raise ValueError("日程表の曜日が不一致")
                if day in shows and shows[day] != cutoff:
                    raise ValueError("日程表の終了時刻が不一致")
                shows[day] = cutoff
    return {str(d): datetime.combine(d, shows[d], trial.JST) for d in sorted(shows)
            if datetime.combine(d, shows[d], trial.JST) > now}


def apply_event_rule(row, doc, now):
    """review のうち、公開日時だけが不明な一次情報を試験上で区別する。"""
    city = row["sourceId"] in ("IS-01", "IS-02") and trial.same_site(trial.URLS[0], row["url"])
    # 旧試験では催し名が限られ、開始日だけの講座などは必ず「終了日が不明」となった。
    # 同日の終了時刻が明記されている場合のみ、追加で単日開催を認める。
    if (city and row.get("group") == "pending" and row["eventStartsAt"]
            and set(row["reviewReasons"]) == {"終了日が不明", review.UNKNOWN} and city_venue(row, doc)):
        day = date.fromisoformat(row["eventStartsAt"])
        end = review.end_time(trial.select(doc, "//*[@id='tmp_contents']"), day)
        if end and end > now:
            row = dict(row, group="dated", reviewReasons=[review.UNKNOWN],
                       eventEndsAt=str(day), expiresAt=end.isoformat())
    if not (row.get("group") == "dated" and row["status"] == "review"
            and row["reviewReasons"] == [review.UNKNOWN] and row["publishedAt"] is None
            and row["category"] == "event" and row["contentCheck"] == "checked"
            and not row["duplicateOf"] and row["localScore"] >= 60
            and row["eventStartsAt"] and row["eventStartsAt"] == row["eventEndsAt"]
            and row["expiresAt"] and datetime.fromisoformat(row["expiresAt"]) > now):
        return row
    row = row.copy()
    if city:
        body = trial.select(doc, "//*[@id='tmp_contents']")
        venue = city_venue(row, doc)
        if not venue:
            return row
        end = review.end_time(body, date.fromisoformat(row["eventEndsAt"]))
        if end:
            row["expiresAt"] = end.isoformat()
            if end <= now:
                return dict(row, status="expired", group="expired")
        basis = "うるま市の個別案内で日時・会場を確認"
    elif row["sourceId"] == "IS-09" and row["url"] == trial.URLS[8] and row["title"] == "観光闘牛":
        body = trial.text(doc)
        if "観光闘牛" not in body:
            return row
        venue = "石川多目的ドーム"
        try:
            shows = next_show(doc, now)
        except ValueError as exc:
            return dict(row, group="conflict", reviewReasons=[review.UNKNOWN, str(exc)])
        if not shows:
            return dict(row, status="expired", group="expired", remainingDates=[])
        first = next(iter(shows))
        row.update(remainingDates=list(shows), eventStartsAt=first, eventEndsAt=first,
                   expiresAt=shows[first].isoformat())
        basis = "主催者の日程表で次回と会場を確認"
    else:
        return row
    if (trial.ALERT.search(body) or review.CHANGE.search(body)
            or re.search("開催見合|開催未定|変更のお知らせ|休演|取り消し|開催を取り止め", body)):
        return dict(row, group="safety", reviewReasons=[review.UNKNOWN, "開催変更・安全情報を確認"])
    return dict(row, status="collected", group="eventCandidate", venue=venue, basis=basis,
                localEvidence=sorted(set(row["localEvidence"]) | {venue}),
                confidence=85, reviewReasons=[], publicationNote=review.UNKNOWN)


def compare(read, now):
    # 同じページを二度取得せず、同一時点の内容で新旧を比較する。本文はディスクに保存しない。
    now = now.astimezone(trial.JST)
    cached = lru_cache(maxsize=None)(read)
    source = trial.collect(cached, now)
    subset = review.run(source, cached, now)
    checked = {r["id"]: r for r in subset["items"]}
    rows = []
    for original in source["items"]:
        old = checked.get(original["id"], original)
        row = old
        if old.get("group") in ("dated", "pending") and old["sourceId"] in ("IS-01", "IS-02", "IS-09"):
            row = apply_event_rule(old, trial.page(cached(old["url"])), now)
        rows.append(dict(row, before=old["status"]))
    cached.cache_clear()
    return dict(checkedAt=source["checkedAt"], counts=source["counts"], errors=source["errors"],
                before=dict(Counter(r["before"] for r in rows)),
                after=dict(Counter(r["status"] for r in rows)), items=rows)


def report(result):
    before, after = result["before"], result["after"]
    lines = ["# 石川ニュース　開催日と会場による判定試験", "", f"確認時刻　{result['checkedAt']}（日本時間）",
             "", "同じ取得結果を従来の条件と新しい条件で比較しています。石川マップへの公開は行っていません。",
             "", "| 判定 | 従来 | 今回 |", "|---|---:|---:|"]
    for key, label in trial.LABELS.items():
        lines.append(f"| {label} | {before.get(key, 0)} | {after.get(key, 0)} |")
    lines += ["", "一般ニュースの掲載期間は原則7日間です。公開日時の例外は、"
              "今回確認した市の個別行事案内と観光闘牛の主催者日程表に限定しています。"
              "休館・交通規制・安全情報には適用しません。", ""]
    for label, status, added in [("今回追加した候補", "collected", True), ("従来からの候補", "collected", False),
                                 ("引き続き保留", "review", False)]:
        lines += ["## " + label, ""]
        for row in sorted(result["items"], key=lambda r: r["eventStartsAt"] or "9999"):
            if row["status"] != status or (row.get("group") == "eventCandidate") != added:
                continue
            title = re.sub(r"([\[\]<>\\])", r"\\\1", row["title"])
            lines.append(f"- [{title}](<{row['url']}>)　{row['sourceName']}")
            if status == "review":
                lines.append("  - " + " ／ ".join([*row["reviewReasons"], row.get("note", "")]).rstrip(" ／"))
                continue
            start, end = row["eventStartsAt"], row["eventEndsAt"]
            when = start if start == end else f"{start} 〜 {end}"
            if row.get("remainingDates"):
                when = "次回以降　" + "、".join(row["remainingDates"])
            if row.get("expiresAt") and "23:59:59" not in row["expiresAt"]:
                when += "（終了 " + row["expiresAt"][11:16] + "）"
            lines.append(f"  - {when}　{row.get('venue') or '、'.join(row['localEvidence'])}")
            if added:
                lines.append(f"  - {row['basis']}。初回公開日時は不明のままです。")
            if row.get("note") and row["sourceId"] != "IS-09":
                lines.append("  - " + row["note"])
        lines.append("")
    if result["errors"]:
        lines += ["## 取得エラー", ""] + [f"- {name}　{msg}" for name, _, msg in result["errors"]]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="リポジトリ外の新規フォルダー")
    out = parser.parse_args().out.resolve()
    if out.exists() or out.is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("リポジトリ外の未使用の出力先を指定してください")
    result = compare(trial.Reader(), datetime.now(trial.JST))
    out.mkdir(parents=True)
    (out / "comparison.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "report.md").write_text(report(result), encoding="utf-8")
    print(result["before"], result["after"], "取得エラー", len(result["errors"]))
    return int(bool(result["errors"] or any(r.get("group") == "failed" for r in result["items"])))


if __name__ == "__main__":
    raise SystemExit(main())
