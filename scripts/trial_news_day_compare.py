"""同じ記事が掲載対象に到達しない理由を記録する。取得率・合否の採点には用いない。"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urldefrag

from trial_news_agenda import parse_time
from trial_news_pdf_links import ROOT


def key(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "")).casefold()


def classify(event, records):
    day = parse_time(event["startsAt"]).date()
    title = key(event["title"])
    source = urldefrag(event["url"]).url
    matched, references = [], []
    for row in records:
        url = urldefrag(row["url"]).url
        links = {urldefrag(s).url for s in row.get("relatedUrls", [])}
        name = key(row["title"])
        text = " ".join((name, key(row.get("displayTitle")), key(row.get("summary"))))
        same_day = bool(row.get("eventStartsAt")) and parse_time(row["eventStartsAt"]).date() == day
        # 関連リンクや一致する日付だけでは、別の大会を誤って数える。
        title_hit = bool(title and title in name)
        if event["group"] == "media":
            title_hit = key(event["venue"]) in name and "マルシェ" in name and "マルシェ" in title
        if title_hit and same_day:
            matched.append(row)
        elif source == url or source in links or title in text:
            references.append(row)
    status = Counter(row["status"] for row in matched)
    if not matched:
        result = "referenceOnly" if references else "notIdentified"
    elif len(status) == 1 and "duplicate" in status:
        result = "duplicatesOnly"
    elif "published" in status:
        result = "publishedCandidate"
    elif "review" in status:
        result = "review"
    else:
        result = "check"
    return dict(startsAt=event["startsAt"], group=event["group"], statusCounts=dict(status),
                referenceCount=len(references), result=result, trialStatus=event["status"],
                recordIds=sorted(row["id"] for row in matched))


def compare(snapshot, agenda):
    if agenda.get("autoPublish") is not False or not agenda.get("complete") or agenda.get("issues"):
        raise ValueError("集約が未完了または公開設定が不正です")
    if parse_time(snapshot["updated"]) > parse_time(agenda["asOf"]):
        raise ValueError("判定時刻より後の候補データです")
    records = snapshot["candidates"]
    if len({r["id"] for r in records}) != len(records) or snapshot["count"] != len(records):
        raise ValueError("候補件数が一致しないかIDに重複があります")
    rows = []
    for item in agenda["items"]:
        if not item["title"].strip() or item["autoPublish"] is not False or item["status"] != "review":
            raise ValueError("未確認候補以外が含まれます")
        rows.append(classify(item, records))
    sources = snapshot.get("sourceResults") or []
    source_counts = Counter(s.get("status") or "unknown" for s in sources)
    unresolved = [s.get("id") for s in sources if s.get("status") != "success"]
    return dict(snapshotUpdated=snapshot["updated"], asOf=agenda["asOf"], candidateCount=len(records),
                sourceCounts=dict(source_counts), unconfirmedSources=unresolved,
                dailyTrialEligible=False,
                summary=dict(Counter(row["result"] for row in rows)), rows=rows, autoPublish=False,
                note="時点と調査範囲が異なるため採点不可。未特定は未取得の断定を意味しない。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("agenda", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    result = compare(json.loads(args.snapshot.read_text("utf-8-sig")), json.loads(args.agenda.read_text("utf-8-sig")))
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print("現行の取得状況", result["sourceCounts"] or "不明", "未確認", result["unconfirmedSources"])
    print(result["summary"], result["note"])


if __name__ == "__main__":
    main()
