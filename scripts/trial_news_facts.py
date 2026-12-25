"""前回の保留・未調査ページを再読し、本文を保存せず判定根拠だけを記録する。"""
import argparse
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import json
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request

from lxml import etree
import trial_news_twenty as w
from trial_ishikawa_news import JST, clean, text, page, select, same_site, URLS

PLACE = re.compile(r"石川(?:多目的(?:広場|ドーム)|地区公民館|地区|地域|庁舎|公園|体育館|会館|図書館|歴史民俗資料館|野球場|運動場|運動広場|ドーム|漁港|市民の森|中学校|高校|青少年の家|IC|インターチェンジ|東恩納|嘉手苅|伊波|曙|赤崎|白浜|山城|楚南|東山|石崎|旭|交差点)|うるま市石川(?!県|さん)|伊波(?:小学校|中学校|公民館)|宮森小学校|城前小学校|ビオスの丘")
ACTION = re.compile("中止|延期|見送り|事故|休館|休止|危険|利用禁止|制限|通行止|台風|閉店|災害|警報|受付終了|募集終了|満席|終了しました|終了いたしました|当面の間|再開|開花終了")
DATE = re.compile(r"(?<!\d)(?:(?:20\d\d|令和\d{1,2})(?:年|[./-])\s*)?\d{1,2}(?:月|/)\d{1,2}(?:日|\b)(?:\([月火水木金土日](?:曜日)?\))?")
EXTRA_PATHS = {
    27: r"/wp/ma_news/\d+/", 30: r"/user\.php\?CMD=\d+",
    32: r"/event/[a-zA-Z0-9_-]+",
}
REGIONS = {
    27: "//article|//*[@id='main']|//*[contains(@class,'entry-content')]",
    30: "//*[@id='main' or @id='content' or @id='contents']|//article",
    49: "//*[contains(@class,'note-common-styles__textnote-body')]|//article",
    32: "//main|//body"
}


def fetch(reader, url, number):
    base = URLS[number-1] if number <= 10 else w.SOURCES[number][1]
    if not same_site(base, url):
        raise ValueError("出典のホスト不一致")
    if number not in EXTRA_PATHS:
        return reader(url)
    if not re.fullmatch(EXTRA_PATHS[number], url.removeprefix("https://" + urlsplit(base).netloc)):
        raise ValueError("未対応の詳細ページ")
    req = Request(url, headers={"User-Agent": "IshikawaMapNewsTrial/1.0 (+https://github.com/mokumao/ishikawa-map)"})
    with reader.opener.open(req, timeout=14) as response:
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError("サイズ超過")
        return raw


def extract(doc, row):
    number = int(row["sourceId"][3:])
    title = row["title"]
    path = REGIONS.get(number, w.t.BODIES[number-1] if number <= 8 else "//*[@id='tmp_contents']")
    matches = doc.xpath(path)
    fallback = not matches
    if fallback:
        matches = doc.xpath("//body")
    if not matches:
        raise ValueError("本文の取得不可")
    body = text(matches[0])
    if not body or "Just a moment..." in body or "Access Denied" in body:
        raise ValueError("本文の取得不可")
    if number == 20:
        entries = [detail for name, detail in w.library_rows(doc) if name == title]
        if len(entries) != 1:
            raise ValueError("石川図書館の個別行事を照合できず")
        body = entries[0]
    elif number in (22, 62):
        headings = [h for h in doc.xpath("//*[@id='tmp_contents']//h3") if text(h) == title]
        if len(headings) != 1:
            raise ValueError("見出しを一意に特定できず")
        scope = [title]
        for n in headings[0].itersiblings():
            if n.tag in ("h2", "h3"):
                break
            scope.append(text(n))
        body = " ".join(scope)
    if number in (1, 2, 11, 12, 13, 22, 62):
        body = re.split("このページに関するお問い合わせ|お問い合わせ先|より良いウェブサイト", body)[0]
    venues = []
    for part in re.findall(r"(?:会場|開催場所|場所|開催地|ところ)\s*[:】]?\s*(.{1,42})", body):
        venue = PLACE.search(part)
        if venue:
            venues.append(venue[0])
    found = dict(scope="page" if fallback else "section", local=sorted(set(PLACE.findall(body))),
                 venues=sorted(set(venues)), flags=sorted(set(ACTION.findall(body))),
                 dates=DATE.findall(body)[:20], images=len(matches[0].xpath(".//img")),
                 updatedAt=w.t.stamp(select(doc, "//*[@id='tmp_update']")),
                 links=len(matches[0].xpath(".//a[contains(@href,'.pdf')]")),
                 terms=sorted(set(re.findall("毎月|開催日時|開催期間|開催日|当日受付|要予約|販売期間|利用期間|有効期限|申込期間|一般公開|一般参加|無料開放|整理券配布場所|予約不要|定員|見学|臨時|路線|石川線|運休|迂回|事前予約|申込受付|毎週|年度|当面|学校行事", body))))
    if number == 20:
        found["yearMonths"] = re.findall(r"(?:令和\d+年|20\d\d年)?\d+月", body)
    if "ごみ収集" in title:
        for key, label in [("household", "家庭ごみの収集"), ("ishikawa", "石川地域")]:
            if label in body:
                found[key] = DATE.findall(body.split(label, 1)[1])[:2]
    if number == 6:
        found["ranges"] = re.findall(r"(?:20\d\d年)?\d+月\d+日(?:\(.{1,3}\))?\s*[~〜から]+\s*(?:20\d\d年)?\d+月\d+日", body)
        sale = re.search(r"販売開始\s*(" + w.DATE + r")\s*(\d\d?:\d\d)", body)
        usage = w.period_in(body, "ご利用期間")
        if sale and usage and "前日の23:59" in body:
            found.update(sale=str(w.day(sale[1])) + " " + sale[2], usage=list(map(str, usage)))
    if number == 1 and "血圧測定キャンペーン" in title:
        dates = w.period_in(body, "キャンペーン期間")
        if dates and "測定場所" in body and "住所:うるま市石川" in body:
            found["campaign"] = list(map(str, dates))
    if number == 13 and "学童クラブ" in title and "石川地区" in body:
        second = re.search(r"2次募集:\s*(" + w.DATE + ")", body)
        if second:
            found["secondRound"] = str(w.day(second[1]))
    return found


def school_feed(data, rows):
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    summaries = {n.findtext("link"): n.findtext("description") for n in root.xpath("//item")}
    facts = {}
    for r in rows:
        body = summaries.get(r["url"])
        if not body:
            facts[r["id"]] = {"error": "学校の公開RSSの範囲外"}
            continue
        info = extract(page(("<article>" + body + "</article>").encode()), r)
        info.update(scope="rss", checkedAt=datetime.now(JST).isoformat(timespec="seconds"))
        facts[r["id"]] = info
    return facts


def collect(rows, read=fetch):
    hosts = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if row["status"] in ("skipped", "review"):
            hosts[urlsplit(row["url"]).netloc][row["url"]].append(row)

    def worker(pair):
        host, tasks = pair
        facts = {}
        reader = w.Reader()
        if host == urlsplit(w.SOURCES[49][1]).netloc:
            school = [row for group in tasks.values() for row in group]
            try:
                return school_feed(reader(w.SOURCES[49][1]), school)
            except w.ERRORS as exc:
                return {r["id"]: {"error": str(exc)} for r in school}
        last = 0
        blocked = False
        for url, group in tasks.items():
            try:
                if blocked:
                    raise ValueError("配信元の制限で中断")
                time.sleep(max(0, last + 1.15 - time.monotonic()))
                last = time.monotonic()
                doc = page(read(reader, url, int(group[0]["sourceId"][3:])))
            except w.ERRORS as exc:
                if getattr(exc, "code", 0) in (403, 429):
                    blocked = True
                for row in group:
                    facts[row["id"]] = {"error": str(exc)}
                continue
            for row in group:
                try:
                    facts[row["id"]] = extract(doc, row)
                except w.ERRORS as exc:
                    facts[row["id"]] = {"error": str(exc)}
                facts[row["id"]]["checkedAt"] = datetime.now(JST).isoformat(timespec="seconds")
        print(host, len(tasks), "URL", len(facts), "件", sum("error" in f for f in facts.values()), "エラー", flush=True)
        return facts

    with ThreadPoolExecutor(max_workers=4) as pool:
        return {k: v for group in pool.map(worker, hosts.items()) for k, v in group.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if out.is_relative_to(Path(__file__).resolve().parents[1]) or out.exists():
        parser.error("リポジトリ外の新規フォルダーを指定してください")
    rows = json.loads(args.baseline.read_text(encoding="utf8"))["items"]
    facts = collect(rows)
    out.mkdir(parents=True)
    (out / "facts.json").write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf8")
    print("対象件数", len(facts), Counter(f["error"] for f in facts.values() if "error" in f))


if __name__ == "__main__":
    main()
