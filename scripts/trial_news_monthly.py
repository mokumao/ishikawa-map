"""広報うるま・としょかんだよりの最新号を確認する非公開試験。"""
import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urldefrag, urljoin

import trial_news_pdf as pdf
import trial_news_pdf_links as links
from trial_ishikawa_news import JST, page, same_site, select, stamp, text

CITY = links.CITY
BULLETIN = CITY + "shiseijouhou/kouhou/kouhouuruma/index.html"
LIBRARY = CITY + "3001006000/contents/3282.html"
YEAR = re.compile(r"^(20\d{2})年(?:\(令和(\d+|元)年\))?")
ISSUE = re.compile(r"広報うるま(?:令和(\d+|元)|(20\d\d))年(\d{1,2})月(?:\d{1,2}日)?号")
BODY = "//*[@id='tmp_contents']"


def compact(node):
    return re.sub(r"\s+", "", text(node))


def era(value):
    return 2018 + (1 if value == "元" else int(value))


def year_label(label):
    m = YEAR.match(label)
    if not m:
        return None
    if m[2] and era(m[2]) != int(m[1]):
        raise ValueError("西暦と和暦が不一致")
    return int(m[1])


def month_key(year, month):
    if not 1 <= int(month) <= 12:
        raise ValueError("号の月を判別できません")
    return f"{year:04d}-{int(month):02d}"


def issue_label(label):
    m = ISSUE.search(label)
    if m:
        return month_key(era(m[1]) if m[1] else int(m[2]), m[3])


def url_of(base, anchor):
    url = urldefrag(urljoin(base, anchor.get("href"))).url
    if same_site(CITY, url):
        return url


def latest(entries):
    if not entries:
        raise ValueError("対象の号が見つかりません")
    key = max(entries)
    if len(entries[key]) != 1:
        raise ValueError("同じ年月のリンクが複数あり要確認")
    return key, next(iter(entries[key]))


def bulletin(read):
    root = page(read(BULLETIN))
    years = {}
    for node in root.xpath(BODY + "//a[@href]"):
        label = compact(node)
        if "広報うるまPDF版" not in label:
            continue
        year = year_label(label)
        url = url_of(BULLETIN, node)
        if year and url and url.startswith(CITY + "shiseijouhou/kouhou/"):
            years.setdefault(year, set()).add(url)
    issues = {}
    archives = []
    # 年明け号が前年の一覧に掲載され、新年の一覧が空のことがある。
    for year in sorted(years, reverse=True)[:2]:
        if len(years[year]) != 1:
            raise ValueError("年別一覧のリンクが複数あり要確認")
        archive = next(iter(years[year]))
        doc = page(read(archive))
        if not doc.xpath(BODY) or year_label(re.sub(r"\s+", "", select(doc, "//h1"))) != year:
            raise ValueError("広報の年別一覧を確認できません")
        archives.append(archive)
        for node in doc.xpath(BODY + "//a[@href]"):
            label = compact(node)
            issue = issue_label(label)
            url = url_of(archive, node)
            if issue and "PDF版" in label and url and url.startswith(CITY + "shiseijouhou/kouhou/"):
                issues.setdefault(issue, set()).add(url)
    issue, source = latest(issues)
    doc = page(read(source))
    if issue_label(re.sub(r"\s+", "", select(doc, "//h1"))) != issue:
        raise ValueError("広報一覧と個別ページの号が不一致")
    files = links.links(doc, {"sourceId": "IS-01", "url": source})
    full = {f["url"] for f in files if "一括" in f["label"]}
    if len(full) != 1:
        raise ValueError("一括版を一意に確認できません。分割版は要確認")
    return dict(issue=issue, url=full.pop(), source=source, archives=archives,
                updatedAt=stamp(select(doc, "//*[@id='tmp_update']")), linkCount=len(files))


def library(read):
    doc = page(read(LIBRARY))
    year, issues = None, {}
    for node in doc.xpath(BODY + "//*[self::h2 or self::a[@href]]"):
        if node.tag == "h2":
            year = year_label(compact(node))
            continue
        match = re.match(r"^(\d{1,2})月号", compact(node))
        url = url_of(LIBRARY, node)
        if year and match and url and links.attachment(url):
            issues.setdefault(month_key(year, match[1]), set()).add(url)
    issue, url = latest(issues)
    heading = re.search(r"としょかんだより(\d{1,2})月号", re.sub(r"\s+", "", select(doc, "//h1")))
    updated = stamp(select(doc, "//*[@id='tmp_update']"))
    if not heading or int(issue[-2:]) != int(heading[1]):
        raise ValueError("図書館だよりの見出しと最新号が不一致")
    return dict(issue=issue, url=url, source=LIBRARY, updatedAt=updated,
                linkCount=sum(len(values) for values in issues.values()))


def check(read, previous=None, download=pdf.download, inspect=pdf.inspect_pdf):
    results = {}
    blocked = False
    for name, choose in (("広報うるま", bulletin), ("としょかんだより", library)):
        old = (previous or {}).get(name, {})
        item = results[name] = {"status": "review", "autoPublish": False}
        try:
            if blocked:
                raise ValueError("取得制限のため停止")
            item.update(choose(read))
            if old.get("issue", "") > item["issue"]:
                raise ValueError("前回より古い号のため要確認")
            raw = download(read, item["url"])
            item["sha256"] = sha256(raw).hexdigest()
            # 同じURLでの訂正も検出する。前回失敗・途中終了時は再解析する。
            if (old.get("status") == "checked" and old.get("issue") == item["issue"]
                    and old.get("sha256") == item["sha256"] and old.get("pages")
                    and len(old["pages"]) == old.get("pageCount") and not old.get("truncated")):
                item.update(pages=old["pages"], pageCount=old["pageCount"], truncated=False, reused=True)
            else:
                item.update(inspect(raw), reused=False)
            if item["truncated"]:
                raise ValueError("解析上限を超えたページあり")
            item["status"] = "checked"
        except pdf.ERRORS as exc:
            blocked = getattr(exc, "code", None) in (403, 429) or blocked
            item["reason"] = str(exc)
        item["checkedAt"] = datetime.now(JST).isoformat(timespec="seconds")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(links.ROOT):
        parser.error("リポジトリ外の新しい出力ファイルを指定してください")
    previous = json.loads(args.previous.read_text("utf8")) if args.previous else None
    result = check(links.w.Reader(), previous)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    for name, item in result.items():
        print(name, item.get("issue"), item["status"], item.get("reason", item.get("pageCount")))
    if any(x["status"] != "checked" for x in result.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
