"""保存済みのニュースを使って重複判定を再試験する。公開用データの書き換えなし。"""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import argparse
import subprocess

import trial_news_twenty as w
from trial_ishikawa_news import clean, digest, JST, URLS


BLOG = "togyu-okinawa-blog"
TOUR = "uruma-official-bullfighting"


def rebuild_bulls(snapshot, today):
    """過去に上書きされたfingerprint、facilityId、開始日を照合の根拠にしない。"""
    result, groups = [], {}
    for orig in sorted(snapshot["candidates"], key=lambda x: x.get("publishedAt") or "", reverse=True):
        if orig.get("sourceId") not in (BLOG, TOUR):
            continue
        title = clean(orig["title"])
        body = clean(orig.get("summary") or "")
        url = orig["url"]
        row = {k: orig.get(k) for k in ("id", "title", "url", "publishedAt", "sourceId", "checkedAt")}
        row.update(previous=orig.get("status"), status="review", eventStartsAt=None,
                   duplicateOf=None, relatedUrls=[], fingerprint=digest(orig["id"]),
                   reason="保存記事の会場・日程・開催状況を要確認")
        result.append(row)
        if "今帰仁闘牛場" in body and "石川多目的ドーム" not in body:
            row.update(status="rejected", reason="主会場が今帰仁。関連案内の日付を石川の開催日にしない")
            continue
        if w.RISK.search(title + " " + body) or "今帰仁闘牛場" in body:
            row["reason"] = "中止・変更または複数会場を含むため独立して確認"
            continue
        if (orig.get("contentCheck") or {}).get("status") != "checked":
            continue
        if orig["sourceId"] == TOUR:
            match = re.fullmatch(r"石川多目的ドーム\s*観光闘牛の開催日程\(次回(" + w.DATE + r")\)", title)
            if not match or url != URLS[8]:
                continue
            raw, name = match[1], "観光闘牛"
        else:
            match = re.fullmatch(r"(" + w.DATE + r")\s*(.+大会)", title)
            if (not match or not re.fullmatch(r"https://togyu\.ti-da\.net/e\d+\.html", url)
                    or not re.search(r"場所\s*:?\s*(?:うるま市)?石川(?:多目的)?ドーム", body)):
                continue
            raw, name = match[1], re.sub(r"\s+", "", match[2])
            if name not in re.sub(r"\s+", "", body):
                continue
        try:
            day = w.day(raw)
            fields = re.findall(r"(?:日時|開催予定)\s*:\s*(" + w.DATE + ")", body)
            if not fields or any(w.day(field) != day for field in fields):
                continue
        except ValueError:
            continue
        # 同じ会場・同じ日でも、固有名が違う大会はまとめない。
        key = (name, str(day), "石川多目的ドーム")
        row.update(eventStartsAt=str(day), venue=key[2], fingerprint=digest("|".join(key)))
        if day < today:
            row.update(status="expired", reason="当該日程は終了")
        elif key in groups:
            other = groups[key]
            row.update(status="duplicate", duplicateOf=other["id"], reason="大会名・会場・日付が一致")
            if url != other["url"] and url not in other["relatedUrls"]:
                other["relatedUrls"].append(url)
        else:
            groups[key] = row
            row.update(status="collected", reason="保存データ上で一致。最新の開催状況は別途確認")
    return result

def checked_dates(raw):
    try:
        return [w.day(x) for x in raw]
    except ValueError:
        return []


def assess(row, f, now, hall_check=None):
    title, src = row["title"], row["sourceId"]
    today = now.date()
    if "error" in f:
        return "failed", f["error"]
    if f.get("scope") == "rss":
        if {"一般公開", "一般参加"} & set(f["terms"]):
            return "review", "学校の公開RSSに参加の手がかり。会場と参加条件を確認"
        return "limited", "学校RSSの説明文のみ。一般参加の根拠は未確認"
    if f.get("scope") == "page":
        return "limited", "本文だけに絞れず。運行区間や添付資料を別途確認"
    if f.get("scope") != "section":
        return "review", "本文の確認範囲が不明"
    if src == "IS-20":
        raw = f["dates"]
        if raw and "年度" in title:
            fiscal = re.search(r"令和(\d+)年度", title)
            if fiscal and all(re.fullmatch(r"\d+月\d+日(?:\([月火水木金土日](?:曜日)?\))?", x) for x in raw):
                raw = [str(2018 + int(fiscal[1]) + (int(x.split("月")[0]) < 4)) + "年" + x for x in raw]
        days = checked_dates(raw)
        if days and max(days) < today:
            return "expired", f"石川館の行事表で確認。最終日 {max(days)}"
        return "review", "定例の曜日だけでは休館日や開催変更を特定できない"
    if src == "IS-01" and "ごみ収集" in title:
        household = checked_dates(f.get("household", []))
        local = checked_dates(f.get("ishikawa", []))
        if (len(household) == len(local) == 2 and max(household[0], local[0]) < local[1] == household[1]
                and household[0].month == local[0].month == 12 and local[1].month == 1
                and (local[1] - min(local[0], household[0])).days <= 31
                and "石川地域" in f["local"] and not f["flags"]):
            row.update(serviceDates={"household": list(map(str, household)), "ishikawaNightSoil": list(map(str, local))},
                       expiresOn=str(local[1]))
            return ("expired" if today > local[1] else "candidate",
                    f"家庭ごみは{household[0]}、石川のし尿汲み取りは{local[0]}が年内最終。ともに{local[1]}再開")
        return "review", "家庭ごみとし尿汲み取りの区分・日付の再照合が必要"
    if "図書館の休館" in title:
        return "review", "休館期間の終了年に矛盾あり。再開予定日から逆算して補わない"
    if src == "IS-02" and "行事案内" in title:
        return "duplicate", "複数館の案内。石川館の個別行事をIS-20で照合済み"
    if src == "IS-02" and "うちなーむん" in title:
        return "excluded", "月ごとの選書案内。新しい開催日や募集期限の記載なし"
    if src == "IS-22" and "受付再開" in title:
        if (hall_check and hall_check["url"] == row["url"] and f["updatedAt"] == hall_check["updatedAt"]
                and hall_check["reopened"] < str(today)):
            return "expired", "公式画像で確認した受付再開日 " + hall_check["reopened"] + " は経過。ページ更新日は再開日ではない"
        return "review", "画像内の適用日を確認"
    if src == "IS-06" and "チケット" in title and f.get("usage") and f.get("sale") and not f["flags"]:
        start, end = f["usage"]
        if f["sale"][:10] < start <= end:
            row.update(eventStartsAt=start, eventEndsAt=end, saleStartsAt=f["sale"], expiresOn=end)
            return ("expired" if str(today) > end else "candidate",
                    f"販売開始 {f['sale']}。利用期間 {start} 〜 {end}。前日までの事前購入が必要")
    if src == "IS-06" and "年末年始" in title:
        return "review", "大晦日・元日の営業案内。年末年始全体の適用範囲は明記なし"
    if src == "IS-06" and "子ども団体" in title:
        return "review", "団体料金の適用終了日が不明"
    if src in ("IS-04", "IS-07") and ("危険" in f["flags"] or "休止" in title):
        return "review", "安全関連。利用再開日や解除の発表を別途確認"
    if src == "IS-03" and "開花終了" in f["flags"]:
        return "review", "展示終了は開花状況次第。終了日は未確定"
    if "整理券配布場所" in f["terms"] and "石川地区公民館" in f["local"]:
        return "excluded", "石川地区公民館は整理券配布場所。公演の開催地ではない"
    if src == "IS-32":
        return "review", "曜日限定のため最終開催日と年末の実施を確認。総合案内の終了日は流用しない"
    if row["previous"] == "review":
        return "review", "以前の保留理由を解消する根拠不足"
    if (src == "IS-01" and "血圧測定キャンペーン" in title and f.get("campaign")
            and "うるま市石川" in f["local"] and not f["flags"]):
        start, end = f["campaign"]
        row.update(eventStartsAt=start, eventEndsAt=end, expiresOn=end)
        return ("expired" if str(today) > end else "candidate",
                f"市の案内に石川地区の測定場所あり。県内在住者向け。期間 {start} 〜 {end}")
    if f.get("secondRound"):
        return "review", f"二次募集は{f['secondRound']}から。石川地区の空き枠・申込終了日は未確認"
    if "農業振興地域" in title and "石川地区公民館" in f["local"]:
        return "review", "公民館の説明会と市役所での申出受付は別日程。石川の対象地を確認"
    if not f["local"]:
        if f["links"]:
            return "limited", "本文に地域根拠なし。添付PDF内は未確認"
        return "excluded", "調査した本文に対象地域・施設の明記を確認できず"
    if "闘牛の楽しみ方" in title:
        return "duplicate", "常設ページ。観光闘牛の日程はIS-09で照合済み"
    if "勝連図書館" in title or "電子雑誌" in title:
        return "excluded", "他館の行事または問い合わせ先の記載"
    if src == "IS-06" and "スタッフ募集" in title:
        return "excluded", "求人案内。今回の一般向け行事候補には含めない"
    if re.search("申請書|施設案内|一覧表|予約方法|献立表|パンフレット|施設予約状況|事業実績|市指定の文化財", title):
        return "excluded", "常設資料・実績・予約表。開催情報は未確認"
    if "センター一覧" in title:
        return "review", "石川地区の施設に休止記載あり。再開は推定しない"
    if "みほそまつり" in title and f.get("updatedAt") and "GW" in title:
        year = f["updatedAt"][:4]
        days = checked_dates([year + "年" + x for x in f["dates"][:2]])
        if len(days) == 2 and days[0].month == days[1].month == 5 and max(days) < today:
            return "expired", "市の告知の年と曜日を照合。最終日 " + str(max(days))
    join = re.search(r"JOIN NOW(20\d\d)", title)
    if join and len(f["dates"]) == 1:
        days = checked_dates([join[1] + "年" + f["dates"][0]])
        if days and days[0] < today:
            return "expired", "タイトルの年と本文の開催日を照合。開催日 " + str(days[0])
    fiscal = re.search(r"令和(\d+)年度", title)
    if fiscal and "公民館講座" in title and (2019 + int(fiscal[1]), 4, 1) <= (today.year, today.month, today.day):
        return "expired", "対象年度が終了した公民館講座"
    if "URUMA LOVERS" in title.upper() and "YouTube" in title:
        return "excluded", "過去の動画配信一覧。開催告知とは区別"
    if "台風" in title:
        return "excluded", "古い台風時の告知を現在の規制として案内しない"
    dates = [d for x in f["dates"] if re.match(r"(?:令和\d+|20\d\d)年", x) for d in checked_dates([x])]
    if "終了しました" in f["flags"] or "終了いたしました" in f["flags"]:
        return "expired", "終了の告知あり"
    if dates and max(dates) < today and f.get("updatedAt") and f["updatedAt"] < str(today):
        return "excluded", "確認した年付きの日付は過去。今後の開催日は特定できず"
    return "review", "地域名あり。対象日・会場・参加条件を要確認"


def evaluate(source, facts, snapshot, now, hall_check=None):
    rows = []
    for old in source["items"]:
        if old["status"] not in ("skipped", "review"):
            continue
        f = facts[old["id"]]
        row = {k: old.get(k) for k in ("id", "title", "sourceId", "url", "publishedAt")}
        row.update(previous=old["status"], checkedAt=f.get("checkedAt"), scope=f.get("scope"),
                   localEvidence=f.get("local", []), updatedAt=f.get("updatedAt"))
        state, reason = assess(row, f, now, hall_check)
        row.update(status=state, reason=reason)
        rows.append(row)
    return dict(checkedAt=now.isoformat(timespec="seconds"), baseline=source["checkedAt"],
                baselineCandidates=sum(x["status"] == "collected" for x in source["items"]),
                snapshot=snapshot["updated"], bulls=rebuild_bulls(snapshot, now.date()), items=rows,
                counts=dict(Counter(r["status"] for r in rows)))

LABELS = dict(candidate="追加候補", expired="期限切れ・終了", review="要確認", duplicate="既存項目と重複",
              excluded="今回の候補外", limited="本文・対象範囲が限定的", failed="取得失敗")


def write_report(data):
    rows = data["items"]
    before, added = data["baselineCandidates"], data["counts"].get("candidate", 0)
    limited = Counter(r["scope"] for r in rows if r["status"] == "limited")
    lines = ["# 石川ニュース　取りこぼしと重複の検証", "", f"判定日時　{data['checkedAt']}（日本時間）",
             "", f"前回の候補{before}件に{added}件を追加すると、試験上の候補は計{before + added}件です。",
             f"前回の集計日時　{data['baseline']}。既存候補の最新状況は今回の調査対象外です。",
             "", "前回の保留分と未調査分が対象です。日付・会場を確認した候補も未公開です。",
             f"確認範囲が限られた内訳は、添付PDF未確認が{limited['section']}件、学校の公開RSSのみが{limited['rss']}件、"
             f"個別の本文を特定できなかったものが{limited['page']}件です。"]
    if any("公式画像で確認" in r["reason"] for r in rows):
        lines.append("石川会館の受付再開日は[市の告知画像](https://www.city.uruma.lg.jp/images/3798/isikawa_riyousaikai.jpg)を目視で照合しました。")
    lines += ["", "| 判定 | 前回保留 | 前回未調査 |", "|---|---:|---:|"]
    for status, label in LABELS.items():
        counts = Counter(r["previous"] for r in rows if r["status"] == status)
        lines.append(f"| {label} | {counts['review']} | {counts['skipped']} |")
    lines += ["", "## 闘牛の再判定", "", f"保存済みデータの更新日時　{data['snapshot']}",
              "闘牛の再照合は別集計です。追加候補数には含めていません。",
              "以前のグループ情報を使わず、石川での開催場所・大会名・開催日がすべて一致した場合だけ統合しました。",
              "最新の変更・中止の有無は確定していません。"]
    dates = {row["eventStartsAt"] for row in data["bulls"] if row["status"] == "collected"}
    if {"2027-01-02", "2027-01-03"} <= dates:
        lines.append("新春の2大会は[別媒体の案内](https://locally.matcha-jp.com/jp/22858)でも日付と大会名を照合しました。")
    for row in sorted(data["bulls"], key=lambda x: x["eventStartsAt"] or "9999"):
        if row["status"] in ("collected", "rejected", "review"):
            lines += ["", f"- [{row['title']}](<{row['url']}>)　{row['reason']}"]
            if row["relatedUrls"]:
                lines.append(f"  - 同じ大会の記事をほかに{len(row['relatedUrls'])}件統合")
    for title, key in [("保留分の見直し", "review"), ("未調査分からの確認対象", "skipped")]:
        lines += ["", "## " + title, ""]
        for row in rows:
            if row["previous"] != key or (key == "skipped" and row["status"] not in ("candidate", "review", "failed")):
                continue
            name = re.sub(r"([\[\]<>\\])", r"\\\1", row["title"])
            lines.append(f"- **{LABELS[row['status']]}**　[{name}](<{row['url']}>)")
            lines.append("  - " + row["reason"])
    lines += ["", "## AIの利用を検討する場面", "",
              "石川が開催地か、配布場所・問い合わせ先かを区別しにくい記事や、複数の行事を含む表が優先です。",
              "画像の読み取り結果は原典との照合に使い、日付が矛盾する告知や利用制限の解除を推定で確定しません。",
              "今回の試験プログラムは外部AIサービスを呼び出していません。"]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("facts", type=Path)
    parser.add_argument("--hall-check", type=Path, help="石川会館の告知画像を目視確認した記録")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    repo = Path(__file__).resolve().parents[1]
    if out.exists() or out.is_relative_to(repo):
        parser.error("リポジトリ外の未使用フォルダーを指定してください")
    source = json.loads(args.baseline.read_text(encoding="utf8"))
    facts = json.loads(args.facts.read_text(encoding="utf8"))
    hall = json.loads(args.hall_check.read_text(encoding="utf8")) if args.hall_check else None
    snapshot = json.loads(subprocess.check_output(["git", "show", "origin/main:news/candidates.json"], cwd=repo))
    result = evaluate(source, facts, snapshot, datetime.now(JST), hall)
    out.mkdir(parents=True)
    (out / "report.md").write_text(write_report(result), encoding="utf8")
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print(result["counts"])


if __name__ == "__main__":
    main()
