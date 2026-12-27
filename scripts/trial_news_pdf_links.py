"""前回の保留記事を対象に、本文内の添付PDFを調べる独立試験。"""
import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
import time
from urllib.parse import urljoin, urldefrag, urlsplit

import trial_news_facts as facts
import trial_news_twenty as w
from trial_ishikawa_news import JST, same_site, text, page

CITY = "https://www.city.uruma.lg.jp/"
HOSTS = {CITY, w.t.URLS[7], w.SOURCES[30][1]}
ROOT = Path(__file__).resolve().parents[1]


def allowed(url):
    return any(same_site(host, url) for host in HOSTS)


def attachment(url):
    parts = urlsplit(url)
    return (allowed(url) and not parts.query and not parts.fragment
            and parts.path.lower().endswith(".pdf")
            and not re.search(r"\\|\.\.|%2f|%5c|%2e", parts.path, re.I))


def links(doc, row):
    """同一ページに複数講座がある場合は、当該見出しの範囲だけを調べる。"""
    number = int(row["sourceId"][3:])
    path = {8: w.t.BODIES[7], 30: facts.REGIONS[30]}.get(number, "//*[@id='tmp_contents']")
    blocks = doc.xpath(path)
    if not blocks:
        raise ValueError("本文を特定できず")
    sections = blocks[:1]
    if number == 62:
        headings = [h for h in blocks[0].xpath(".//h3") if text(h) == row["title"]]
        if len(headings) != 1:
            raise ValueError("個別の講座が不明")
        sections = [headings[0]]
        for node in headings[0].itersiblings():
            if node.tag in ("h2", "h3"):
                break
            sections.append(node)
    pdfs = {}
    for block in sections:
        for a in block.xpath("descendant-or-self::a[@href]"):
            url = urldefrag(urljoin(row["url"], a.get("href"))).url
            if same_site(row["url"], url) and attachment(url):
                if not pdfs.get(url):
                    pdfs[url] = text(a)[:96]
    return [{"url": u, "label": label} for u, label in pdfs.items()]


def index(items):
    groups = defaultdict(list)
    for r in items:
        if r["status"] == "limited" and r["scope"] == "section":
            groups[r["url"]].append(r)
    reader, blocked, result = w.Reader(), set(), []
    last = 0
    for url, group in groups.items():
        host = urlsplit(url).netloc
        try:
            if host in blocked or not allowed(url):
                raise ValueError("対象外または取得停止")
            time.sleep(max(0, last + 1.1 - time.monotonic()))
            last = time.monotonic()
            doc = page(facts.fetch(reader, url, int(group[0]["sourceId"][3:])))
            error = None
        except w.ERRORS as exc:
            if getattr(exc, "code", None) in (403, 429):
                blocked.add(host)
            error = str(exc)
        for r in group:
            item = {k: r[k] for k in ("id", "url", "title", "sourceId")}
            item["checkedAt"] = datetime.now(JST).isoformat(timespec="seconds")
            if error:
                item["error"] = error
            else:
                try:
                    item["pdfs"] = links(doc, r)
                except ValueError as exc:
                    item["error"] = str(exc)
            result.append(item)
        if len(result) % 10 == 0:
            print(len(result), "件", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.resolve().is_relative_to(ROOT) or args.out.exists():
        parser.error("出力にはリポジトリ外の新しいファイルを指定してください")
    data = index(json.loads(args.review.read_text("utf8"))["items"])
    args.out.parent.mkdir(exist_ok=True, parents=True)
    with args.out.open("x", encoding="utf8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
    print(len(data), "件中、取得・解析失敗", sum("error" in r for r in data))


if __name__ == "__main__":
    main()
