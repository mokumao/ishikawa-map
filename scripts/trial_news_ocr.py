"""ローカルOCRで画像ページを確認する。公開判断やOCR全文の保存は行わない。"""
import argparse
import base64
from collections import defaultdict
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

import trial_news_pdf as pdf
from trial_news_pdf_links import ROOT
from trial_ishikawa_news import JST, clean

WORKER = Path(__file__).with_name("trial_news_windows_ocr.ps1")
EXTERNAL = re.compile(r"勝連図書館|中央図書館|海の文化資料館|ゆらてく|与那城総合公園|安慶名公民館|与那城こども園|赤道こども園")
CONTEXT = re.compile(r"場所|会場|開催地|所在地|日時|開始|開演|開催期間|受付|申込|締切|定例|募集|中止|延期|終了|実施済|開催されました")
NON_VENUE = re.compile(r"問合|問い合わせ|問合わせ|お問合|連絡先|配布場所|受付場所|申込先|申込場所|引換場所|集合場所|駐車場|出発地")
DAY = re.compile(
    r"(?<![0-9./年月])(?:(20\d{2}|令和(?:元|\d{1,2}))年)?"
    r"(1[0-2]|0?[1-9])(月|/)(3[01]|[12]\d|0?[1-9])(日|(?![\d/]))"
    r"(?:\(([月火水木金土日])(?:曜日)?\))?"
)
CLOCK = re.compile(r"(?<![\d:/])(午前|午後)?([01]?\d|2[0-3])(?::([0-5]\d)|時(?!間)(?:([0-5]?\d)分|半)?)(?![\d:])")
MAX_PAGES = 32


def normalized(value):
    # ①〜⑳を数値扱いすると、丸で囲まれた曜日の誤読が別の日付に化ける。
    value = re.sub("[①-⑳]", "□", value)
    return re.sub(r"\s+", "", clean(value)).replace("’", "'")


def read_dates(value):
    """年なしは月日のまま保持。数字や曜日を推測で補正しない。"""
    found = []
    for m in DAY.finditer(value):
        raw_year, month, sep, day, suffix, weekday = m.groups()
        if sep == "月" and not suffix:
            continue
        if sep == "/" and not (suffix or weekday or raw_year):
            continue
        if value[m.end():].startswith("(") and not weekday:
            continue
        if raw_year and raw_year.startswith("令和"):
            year = 2018 + int(raw_year[2:].replace("元", "1"))
        else:
            year = int(raw_year) if raw_year else None
        try:
            when = date(year or 2000, int(month), int(day))
        except ValueError:
            continue
        if year and weekday and "月火水木金土日"[when.weekday()] != weekday:
            continue
        found.append(when.isoformat() if year else when.strftime("%m-%d"))
    return sorted(set(found))


def read_times(value):
    result = set()
    for m in CLOCK.finditer(value):
        half, hr, mins, jp_mins = m.groups()
        hour = int(hr)
        if half and not 1 <= hour <= 12:
            continue
        if half:
            hour = hour % 12 + 12 * (half == "午後")
        minute = int(mins or jp_mins or (30 if m[0].endswith("半") else 0))
        result.add(f"{hour:02d}:{minute:02d}")
    return sorted(result)


def recognize(images):
    """画像は標準入力のみで渡す。全文や電話番号をログに含めない。"""
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(WORKER)]
    payload = b"".join(base64.b64encode(image) + b"\n" for image in images)
    try:
        process = subprocess.run(command, input=payload, capture_output=True, timeout=20 + 35 * len(images))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Windowsの日本語OCRを起動・完了できません") from exc
    if process.returncode:
        raise RuntimeError("日本語OCRエンジンを使用できません")
    try:
        result = [json.loads(line)["lines"] for line in process.stdout.splitlines()]
    except (KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("OCRの応答を確認できません") from exc
    if len(result) != len(images):
        raise RuntimeError("OCRの応答件数が一致しません")
    return result


def render(document, number, long_edge=2400, grayscale=False):
    if not 1 <= number <= len(document) or not 800 <= long_edge <= 3800:
        raise ValueError("ページ番号または画像サイズが範囲外")
    page = document[number - 1]
    try:
        bitmap = page.render(scale=long_edge / max(page.get_size()), grayscale=grayscale)
        try:
            image = bitmap.to_pil()
            output = BytesIO()
            image.save(output, "PNG")
            return output.getvalue()
        finally:
            bitmap.close()
    finally:
        page.close()


def inspect_lines(lines):
    """ページ内の施設・日付・時刻は照合用。近くに見えても独立した値として扱う。"""
    local, other, explicit, dates, times, terms = (set() for _ in range(6))
    uncertain = False
    for line in lines:
        value = normalized(line["text"])
        if NON_VENUE.search(value):
            continue
        if re.search(r"\d+月[^日月]{0,4}日", value) and not read_dates(value):
            uncertain = True
        if re.search(r"\d+日□|令\d+年|[一ー]\d月|\d月[一ー]", value):
            uncertain = True
        places = set(pdf.PLACE.findall(value.replace("うるま市石川", "石川")))
        if "うるま市石川" in value and not re.search(r"うるま市石川(?:県|さん)", value):
            places.add("うるま市石川")
        if value.endswith("石川保健") and "x" in line:
            # 同じ列の直下にある後半だけを結合する。別の欄とは混ぜない。
            height = max(1, line["bottom"] - line["y"])
            if any(abs(row["x"] - line["x"]) <= height
                   and 0 < row["y"] - line["y"] <= height * 2
                   and normalized(row["text"]) == "相談センター" for row in lines):
                places.add("石川保健相談センター")
        local.update(places)
        outside = set(EXTERNAL.findall(value))
        other.update(outside)
        if re.match(r"^[・●○【]*(?:場所|会場|開催地)", value):
            explicit.update(places | outside)
        dates.update(read_dates(value))
        times.update(read_times(value))
        terms.update(CONTEXT.findall(value))
    return dict(lines=len(lines), local=sorted(local), other=sorted(other),
                venueHints=sorted(explicit), pageDates=sorted(dates), pageTimes=sorted(times),
                signals=sorted(terms), uncertainDate=uncertain, autoPublish=False, status="review",
                reason="原典の行と列を確認" if lines else "認識文字なし。原本の確認が必要")


def run_pages(document, numbers, engine=recognize):
    numbers = sorted(set(numbers))
    if not numbers or len(numbers) > MAX_PAGES:
        raise ValueError("対象ページ数が範囲外です")
    for start in range(0, len(numbers), 3):
        group = numbers[start:start + 3]
        images = [render(document, n) for n in group]
        results = engine(images)
        if len(group) != len(results):
            raise RuntimeError("OCRの結果件数が不一致")
        for n, lines in zip(group, results):
            yield {"page": n, **inspect_lines(lines)}


def select_pages(entries):
    chosen = defaultdict(set)
    for entry in entries:
        if not pdf.attachment(entry["url"]):
            raise ValueError("試験対象外のPDF")
        for page in entry.get("pages", []):
            if page.get("needsImage"):
                chosen[entry["url"]].add(page["page"])
    if sum(len(pages) for pages in chosen.values()) > MAX_PAGES:
        raise ValueError("一度に調査するページが多すぎます")
    return chosen


def collect(entries, download=pdf.download, engine=recognize):
    reader = pdf.w.Reader()
    blocked = set()
    for url, numbers in select_pages(entries).items():
        entry = dict(url=url, pages=[], requested=sorted(numbers), autoPublish=False)
        host = urlsplit(url).netloc
        try:
            if host in blocked:
                raise ValueError("取得制限のため中断")
            raw = download(reader, url)
            entry["sha256"] = sha256(raw).hexdigest()
            for previous in entries:
                if previous["url"] != url:
                    continue
                if previous.get("size", len(raw)) != len(raw) or previous.get("sha256", entry["sha256"]) != entry["sha256"]:
                    raise ValueError("前回から資料が変更されたためPDFの再解析が必要です")
            with pdf.pdfium.PdfDocument(raw) as document:
                entry["pages"] = list(run_pages(document, numbers, engine))
            entry["status"] = "review"
        except pdf.ERRORS as exc:
            if getattr(exc, "code", None) in (403, 429):
                blocked.add(host)
            entry.update(status="failed", reason=type(exc).__name__)
            if isinstance(exc, ValueError) and "再解析" in str(exc):
                entry["reason"] = "原本に変更あり。PDFを再解析してください"
        entry["checkedAt"] = datetime.now(JST).isoformat(timespec="seconds")
        yield entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checked", type=Path, help="trial_news_pdf.py の出力（JSONL）")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.resolve().is_relative_to(ROOT):
        parser.error("リポジトリ外の新規ファイルを指定してください")
    entries = [json.loads(line) for line in args.checked.read_text("utf8").splitlines() if line.strip()]
    problems = sum(bool(x.get("error") or x.get("truncated")) for x in entries)
    output = list(collect(entries))
    failures = sum(item["status"] == "failed" for item in output)
    with args.out.open("x", encoding="utf8") as stream:
        json.dump({"documents": output, "upstreamIncomplete": problems}, stream, ensure_ascii=False, indent=2)
    print("処理ページ数", sum(len(item["pages"]) for item in output), "失敗資料数", failures, "元の解析未完了", problems)
    if failures or problems:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
