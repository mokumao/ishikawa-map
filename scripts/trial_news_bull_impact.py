"""保存候補から闘牛の誤統合だけを切り分けた場合の影響を集計する。外部送信・公開操作なし。"""
from copy import deepcopy
from datetime import datetime
from collections import Counter
from pathlib import Path
import argparse
import json

from trial_news_bull_audit import BLOG, VENUE
from trial_news_pdf_links import ROOT
from trial_ishikawa_news import JST


def compare(snapshot, audit, now):
    if audit["snapshotUpdated"] != snapshot["updated"]:
        raise ValueError("判定元の更新日時が異なります")
    checked = datetime.fromisoformat(audit["checkedAt"])
    if checked > now or (now - checked).total_seconds() > 86400:
        raise ValueError("原典の再確認が必要です")
    before = {row["id"]: row for row in snapshot["candidates"]}
    if len(before) != len(snapshot["candidates"]):
        raise ValueError("同じIDが複数あります")
    simulated = deepcopy(before)
    verified = {}
    for row in audit["items"]:
        candidate = before.get(row["id"])
        if (not candidate or candidate["url"] != row["url"] or candidate["sourceId"] != BLOG
                or row.get("autoPublish") is not False or row.get("venue") != VENUE):
            raise ValueError("原典の照合記録が不一致です")
        if row["id"] in verified:
            raise ValueError("照合記録の重複")
        verified[row["id"]] = row

    held = []
    for cid, item in simulated.items():
        if item.get("sourceId") != BLOG or item.get("manualDecision"):
            continue
        if item.get("status") in {"expired", "rejected"}:
            continue
        if cid not in verified:
            if item["status"] == "published":
                item["status"] = "review"
                held.append(cid)
            continue
        check = verified[cid]
        starts = datetime.fromisoformat(check["eventStartsAt"])
        if starts <= now or check["status"] != "review":
            item["status"] = "pastStart"
            continue
        item.update(status="preview", eventStartsAt=check["eventStartsAt"], duplicateOf=None,
                    relatedUrls=[], fingerprint=check["fingerprint"])
    changed = sorted(cid for cid in simulated if simulated[cid] != before[cid])
    require_ok = all(before[cid]["sourceId"] == BLOG and not before[cid].get("manualDecision") for cid in changed)
    if not require_ok:
        raise RuntimeError("対象外の変更を検出しました")
    return dict(snapshotUpdated=snapshot["updated"], asOf=now.isoformat(timespec="seconds"),
                total=len(before), unchanged=len(before) - len(changed), changedIds=changed,
                held=held, previewOnly=[cid for cid in changed if simulated[cid]["status"] == "preview"],
                beforeCounts=dict(Counter(item["status"] for item in before.values())),
                simulatedCounts=dict(Counter(item["status"] for item in simulated.values())),
                autoPublish=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("audit", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    result = compare(json.loads(args.snapshot.read_text("utf-8-sig")), json.loads(args.audit.read_text("utf8")),
                     datetime.now(JST))
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print("比較対象", result["total"], "差分", len(result["changedIds"]), "自動掲載なし")


if __name__ == "__main__":
    main()
