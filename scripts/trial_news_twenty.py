"""20情報源の単発試験。従来の10件と同一時点で比較し、公開データには書き込まない。"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urljoin, urldefrag
from urllib.request import Request

from lxml import etree

import trial_ishikawa_news as t
import trial_news_policy as policy


# IS-01〜61 は初回の調査台帳に対応。市民講座は市教育新着のリンク先。
SOURCES = {
    11: ("市イベント一覧", "https://www.city.uruma.lg.jp/event/index.html"),
    12: ("市の観光・文化・スポーツ新着", "https://www.city.uruma.lg.jp/kankoubunka/shinchaku/index.html"),
    13: ("市の子育て・教育新着", "https://www.city.uruma.lg.jp/kosodatekyouiku/shinchaku/index.html"),
    20: ("市立図書館 行事案内", "https://www.city.uruma.lg.jp/3001006000/contents/3264.html"),
    22: ("うるま市 石川会館", "https://www.city.uruma.lg.jp/3001007000/shisetsu/p000123.html"),
    27: ("沖縄バス 路線バス", "https://okinawabus.com/rb/"),
    30: ("うるま市スポーツ協会", "https://uruma.spoyell.okinawa/"),
    32: ("ISHIKAWA BASE", "https://ishikawa-base.com/"),
    49: ("県立石川高等学校", "https://ishikawa-h-hs.note.jp/rss"),
    62: ("市民向け公民館講座（令和8年度）", "https://www.city.uruma.lg.jp/3001007000/contents/p000088.html"),
}
BASE = SOURCES[32][1]
ERRORS = (ValueError, OSError, etree.LxmlError, IndexError, OverflowError)
RISK = re.compile(r"中止|延期|休止|見送り|台風|開催未定|臨時休館|受付終了|災害|通行止|事故|警報|危険|開催変更")
CITY_PROBE = re.compile(r"石川|ISHIKAWA|伊波メンサー|講演会|コンサート|新春交歓会|スケートボード|職業体験|公演|農林水産まつり")
DATE = r"(?:20\d\d|令和\d+)年\d+月\d+日(?:\([月火水木金土日](?:曜日)?\))?"


class Reader(t.Reader):
    def __call__(self, url):
        # 通常の10情報源と市の公開ページは既存の取得条件に従う。
        if any(t.same_site(u, url) for u in t.URLS):
            return super().__call__(url)
        if not (url in {spec[1] for spec in SOURCES.values()} or
                (url.startswith(BASE + "event/") and t.same_site(BASE, url))):
            raise ValueError("取得対象外のURL")
        host = t.urlsplit(url).netloc
        time.sleep(max(0, self.last.get(host, 0) + 1.1 - time.monotonic()))
        self.last[host] = time.monotonic()
        req = Request(url, headers={"User-Agent": "IshikawaMapNewsTrial/1.0 (+https://github.com/mokumao/ishikawa-map)"})
        with self.opener.open(req, timeout=15) as response:
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("取得サイズ超過")
        return data


def day(raw):
    value, _, error = t.period("日時 " + raw, single=True)
    if error or not value:
        raise ValueError(error or "日付不明")
    return value


def period_in(text, label):
    match = re.search(label + rf"\s*:?\s*({DATE})(?:\s*\d+時\d*分?)?\s*(?:[~〜]|から)\s*({DATE})", text)
    if not match:
        return None
    start, end = map(day, match.groups())
    if start > end:
        raise ValueError("終了日が開始日より前")
    return start, end


def status(row, state, reason):
    row.update(status=state, reviewReasons=[reason] if reason else [], confidence=85 if state == "collected" else 50)
    if row["publishedAt"] is None:
        row["publicationNote"] = "初回公開日時不明"
        if state == "review":
            row["reviewReasons"].append(row["publicationNote"])


def event(row, start, end, venue, now, note, finish="23:59:59", hold=False):
    if end < start:
        raise ValueError("日付の逆転")
    expires = datetime.fromisoformat(f"{end}T{finish}+09:00")
    row.update(eventStartsAt=str(start), eventEndsAt=str(end), expiresAt=expires.isoformat(),
               localScore=75, localEvidence=[venue], venue=venue, category="event", note=note)
    if expires <= now:
        status(row, "expired", "開催期間終了")
    elif hold or RISK.search(row["title"]):
        status(row, "review", "受付・変更の有無を確認")
    else:
        status(row, "collected", "")


def classify_city(row, root, now):
    body = t.select(root, "//*[@id='tmp_contents']")
    if not body:
        raise ValueError("市の本文を取得できず")
    row.update(contentCheck="checked", updatedAt=t.stamp(t.select(root, "//*[@id='tmp_update']")))
    body = re.split(r"お問い合わせ先|問合せ先", body)[0]
    proof = t.evidence(0, body)
    row.update(localEvidence=proof, localScore=75 if proof else 0)
    if not proof:
        status(row, "rejected", "本文に石川地区の会場根拠なし")
        return
    if "新春交歓会" in row["title"] and "新春交歓会" in body:
        field = re.search(r"日時\s*:?\s*(" + DATE + r")\s*([01]?\d|2[0-3])時([0-5]\d)分"
                          r"\s*開催場所\s*:?\s*(?:うるま市)?(石川体育館|石川会館)(?=[\s(]|$)", body)
        if field and len(re.findall("開催場所", body)) == 1:
            d = day(field[1])
            note = f"{field[2]}時{field[3]}分開始"
            if "当日受付" in body:
                note += "、当日受付"
            fee = re.search(r"費用\s*:?\s*([\d,]+)円", body)
            if fee:
                note += f"、参加費{fee[1]}円"
            event(row, d, d, field[4], now, note, hold=bool(RISK.search(body)))
            return
    if "配布場所" in body and "石川地区公民館" in body:
        status(row, "review", "石川地区公民館は整理券の配布場所。開催会場とは区別")
        return
    if "企画展" in row["title"] and "伊波メンサー" in row["title"]:
        dates = period_in(body, "開催期間・開館時間")
        venue = "石川歴史民俗資料館"
        if (dates and re.search(r"会場\s*(?:うるま市立)?石川歴史民俗資料館", body)
                and "午後5時" in body and "休館日" in body):
            event(row, *dates, venue, now, "休館日あり。来館前に市の開館案内を確認",
                  finish="17:00:00", hold=bool(RISK.search(body)))
            return
    if "ISHIKAWA BASE" in row["title"]:
        dates = period_in(body, "日時")
        if dates and "石川多目的広場" in body and any(
                t.same_site(BASE, href) for href in root.xpath("//*[@id='tmp_contents']//a/@href")):
            row["period"] = list(map(str, dates))
            row["relatedUrls"].append(BASE)
            row["hasChange"] = bool(RISK.search(body))
            status(row, "index", "総合案内は個別企画の照合に使用")
            return
    if "体験講座" in row["title"] and "伊波メンサー" in row["title"]:
        match = re.search(r"開催日時\s*(" + DATE + ")", body)
        if match and "石川歴史民俗資料館" in body:
            d = day(match[1])
            event(row, d, d, "石川歴史民俗資料館", now, "企画展とは別の体験講座", hold=True)
            return
    dates = period_in(body, "日時")
    if dates and dates[1] < now.date():
        status(row, "expired", "開催期間終了")
        row.update(eventStartsAt=str(dates[0]), eventEndsAt=str(dates[1]), expiresAt=f"{dates[1]}T23:59:59+09:00")
    else:
        status(row, "review", "石川地区での開催日・対象を確認")


def classify_base(row, site, detail, parent, now):
    row.update(contentCheck="checked")
    dates = period_in(site, "開催期間")
    venue = re.search(r"会場\s*(石川多目的広場周辺|石川体育館会議室|石川公園)", detail)
    if not venue:
        status(row, "review", "個別の会場を確認できず")
        return
    row.update(localScore=75, localEvidence=[venue[1]])
    specific = re.search(r"開催日\s*(\d+/\d+)\s*[~〜]\s*(\d+/\d+)", detail)
    if not specific:
        status(row, "review", "曜日限定などで個別の最終日を特定できず")
        return
    if (not dates or not parent or parent.get("period") != list(map(str, dates))
            or list(specific.groups()) != [f"{d.month}/{d.day}" for d in dates]
            or dates[1] - dates[0] > timedelta(days=365) or "主催 沖縄県うるま市" not in site):
        status(row, "review", "市・特設サイト・個別企画の日付の一致を確認できず")
        return
    row["relatedUrls"].append(parent["url"])
    event(row, *dates, venue[1], now, "要予約。空き状況は未確認" if "要予約" in detail else "予約条件は主催者に確認",
          hold=bool(RISK.search(detail) or parent.get("hasChange")))


def library_rows(doc):
    for h in doc.xpath("//*[@id='tmp_contents']//h3"):
        if t.select(h, "preceding::h2[1]") != "石川図書館":
            continue
        following = h.xpath("following::*[self::table or self::h2 or self::h3][1]")
        if following and following[0].tag == "table":
            yield t.text(h), t.text(following[0])


def links(i, root):
    path = {11: t.LINKS[0], 12: "//*[@id='tmp_contents']//table//a", 13: "//*[@id='tmp_contents']//table//a",
            27: "//dd/a[contains(@href,'/ma_news/')]", 30: "//li/a[contains(@href,'CMD=1014')]"}[i]
    base = SOURCES[i][1]
    seen = set()
    for a in root.xpath(path):
        url = urldefrag(urljoin(base, a.get("href", ""))).url
        title = t.text(a)
        if not title or url in seen or not t.same_site(base, url) or url == base:
            continue
        seen.add(url)
        if i == 11:
            posted = t.select(a, "../../p[@class='news_item_date']")
        elif i in (12, 13):
            posted = t.select(a, "ancestor::tr[1]")
        elif i == 27:
            posted = "20" + t.select(a, "preceding::dt[1]").replace("/", "-")
        else:
            posted, title = title[:10], re.sub(r"^\d{4}\.\d\d\.\d\d\s*", "", title)
        yield title, url, t.stamp(posted)


def extra(i, read, now, rows, seen, errors):
    name, base = SOURCES[i]
    checked = now.isoformat(timespec="seconds")
    occurrences = Counter()

    def add(title, url=base, key="", published=None):
        identity = url + "|" + key if key else url
        occurrences[identity] += 1
        row = dict(id=t.digest(f"{i}|{identity}|{occurrences[identity]}"), fingerprint=t.digest(identity), title=title, url=url,
                   sourceId=f"IS-{i:02}", sourceName=name, sourceType="official" if i != 30 else "organization",
                   discoveredAt=checked, checkedAt=checked, publishedAt=published, category="news", localScore=0,
                   localEvidence=[], confidence=0, status="skipped", contentCheck="skipped", reviewReasons=[],
                   relatedUrls=[], duplicateOf=None, eventStartsAt=None, eventEndsAt=None, expiresAt=None)
        rows.append(row)
        if identity in seen:
            row.update(status="duplicate", duplicateOf=seen[identity]["id"])
        else:
            seen[identity] = row
        return row

    def fail(row, exc):
        errors.append([name, row["url"], str(exc)])
        status(row, "unavailable", str(exc))
        row["contentCheck"] = "unavailable"

    data = read(base)
    if i == 49:
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
        for item in root.xpath("//item"):
            url, title = item.findtext("link"), item.findtext("title")
            if not title or not url or not t.same_site(base, url):
                continue
            published = item.findtext("pubDate")
            row = add(t.clean(title), url, published=parsedate_to_datetime(published).astimezone(t.JST).isoformat()
                      if published else None)
            if row["duplicateOf"]:
                continue
            if published and date.fromisoformat(row["publishedAt"][:10]) < now.date() - timedelta(days=60):
                status(row, "skipped", "学校のお知らせは直近60日だけを確認対象とする")
            elif re.search("一般公開|地域交流|石高祭|一般参加|地域の皆|公開講座", title):
                row.update(localEvidence=["県立石川高等学校"], localScore=60)
                status(row, "review", "要確認。一般参加の条件と開催場所")
            else:
                status(row, "skipped", "学校の月間予定・校内連絡を一般向け行事として扱わない")
        return

    root = t.page(data)
    if i in (11, 12, 13, 27, 30):
        for title, url, posted in links(i, root):
            row = add(title, url, published=posted if i in (27, 30) else None)
            row["listedAt"] = posted
            if row["duplicateOf"]:
                continue
            if url in (SOURCES[20][1], SOURCES[62][1]):
                status(row, "index", "企画ごとに別途照合")
            elif i in (27, 30):
                if t.LOCAL.search(title) or re.search("石川|伊波|東恩納|名護東線|77番|沖縄自動車道", title):
                    row.update(localEvidence=t.evidence(i, title), localScore=35, category="traffic" if i == 27 else "event")
                    status(row, "review", "対象区間・会場・実施日を確認")
                else:
                    status(row, "skipped", "見出しに対象路線・地区の記載なし")
            elif CITY_PROBE.search(title) and (not posted or (now.date()-date.fromisoformat(posted)).days <= 120):
                try:
                    classify_city(row, t.page(read(url)), now)
                except ERRORS as exc:
                    fail(row, exc)
        return

    if i == 32:
        site = t.select(root, "//body")
        parent = next((r for r in rows if r["sourceId"] == "IS-11" and BASE in r["relatedUrls"]), None)
        for a in root.xpath("//li[contains(concat(' ', normalize-space(@class), ' '),' card ')]/a[@href]"):
            url = urljoin(base, a.get("href"))
            if not t.same_site(base, url):
                continue
            title = re.split(r" (?:\d{1,2}[/月]|@|詳細を見る)", t.text(a))[0]
            row = add(title, url)
            if row["duplicateOf"]:
                continue
            if "is-end" in a.getparent().get("class").split():
                status(row, "expired", "主催者の一覧に終了表示")
            else:
                try:
                    body = t.select(t.page(read(url)), "//body")
                    if not body:
                        raise ValueError("企画詳細の構造を確認")
                    classify_base(row, site, body, parent, now)
                except ERRORS as exc:
                    fail(row, exc)
        return

    if i == 20:
        for title, detail in library_rows(root):
            dates = re.findall(DATE, detail)
            row = add(title, key=title + "|" + "|".join(dates))
            if row["duplicateOf"]:
                continue
            row.update(contentCheck="checked", localEvidence=["石川図書館"], localScore=75)
            if len(dates) != 1 or "石川図書館" not in detail:
                status(row, "review", "定例行事・複数日程の実施日を確認")
                continue
            try:
                d = day(dates[0])
            except ValueError as exc:
                status(row, "review", str(exc))
                continue
            other = next((r for r in rows if r is not row and r["status"] in ("collected", "review")
                          and "石川図書館" in r["localEvidence"] and r["eventStartsAt"] == str(d)
                          and len(title) >= 6 and title in r["title"]), None)
            if other:
                row.update(status="duplicate", duplicateOf=other["id"])
                if base not in other["relatedUrls"]:
                    other["relatedUrls"].append(base)
                if RISK.search(title + " " + detail):
                    status(other, "review", "市立図書館の一覧に変更・受付終了の記載")
            else:
                event(row, d, d, "石川図書館", now, "石川館の行事表で確認", hold=True)
        return

    headings = root.xpath("//*[@id='tmp_contents']//h3")
    if not headings:
        raise ValueError("施設・講座の見出しを取得できず")
    for heading in headings:
        title = t.text(heading)
        if not title or (i == 62 and "講座の様子" in title):
            continue
        row = add(title, key=title)
        if row["duplicateOf"]:
            continue
        if i == 22 and re.search(r"再開|中止|臨時|休館|変更|重要", title):
            row.update(localEvidence=["石川会館"], localScore=75)
            status(row, "review", "告知画像の適用日を確認。施設予約表は催事として扱わない")
        elif i == 62 and "石川" in title:
            row.update(localEvidence=["石川地区の講座名"], localScore=60)
            status(row, "expired" if "講座終了" in title else "review",
                   "終了表示あり" if "講座終了" in title else "会場・申込条件を確認")
        else:
            status(row, "skipped", "対象の告知見出しなし")


def compare(read, now):
    now = now.astimezone(t.JST)
    cached = lru_cache(maxsize=None)(read)
    result = policy.compare(cached, now)
    rows, errors = result["items"], result["errors"]
    seen = {r["url"]: r for r in rows if not r["duplicateOf"] and r["status"] in ("collected", "review", "expired")}
    result["firstTen"] = result.pop("after")
    result.pop("before")
    result["additionalSources"] = []
    for i, (name, base) in SOURCES.items():
        start, error_count = len(rows), len(errors)
        try:
            extra(i, cached, now, rows, seen, errors)
            if len(rows) == start:
                raise ValueError("未抽出。ページ構造の変更を確認")
        except ERRORS as exc:
            errors.append([name, base, str(exc)])
        result["additionalSources"].append(dict(id=f"IS-{i:02}", name=name, url=base, count=len(rows)-start,
            errors=len(errors)-error_count, checkedAt=result["checkedAt"], autoPublishEligible=False))
    cached.cache_clear()
    result["totals"] = dict(Counter(r["status"] for r in rows))
    return result


def audit_bulls(snapshot, today):
    """既に保存された原典確認済みの記事のみを照合。外部サイトは巡回しない。"""
    groups = {}
    excluded = []
    for row in sorted(snapshot["candidates"], key=lambda r: r.get("publishedAt") or "", reverse=True):
        if row.get("sourceId") != "togyu-okinawa-blog":
            continue
        title, body = t.clean(row["title"]), t.clean(row.get("summary") or "")
        if not re.fullmatch(r"https://togyu\.ti-da\.net/e\d+\.html", row["url"]):
            continue
        if "今帰仁闘牛場" in body:
            excluded.append(dict(title=title, url=row["url"], reason="今帰仁の大会。石川の日程と統合しない"))
            continue
        if (RISK.search(title + body) or (row.get("contentCheck") or {}).get("status") != "checked"
                or not re.search(r"場所\s*:?\s*(?:うるま市)?石川(?:多目的)?ドーム", body)):
            continue
        match = re.fullmatch(rf"({DATE})\s*(.+大会)", title)
        if not match:
            continue
        try:
            d = day(match[1])
        except ValueError:
            continue
        if d < today or f"{d.year}年{d.month}月{d.day}日" not in body:
            continue
        name = re.sub(r"\s+", "", match[2])
        if name not in re.sub(r"\s+", "", body):
            continue
        key = (str(d), name)
        if key in groups:
            groups[key]["relatedUrls"].append(row["url"])
        else:
            groups[key] = dict(day=str(d), title=name, url=row["url"], relatedUrls=[], checkedAt=row.get("checkedAt"))
    return dict(updated=snapshot["updated"], events=[groups[k] for k in sorted(groups)], excluded=excluded)


def report(result):
    items = result["items"]
    first, total = result["firstTen"], result["totals"]
    lines = ["# 石川ニュース　20か所の収集試験", "", f"確認日時　{result['checkedAt']}（日本時間）",
             "", "同じ実行内で先行10か所と追加10か所を比較しました。公開サイトへの反映はありません。",
             "情報源は一覧・配信ページ単位です。市の分野別ページを含みます。初回公開日時が不明でも、公式の開催日と会場で判断した試験候補があります。",
             "件数には一覧の見出しや行事表の各項目も含みます。本文未調査は地域外と確定していません。", "",
             "| 判定 | 先行10か所 | 全20か所 |", "|---|---:|---:|"]
    for key, label in t.LABELS.items():
        lines.append(f"| {label} | {first.get(key, 0)} | {total.get(key, 0)} |")
    lines += ["", "## 追加した情報源", "", "| 情報源 | 抽出 | 候補 | 保留 | 重複 | 取得エラー |", "|---|---:|---:|---:|---:|"]
    ids = set()
    for s in result["additionalSources"]:
        ids.add(s["id"])
        c = Counter(r["status"] for r in items if r["sourceId"] == s["id"])
        lines.append(f"| [{s['name']}](<{s['url']}>) | {s['count']} | {c['collected']} | {c['review']} | {c['duplicate']} | {s['errors']} |")
    for state, subtitle in (("collected", "試験上の掲載候補"), ("review", "追加情報源で保留したもの")):
        lines += ["", "## " + subtitle, ""]
        for row in sorted(items, key=lambda r: r["eventStartsAt"] or "9999"):
            new = row["sourceId"] in ids
            if state != row["status"] or (state == "review" and not new):
                continue
            title = re.sub(r"([\[\]<>\\])", r"\\\1", row["title"])
            lines.append(f"- {'**追加**　' if new else ''}[{title}](<{row['url']}>)　{row['sourceName']}")
            if state == "review":
                lines.append("  - " + " ／ ".join(row["reviewReasons"]))
                continue
            start, end = row["eventStartsAt"], row["eventEndsAt"]
            dates = "、".join(row.get("remainingDates") or []) or (start if start == end else f"{start} 〜 {end}")
            lines.append(f"  - {dates}　{row.get('venue') or '、'.join(row['localEvidence'])}")
            if row.get("note"):
                lines.append("  - " + row["note"])
            if new and row.get("relatedUrls"):
                lines.append(f"  - [照合した総合案内](<{row['relatedUrls'][0]}>)")
    lines += ["", "## 別枠の確認　闘牛大会", "",
              "保存済みの記事を大会名・開催日・場所で再照合しました。今回の20か所と候補数には含めていません。"
              f"現在の開催状況は未確認です。保存データの更新日時　{result['bullAudit']['updated']}"]
    for event in result["bullAudit"]["events"]:
        lines.append(f"- {event['day']}　[{event['title']}](<{event['url']}>)　石川多目的ドーム（同一大会の記録{1+len(event['relatedUrls'])}件）")
    for event in result["bullAudit"]["excluded"]:
        lines.append(f"- [{event['title']}](<{event['url']}>)　{event['reason']}")
    if result["errors"]:
        lines += ["", "## 取得エラー", ""] + [f"- {name}　{msg}" for name, _, msg in result["errors"]]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="リポジトリ外の新規出力先")
    parser.add_argument("--snapshot", type=Path, help="保存済みのnews/candidates.json。省略時は取得済みのorigin/main")
    args = parser.parse_args()
    out = args.out.resolve()
    repo = Path(__file__).resolve().parents[1]
    if out.exists() or out.is_relative_to(repo):
        parser.error("リポジトリ外の新しい出力先を指定してください")
    data = args.snapshot.read_bytes() if args.snapshot else subprocess.check_output(
        ["git", "show", "origin/main:news/candidates.json"], cwd=repo)
    now = datetime.now(t.JST)
    result = compare(Reader(), now)
    result["bullAudit"] = audit_bulls(json.loads(data), now.date())
    out.mkdir(parents=True)
    (out / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "report.md").write_text(report(result), encoding="utf-8")
    print(result["firstTen"], result["totals"], "エラー", len(result["errors"]))
    return int(bool(result["errors"] or any(r.get("group") == "failed" for r in result["items"])))


if __name__ == "__main__":
    raise SystemExit(main())
