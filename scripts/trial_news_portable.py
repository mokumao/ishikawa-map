"""石川ニュースの移植性試験。OCRはローカルのNode.jsで実行し、公開処理には接続しない。"""
import argparse
import base64
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess

from PIL import Image, ImageOps

from trial_ishikawa_news import JST
import trial_news_library as library
import trial_news_ocr as ocr
import trial_news_pdf as pdf
from trial_news_pdf_links import ROOT, CITY

WORKER = Path(__file__).with_name("trial_news_wasm") / "recognize.cjs"


def recognize(images, codes=None):
    """画像の順序・件数を検査する。標準エラーやOCR全文をファイルに出さない。"""
    mode = "pages" if codes is None else "cells"
    if not 0 < len(images) <= (3 if mode == "pages" else 64):
        raise ValueError("一度に処理する画像数が範囲外です")
    if codes is None:
        codes = ["jpn"] * len(images)
    if len(images) != len(codes) or any(code not in ("eng", "jpn") for code in codes):
        raise ValueError("画像と言語指定が不一致です")
    payload = b"".join(
        json.dumps({"code": code, "png": base64.b64encode(image).decode("ascii")}).encode() + b"\n"
        for image, code in zip(images, codes)
    )
    try:
        response = subprocess.run(
            ["node", str(WORKER), mode], input=payload, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=30 + len(images) * (60 if mode == "pages" else 4),
            check=True,
        )
        result = []
        for index, line in enumerate(response.stdout.splitlines(), 1):
            obj = json.loads(line)
            if obj["index"] != index or not isinstance(obj["lines"], list):
                raise ValueError()
            for item in obj["lines"]:
                if (not isinstance(item["text"], str)
                        or not 0 <= item["x"] < item["right"]
                        or not 0 <= item["y"] < item["bottom"]):
                    raise ValueError()
            result.append(obj["lines"])
        if len(result) != len(images):
            raise ValueError()
        return result
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("OCRの実行環境または応答を確認してください") from exc


def separate_brackets(image):
    """㈯ など1文字幅の曜日だけ、左右の独立した括弧と中央の字に余白を置く。"""
    if max(image.size) > 220:
        raise ValueError("曜日の切り出し範囲が不正です")
    ink = {(x, y) for y in range(image.height) for x in range(image.width)
           if image.getpixel((x, y)) < 160}
    groups = []
    while ink:
        group = {ink.pop()}
        todo = list(group)
        while todo:
            x, y = todo.pop()
            for pt in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if pt in ink:
                    group.add(pt)
                    todo.append(pt)
                    ink.remove(pt)
        groups.append(group)
    if len(groups) < 3:
        return image
    groups.sort(key=lambda group: sum(x for x, _ in group) / len(group))

    def bracket(group):
        xs, ys = zip(*group)
        height = max(ys) - min(ys)
        return (max(xs) - min(xs)) * 3 < height and height > image.height * .35

    if not (bracket(groups[0]) and bracket(groups[-1])):
        return image
    padding = 20
    result = Image.new("L", (image.width + 2 * padding, image.height), 255)
    for i, group in enumerate(groups):
        dx = 0 if i == 0 else 2 * padding if i == len(groups) - 1 else padding
        for x, y in group:
            result.putpixel((x + dx, y), image.getpixel((x, y)))
    return result


def cell_image(page, left, right, y, scale, combined=False, dy=.006):
    """PDF全体を拡大せず、該当するセルだけを描画する。"""
    w, h = page.get_size()
    if not (0 <= left < right <= 1 and right - left < .15 and .006 < y < .994):
        raise ValueError("表の位置を確認できません")
    crop = (w * left, h * (1 - y - dy), w * (1 - right), h * (y - dy))
    bitmap = page.render(scale=scale / max(w, h), crop=crop, grayscale=True)
    try:
        image = ImageOps.expand(bitmap.to_pil(), border=24, fill=255)
        if combined:
            image = separate_brackets(image)
        output = BytesIO()
        image.save(output, "PNG")
        return output.getvalue()
    finally:
        bitmap.close()


def table_header(chars, issue):
    """資料の号と表題の月を照合し、1段表・2段表を見分ける。"""
    month = datetime.strptime(issue, "%Y-%m").month
    caption = f"定例おはなし会({month}月中旬~{month % 12 + 1}月初旬)"
    headings = []
    for x, y, value in chars:
        if value != "定" or not library.cell(chars, x - .002, x + .45, y).startswith(caption):
            continue
        for a, b, c in chars:
            if c == "行" and x - .01 < a < x + .15 and y + .009 < b < y + .04:
                header = library.cell(chars, a - .003, a + .37, b)
                if header.startswith(("行事日時サークル名", "行事名日時サークル名")):
                    headings.append((a, b, header.startswith("行事名")))
    if len(headings) != 1:
        raise ValueError("発行月と定例表の見出しを一意に照合できません")
    return headings[0]


def stacked_rows(chars, issue, x, y):
    """旧版の上段に月日と曜日、下段に時刻がある表。石川・勝連の区切りを必須にする。"""
    labels = sorted((b, c) for a, b, c in chars
                    if abs(a - (x - .057)) < .003 and y < b < y + .205)
    if "".join(c for _, c in labels) not in ("中央石川勝連", "石川勝連"):
        raise ValueError("旧版の館名を特定できません")
    stone, river, next_branch, _ = [b for b, _ in labels[-4:]]
    if not (.006 < river - stone < .018 and river < next_branch):
        raise ValueError("旧版の館名の境界を確認してください")
    middle = (stone + river) / 2
    low = (labels[-5][0] + stone) / 2 if len(labels) == 6 else y + .012
    high = (river + next_branch) / 2
    center = x + .147
    rows = []
    for a, b, c in chars:
        if c != "L" or not (x - .042 < a < x + .06 and low < b < high and abs(b - middle) < .018):
            continue
        if library.cell(chars, x - .042, x + .071, b) != ocr.normalized(library.TITLE):
            continue
        date = library.cell(chars, center - .054, center + .054, b - .005, .003)
        clock = library.cell(chars, center - .054, center + .054, b + .005, .003)
        rows.append((library.schedule_day(date + clock, issue), a, b))
    if not rows or len({r[0] for r in rows}) != len(rows) or len(rows) > 2:
        raise ValueError("旧版の日時を確認してください")
    return center, sorted(rows)


def locate_rows(chars, issue):
    """3館の位置と列見出しを照合。見出しの中心に合わせて日時の範囲を動かす。"""
    header_x, header_y, stacked = table_header(chars, issue)
    if stacked:
        return (*stacked_rows(chars, issue, header_x, header_y), True)
    x, middle, low, high = library.branch_column(chars)
    headers = []
    for xx, y, c in chars:
        if not (c == "行" and y == header_y and low - .15 < y < low and x < xx < x + .16):
            continue
        if library.cell(chars, x + .014, x + .18, y) != "行事":
            continue
        labels = sorted((a, s) for a, b, s in chars if abs(b - y) < .005 and x + .18 <= a < x + .29)
        if [s for _, s in labels] == ["日", "時"]:
            headers.append((labels[0][0] + labels[1][0]) / 2)
    if len(headers) != 1 or not x + .22 < headers[0] < x + .27:
        raise ValueError("表の見出しまたは列幅を確認してください")
    center = headers[0]
    rows = []
    for xx, y, c in chars:
        if not (low < y < high and x + .014 < xx < x + .42):
            continue
        if c in "中延変休取":
            line = library.cell(chars, x + .014, x + .42, y)
            if re.search(r"中止|延期|変更|休止|休館|取消", line):
                raise ValueError("中止や変更の可能性があります")
        if c != "L" or xx >= x + .16 or abs(y - middle) > .018:
            continue
        title = library.cell(chars, x + .014, center - .057, y).replace("ʼ", "'")
        if title == ocr.normalized(library.TITLE):
            stamp = library.cell(chars, center - .057, center + .057, y)
            rows.append((library.schedule_day(stamp, issue), xx, y))
    if not rows or len({r[0] for r in rows}) != len(rows) or len(rows) > 4:
        raise ValueError("対象行がないか、行の区別が困難です")
    return center, sorted(rows), False


def stamp_bounds(text_page, width, height, center, y, stacked=False):
    """日時欄の字形の間で分割。数字を切り落としたり括弧を数字に混ぜたりしない。"""
    boxes = []
    for index in range(text_page.count_chars()):
        left, bottom, right, top = text_page.get_charbox(index)
        if (center - .057 <= (left + right) / (2 * width) < center + .057
                and abs(1 - (bottom + top) / (2 * height) - y) < (.008 if stacked else .005)):
            value = ocr.normalized(text_page.get_text_range(index, 1))
            if value:
                boxes.append((left / width, right / width, value, 1 - (bottom + top) / (2 * height)))
    boxes.sort(key=lambda item: (stacked and item[3] > y, item[0]))
    labels = [item[2] for item in boxes]
    if not library.STAMP.fullmatch("".join(labels)):
        raise ValueError("日時欄の分割に失敗しました")
    opening = next((i for i, c in enumerate(labels) if "(" in c), None)
    closing = next((i for i, c in enumerate(labels) if ")" in c), None)
    if opening is None or closing is None or opening < 1 or closing + 1 >= len(labels):
        raise ValueError("曜日の位置を識別できません")

    def between(i):
        if boxes[i - 1][1] >= boxes[i][0]:
            raise ValueError("日時欄の文字が重なっています")
        return (boxes[i - 1][1] + boxes[i][0]) / 2

    end = between(len(labels) - 1) if labels[-1] in ("~", "〜") else boxes[-1][1] + .002
    if stacked and any((b[3] > y) != (i > closing) for i, b in enumerate(boxes)):
        raise ValueError("日付と時刻の上下関係を確認できません")
    clock = boxes[closing + 1][0] - .002 if stacked else between(closing + 1)
    day_end = boxes[closing][1] + .002 if stacked else clock
    return boxes[0][0] - .002, between(opening), day_end, clock, end, opening == closing


def row_images(page, text_page, center, left, y, stacked=False):
    start, weekday, day_end, clock, end, combined = stamp_bounds(text_page, *page.get_size(), center, y, stacked)
    shift = .005 if stacked else 0
    dy = .0045 if stacked else .006
    # 旧版の詰まった欧文書体は t とアポストロフィーが誤結合しやすい。
    if stacked:
        name = [cell_image(page, left - .006, left + .039, y, 5400),
                cell_image(page, left + .039, left + .103, y, 5400)]
    else:
        name = [cell_image(page, left - .006, left + .128, y, 5400)]
    return name + [
        cell_image(page, start, weekday, y - shift, 5400, dy=dy),
        cell_image(page, weekday, day_end, y - shift, 5400, combined, dy),
        cell_image(page, clock, end, y + shift, 5400, dy=dy),
    ]


def check_cells(cells, expected, issue):
    """数字や曜日の置換・補完はせず、4欄の一致を個別に確認する。"""
    if len(cells) == 5:
        prefix, suffix = cells[:2]
        name = []
        if len(prefix) == len(suffix) == 1:
            name = [{"text": prefix[0]["text"] + suffix[0]["text"]}]
        cells = [name, *cells[2:]]
    if len(cells) != 4:
        raise RuntimeError("照合欄の数が不正です")
    name, day, weekday, clock = [
        ocr.normalized(lines[0]["text"]) if len(lines) == 1 else "" for lines in cells
    ]
    matches = {
        "title": name == ocr.normalized(library.TITLE),
        "date": day == f"{expected.month}/{expected.day}" or day == expected.strftime("%m/%d"),
        "weekday": weekday == "(" + "月火水木金土日"[expected.weekday()] + ")",
        "time": clock == expected.strftime("%H:%M") or clock == f"{expected.hour}:{expected.minute:02d}",
    }
    if all(matches.values()) and library.schedule_day(day + weekday + clock, issue) != expected:
        raise ValueError("画像の日時と資料の発行月が一致しません")
    return matches


def read_page(page, issue, engine=recognize):
    chars = library.glyphs(page)
    if len(chars) > 16000:
        raise ValueError("表の文字数が範囲外です")
    images = []
    tp = page.get_textpage()
    try:
        if re.search(r"中止|延期|変更|休止|取消|休講|取りやめ", ocr.normalized(tp.get_text_bounded())):
            raise ValueError("中止や変更の記載を確認してください")
        center, rows, stacked = locate_rows(chars, issue)
        for _, left, y in rows:
            images.extend(row_images(page, tp, center, left, y, stacked))
    finally:
        tp.close()
    codes = (["eng"] if stacked else []) + ["jpn", "eng", "jpn", "eng"]
    output = engine(images, codes * len(rows))
    if len(output) != len(images):
        raise RuntimeError("照合欄が不足しています")
    for i, (when, _, _) in enumerate(rows):
        cells = output[i * len(codes):(i + 1) * len(codes)]
        yield when, check_cells(cells, when, issue)


def inspect_issue(reader, entry, download=pdf.download, engine=recognize):
    url = entry["url"]
    if (not url.startswith(CITY + "documents/") or not pdf.attachment(url)
            or entry.get("status") != "checked" or entry.get("truncated")
            or not re.fullmatch(r"[0-9a-f]{64}", entry.get("sha256", ""))):
        raise ValueError("月刊資料の確認が必要です")
    if not re.fullmatch(r"20\d{2}-(?:0[1-9]|1[0-2])", entry["issue"]):
        raise ValueError("発行年月が不正です")
    numbers = [page["page"] for page in entry["pages"] if "石川図書館" in page.get("local", [])
               and "おはなし会" in page.get("signals", [])]
    if not numbers and any(page.get("needsImage") for page in entry["pages"]):
        raise ValueError("文字情報のないページを原本で確認してください")
    if len(numbers) != 1:
        raise ValueError("対象ページを特定できません")
    number = numbers[0]
    raw = download(reader, url)
    if sha256(raw).hexdigest() != entry["sha256"]:
        raise ValueError("PDFが差し替えられました。再解析してください")
    with pdf.pdfium.PdfDocument(raw) as doc:
        if len(doc) != entry["pageCount"] or not 1 <= number <= len(doc):
            raise ValueError("ページ範囲が不一致です")
        pg = doc[number - 1]
        try:
            return [(when, number, checks) for when, checks in read_page(pg, entry["issue"], engine)]
        finally:
            pg.close()


def collect(entries, now, download=pdf.download, engine=recognize):
    """既存の過去日・重複判定を維持し、照合した項目と要確認の理由を残す。"""
    if not 0 < len(entries) <= 48:
        raise ValueError("一度に確認できるのは1〜48冊です")
    details = {}

    def inspect(reader, entry):
        matches = []
        try:
            rows = inspect_issue(reader, entry, download, engine)
        except RuntimeError as exc:
            raise OSError("画像認識が完了しませんでした") from exc
        for when, number, checks in rows:
            details[(entry["url"], when.isoformat(timespec="minutes"))] = checks
            matches.append((when, number, "cells" if all(checks.values()) else None))
        return matches

    results = library.collect(entries, now, inspect)
    for item in results:
        stamp = item.get("startsAt") or item.get("tableDate")
        if stamp:
            item["checks"] = details[(item["url"], stamp)]
        elif item["status"] == "failed":
            item["reason"] = "資料の取得またはOCRの実行に失敗しました"
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["library", "pages"])
    parser.add_argument("input", type=Path, help="月刊資料のJSON、またはPDF確認結果のJSONL")
    parser.add_argument("out", type=Path, help="リポジトリ外の新規ファイル")
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    raw = args.input.read_text("utf-8-sig")
    if args.mode == "library":
        results = collect(json.loads(raw), datetime.now(JST))
        print("日時照合できた件数", sum("startsAt" in row for row in results))
    else:
        entries = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if any(item.get("truncated") or item.get("error") for item in entries):
            parser.error("PDFの解析が未完了です")
        results = list(ocr.collect(entries, engine=recognize))
        print("確認ページ数", sum(len(row["pages"]) for row in results))
    with args.out.open("x", encoding="utf8") as output:
        json.dump(results, output, ensure_ascii=False, indent=2)
    failures = sum(row["status"] == "failed" for row in results)
    print("処理失敗", failures, "自動掲載なし")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
