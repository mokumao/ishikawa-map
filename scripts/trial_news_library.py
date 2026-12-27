"""石川図書館の定例行事を月刊資料の表と画像から照合する非公開試験。"""
import argparse
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re

from PIL import ImageOps

from trial_ishikawa_news import JST
import trial_news_ocr as ocr
import trial_news_pdf as pdf
from trial_news_pdf_links import ROOT, CITY

TITLE = "Let's go としょかん"
VENUE = "石川図書館"
STAMP = re.compile(r"(\d{1,2})/(\d{1,2})\(([月火水木金土日])\)(\d{1,2}):(\d\d)(?:[~〜]|$)")


def schedule_day(stamp, issue):
    """この定例表は発行月中旬〜翌月初旬。月・曜日が合わない値は採用しない。"""
    match = STAMP.fullmatch(ocr.normalized(stamp))
    if not match:
        raise ValueError("曜日を含む開催日時を確認できません")
    month, day, weekday, hour, minute = match.groups()
    year, issued_month = map(int, issue.split("-"))
    date(year, issued_month, 1)
    month = int(month)
    if month not in (issued_month, issued_month % 12 + 1):
        raise ValueError("予定表の対象月と不一致")
    actual = datetime(year + int(month < issued_month), month, int(day), int(hour), int(minute), tzinfo=JST)
    if "月火水木金土日"[actual.weekday()] != weekday:
        raise ValueError("曜日が不一致")
    return actual


def glyphs(page):
    """各文字の中心をページ幅・高さに対する割合で取得する。"""
    width, height = page.get_size()
    tp = page.get_textpage()
    try:
        result = []
        for i in range(tp.count_chars()):
            char = ocr.normalized(tp.get_text_range(i, 1))
            if char:
                left, bottom, right, top = tp.get_charbox(i)
                result.append(((left + right) / (2 * width), 1 - (bottom + top) / (2 * height), char))
        return result
    finally:
        tp.close()


def cell(chars, left, right, y, dy=.005):
    return "".join(c for x0, y0, c in sorted(chars) if left <= x0 < right and abs(y0-y) < dy)


def branch_column(chars):
    """中央・石川・勝連の縦並びが明確なときに限って、石川の位置を決める。"""
    matches = []
    for x, y, c in chars:
        if c != "石":
            continue
        column = sorted((yy, cc) for xx, yy, cc in chars if abs(xx-x) < .003 and abs(yy-y) < .08)
        labels = "".join(c for _, c in column)
        if labels.count("中央石川勝連") != 1:
            continue
        start = labels.index("中央石川勝連")
        rows = [yy for yy, _ in column[start:start+6]]
        if abs(rows[2] - y) > .001 or not all(.001 < rows[j+1]-rows[j] < .015 for j in (0, 2, 4)):
            continue
        if not (rows[1] < rows[2] < rows[3] < rows[4]):
            continue
        matches.append((x, (rows[2]+rows[3])/2, (rows[1]+rows[2])/2, (rows[3]+rows[4])/2))
    if len(matches) != 1:
        raise ValueError("館名の縦列を識別できません")
    return matches[0]


def locate(chars, issue):
    x, middle, low, high = branch_column(chars)
    for xx, y, c in chars:
        if c in "中延変休" and x+.014 < xx < x+.40 and low < y < high:
            if re.search(r"中止|延期|変更|休止|休館", cell(chars, x+.014, x+.40, y)):
                raise ValueError("開催変更の可能性があり手動照合が必要です")
    # 市の定例表の列幅を使用。見出し・セルの値が変われば保留する。
    headers = [y for xx, y, c in chars if c == "行" and low-.15 < y < low and x < xx < x+.16
               and cell(chars, x+.014, x+.185, y) == "行事"
               and cell(chars, x+.185, x+.300, y) == "日時"]
    if len(headers) != 1:
        raise ValueError("表の見出しが不明")
    dates = []
    for xx, y, c in chars:
        if c != "L" or not x+.014 < xx < x+.16 or not low < y < high or abs(y-middle) > .018:
            continue
        name = cell(chars, x+.014, x+.185, y)
        if name == ocr.normalized(TITLE):
            stamp = cell(chars, x+.185, x+.300, y)
            dates.append((schedule_day(stamp, issue), xx, y))
    if not dates or len({row[0] for row in dates}) != len(dates):
        raise ValueError("対象行の確認が必要です")
    return sorted(dates)


def compare(located, lines, width, height, issue):
    """画像でも同じ行の名称と開始日時が得られた場合だけ採用する。"""
    when, left, y = located
    names, times = [], []
    for line in lines:
        cy = (line["y"] + line["bottom"]) / (2 * height)
        cx = line["x"] / width
        if abs(cy-y) > .006 or not left-.035 <= cx <= left+.225:
            continue
        value = ocr.normalized(line["text"])
        if re.fullmatch(r"石?Let'sgoとし[ょよ]かん", value) and abs(cx-left) < .035:
            names.append(value)
        if cx > left+.12 and STAMP.fullmatch(value):
            times.append(schedule_day(value, issue))
    if len(names) != 1 or times != [when]:
        raise ValueError("画像と表の照合が不一致または不十分")
    return when


def row_image(doc, number, left, y):
    """全体の認識で照合できなかった行だけを再描画する。"""
    page = doc[number-1]
    try:
        w, h = page.get_size()
        crop = (w*(left-.006), h*(1-y-.006), w*(1-left-.28), h*(y-.006))
        if min(crop) < 0:
            raise ValueError("行が確認範囲外です")
        bitmap = page.render(scale=2400/max(w, h), crop=crop)
        try:
            buf = BytesIO()
            ImageOps.expand(bitmap.to_pil(), border=32, fill="white").save(buf, "PNG")
            return buf.getvalue()
        finally:
            bitmap.close()
    finally:
        page.close()


def matches_row(lines, when, issue):
    values = [ocr.normalized(line["text"]) for line in sorted(lines, key=lambda line: line["x"])]
    if len(values) != 2 or not re.fullmatch(r"Let'sgoとし[ょよ]かん", values[0]):
        return False
    try:
        return schedule_day(values[1], issue) == when
    except ValueError:
        return False


def read_library_page(doc, number, issue, engine=ocr.recognize):
    pg = doc[number-1]
    try:
        chars = glyphs(pg)
        located = locate(chars, issue)
        width, height = pg.get_size()
    finally:
        pg.close()
    results = {}
    for size in (2400, 3650):
        scale = size / max(width, height)
        lines = engine([ocr.render(doc, number, size, grayscale=size > 2400)])[0]
        if any(re.search(r"中止|延期|休止|日程変更|開催変更", ocr.normalized(line["text"])) for line in lines):
            raise ValueError("変更や中止に関する記述を確認してください")
        for row in located:
            if results.get(row[0]):
                continue
            try:
                compare(row, lines, width * scale, height * scale, issue)
                results[row[0]] = size
            except ValueError:
                results[row[0]] = None
        if all(results.values()):
            break
    for when, left, y in located:
        if not results[when]:
            rows = engine([row_image(doc, number, left, y)])[0]
            if matches_row(rows, when, issue):
                results[when] = "row"
    return results


def inspect_issue(reader, entry, download=pdf.download):
    url = entry["url"]
    if not (url.startswith(CITY+"documents/") and pdf.attachment(url) and entry.get("status") == "checked"
            and not entry.get("truncated") and entry.get("sha256")):
        raise ValueError("月刊資料の確認が必要です")
    raw = download(reader, url)
    if sha256(raw).hexdigest() != entry["sha256"]:
        raise ValueError("資料が変わりました。最新号の再解析が必要です")
    matches = []
    with pdf.pdfium.PdfDocument(raw) as doc:
        for page in entry["pages"]:
            if "石川図書館" not in page["local"] or "おはなし会" not in page.get("signals", []):
                continue
            number = page["page"]
            if not 1 <= number <= len(doc):
                raise ValueError("ページ範囲外")
            found = read_library_page(doc, number, entry["issue"])
            matches.extend((when, number, size) for when, size in found.items())
    if not matches:
        raise ValueError("定例表が確認できません")
    return matches


def collect(issues, now, inspect=inspect_issue):
    results, seen = [], {}
    reader = pdf.w.Reader()
    blocked = False
    for name, entry in issues.items():
        item = dict(source=name, issue=entry.get("issue"), status="review", autoPublish=False,
                    url=entry.get("url"), checkedAt=now.isoformat(timespec="seconds"))
        try:
            if blocked:
                raise ValueError("取得制限のため中断")
            if entry.get("status") != "checked":
                raise ValueError("前段階で未確認")
            matches = inspect(reader, entry)
        except (pdf.ERRORS + (KeyError,)) as exc:
            blocked = blocked or getattr(exc, "code", None) in (403, 429)
            item["reason"] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            if isinstance(exc, OSError):
                item["status"] = "failed"
            results.append(item)
            continue
        for when, number, size in matches:
            result = dict(item, title=TITLE, venue=VENUE, page=number, ocrPass=size, publishedAt=None)
            results.append(result)
            if not size:
                result.update(tableDate=when.isoformat(timespec="minutes"), reason="表の文字と画像の照合が不十分")
                continue
            key = TITLE, VENUE, when
            result.update(startsAt=when.isoformat(timespec="minutes"),
                          evidence="館名・行事名・日時を座標で特定し、名称と日時を画像で照合")
            if key in seen:
                result.update(status="duplicate", reason="同じ行事・会場・開始日時")
                if item["url"] != seen[key]["url"]:
                    related = seen[key].setdefault("relatedUrls", [])
                    if item["url"] not in related:
                        related.append(item["url"])
            elif when <= now:
                result.update(status="pastStart", reason="開始時刻を経過。今後の予定から外す")
            else:
                result["reason"] = "発信元の初回公開日時・最新の変更状況は未確認"
            seen.setdefault(key, result)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("monthly", type=Path, help="trial_news_monthly.py の出力JSON")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    data = json.loads(args.monthly.read_text("utf8"))
    results = collect(data, datetime.now(JST))
    with args.out.open("x", encoding="utf8") as file:
        json.dump(results, file, ensure_ascii=False, indent=2)
    for item in results:
        print(item["source"], item["status"], item.get("startsAt", item["reason"]))
    if any(item["status"] == "failed" for item in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
