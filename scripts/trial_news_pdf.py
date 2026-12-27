"""石川ニュース用の添付PDF調査。原文は保存せず、該当ページを目視確認用に記録する。"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import time
from urllib.request import Request
from urllib.parse import urlsplit

import pypdfium2 as pdfium

from trial_news_pdf_links import ROOT, attachment, same_site, w, JST, facts

LIMIT = 22 * 1024 * 1024
PLACE = re.compile(facts.PLACE.pattern + r"|石川館|石川分館|石川少年自然の家|石川岳|石川歴史民俗資料館|伊波こども園|石川自治会|石川支所|石川保健相談センター")
SIGNALS = re.compile(r"開催|先着|募集|申込|参加費|展示|休館|おはなし会|運休|通行止|受付終了|中止|延期|開演|休止|利用制限")
DAY = re.compile(r"(?:(?:令和\d{1,2}|20\d\d)年|(?<![\d年]))(?:1[012]|0?[1-9])月(?:3[01]|[12]\d|0?[1-9])日")
LIMIT_PAGES = 80
SCHOOL = re.compile(r"(宮森小学校|城前小学校|伊波小学校|石川中学校|伊波中学校)")
ERRORS = w.ERRORS + (pdfium.PdfiumError, RuntimeError)


def school_rows(raw):
    """説明会の個別行のみ。改行をまたぐ推測や、別の学校の時間の流用を避ける。"""
    if "入学説明会" not in re.sub(r"\s+", "", raw):
        return []
    result = []
    for line in raw.splitlines():
        line = w.t.clean(line)
        schools = SCHOOL.findall(line)
        if len(schools) != 1:
            continue
        fields = line.split(schools[0], 1)[1]
        dates = DAY.findall(fields)
        if not dates or not dates[0].startswith("令和"):
            continue
        try:
            start = w.day(dates[0])
            times = re.findall(r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)", fields)
            row = dict(school=schools[0], start=str(start))
            if len(dates) == 1 and len(times) == 2 and "校内体育館" in fields:
                weekday = re.search(r"\(([月火水木金土日])\)", fields)
                if not weekday or weekday[1] != "月火水木金土日"[start.weekday()]:
                    continue
                row.update(reception=times[0], time=times[1], venue="校内体育館")
            elif len(dates) == 2 and "オンデマンド" in fields and not times and re.search(r"日\s*[~〜]\s*\d+月", fields):
                end = w.day(f"{start.year}年{dates[1]}")
                if end < start:
                    continue
                row.update(end=str(end), venue="オンデマンド")
            else:
                continue
        except ValueError:
            continue
        result.append(row)
    return result


def download(reader, url):
    if not attachment(url):
        raise ValueError("許可対象外")
    host = urlsplit(url).netloc
    time.sleep(max(0, reader.last.get(host, 0) + 1.2 - time.monotonic()))
    reader.last[host] = time.monotonic()
    req = Request(url, headers={"User-Agent": "IshikawaMapNewsTrial/1.0 (+https://github.com/mokumao/ishikawa-map)"})
    with reader.opener.open(req, timeout=25) as response:
        if int(response.headers.get("Content-Length", 0)) > LIMIT:
            raise ValueError("サイズ超過")
        raw = response.read(LIMIT+1)
    if len(raw) > LIMIT or not raw.startswith(b"%PDF-"):
        raise ValueError("サイズ超過またはPDFではない応答")
    return raw


def inspect_text(raw, number):
    compact = re.sub(r"\s+", "", w.t.clean(raw))
    places = sorted(set(PLACE.findall(compact)))
    page = dict(page=number, local=places, length=len(compact))
    if len(re.findall(r"[ぁ-んァ-ン一-龥]", compact)) < 15:
        page["needsImage"] = True
    if places:
        page["signals"] = sorted(set(SIGNALS.findall(compact)))
        page["pageDates"] = list(dict.fromkeys(DAY.findall(w.t.clean(raw))))[:20]
        school = school_rows(raw)
        if school:
            page["schoolRows"] = school
    return page


def inspect_pdf(raw):
    pages = []
    with pdfium.PdfDocument(raw) as doc:
        total = len(doc)
        if not total:
            raise ValueError("ページがありません")
        for i in range(min(total, LIMIT_PAGES)):
            page = doc[i]
            try:
                textpage = page.get_textpage()
                try:
                    pages.append(inspect_text(textpage.get_text_bounded(), i+1))
                finally:
                    textpage.close()
            finally:
                page.close()
    return dict(pageCount=total, pages=pages, truncated=total > len(pages))


def collect(items, selection, read=download):
    documents = {}
    for item in items:
        for link in item.get("pdfs", []):
            url = link["url"]
            if url in selection and attachment(url) and same_site(item["url"], url):
                entry = documents.setdefault(url, dict(url=url, sources=[]))
                if item["id"] not in entry["sources"]:
                    entry["sources"].append(item["id"])
    if set(documents) != set(selection):
        raise ValueError("調査対象に原典で確認できないリンクがあります")
    reader, blocked = w.Reader(), set()
    for url in selection:
        entry = documents.pop(url, None)
        if entry is None:
            continue
        host = urlsplit(url).netloc
        try:
            if host in blocked:
                raise ValueError("配信側の制限のため中断")
            raw = read(reader, url)
            entry.update(inspect_pdf(raw))
            entry["size"] = len(raw)
        except ERRORS as exc:
            if getattr(exc, "code", None) in (403, 429):
                blocked.add(host)
            entry["error"] = str(exc)
        entry["checkedAt"] = datetime.now(JST).isoformat(timespec="seconds")
        yield entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("selection", type=Path, help="原典から抽出したPDF URLのJSON配列")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.resolve().is_relative_to(ROOT) or args.out.exists():
        parser.error("出力にはリポジトリ外の新しいファイルを指定してください")
    items = json.loads(args.index.read_text("utf8"))
    selection = json.loads(args.selection.read_text("utf8"))
    with args.out.open("x", encoding="utf8") as out:
        for i, entry in enumerate(collect(items, selection), 1):
            print(json.dumps(entry, ensure_ascii=False), file=out, flush=True)
            print(i, entry.get("error") or entry["pageCount"], flush=True)


if __name__ == "__main__":
    main()
