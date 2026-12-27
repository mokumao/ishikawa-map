"""OCRと図書館の表の読み取り。Windows、実PDF、ネット接続がなくても動く試験。"""
from datetime import datetime
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import trial_news_library as lib
import trial_news_ocr as ocr

URL = lib.CITY + "documents/1/a.pdf"
NOW = datetime(2026, 12, 26, tzinfo=lib.JST)


def line(text, x=0, y=0):
    return dict(text=text, x=x, y=y, right=x+80, bottom=y+10)


class OcrTest(unittest.TestCase):
    def test_dates_and_times(self):
        raw = ocr.normalized(" １ 月 ９ 日 （ 土 ）午前１０ 時 ３０ 分 ")
        self.assertEqual(ocr.read_dates(raw), ["01-09"])
        self.assertEqual(ocr.read_times(raw), ["10:30"])
        self.assertEqual(ocr.read_times("午後1時半"), ["13:30"])
        self.assertEqual(ocr.read_dates("令和9年1月9日(土)"), ["2027-01-09"])
        self.assertEqual(ocr.read_dates("1月9日10:30"), ["01-09"])
        self.assertEqual(ocr.read_times("24時間受付 1時間"), [])

    def test_invalid(self):
        for s in ["2026年2月29日", "2027年1月9日(月)", "11月1牛日", "8/1出10:30", "13月3日", "4/31(土)"]:
            self.assertEqual(ocr.read_dates(s), [], s)
        self.assertTrue(ocr.inspect_lines([line("11月1牛日")])["uncertainDate"])

    def test_external(self):
        r = ocr.inspect_lines([line("場所 うるま市立勝連図書館"), line("お問合わせ 石川図書館 000-0000")])
        self.assertEqual(r["venueHints"], ["勝連図書館"])
        self.assertFalse(r["local"])
        self.assertNotIn("000", json.dumps(r))
        self.assertFalse(r["autoPublish"])

    def test_same_column(self):
        a = line("石川保健", 30, 55)
        b = line("相談センター", 32, 69)
        self.assertIn("石川保健相談センター", ocr.inspect_lines([a, b])["local"])
        b["x"] = 220
        self.assertNotIn("石川保健相談センター", ocr.inspect_lines([a, b])["local"])

    def test_name_or_group(self):
        for value in ["石川さん", "石川県金沢市", "石川太極拳同好会", "整理券配布場所 石川地区公民館"]:
            self.assertFalse(ocr.inspect_lines([line(value)])["local"])

    def test_empty(self):
        self.assertEqual(ocr.inspect_lines([])["status"], "review")
        self.assertFalse(ocr.inspect_lines([])["autoPublish"])

    def test_selection(self):
        data = dict(url=URL, pages=[dict(page=1, needsImage=True), dict(page=2)])
        self.assertEqual(ocr.select_pages([data, data]), {URL: {1}})
        with self.assertRaises(ValueError):
            ocr.select_pages([dict(data, url="https://example.org/unlisted.pdf")])

    def test_stop_on_block(self):
        source = dict(url=URL, pages=[dict(page=1, needsImage=True)])
        calls = []

        def blocked(reader, url):
            calls.append(url)
            raise HTTPError(url, 429, "limit", {}, None)

        other = dict(source, url=URL.replace("a.pdf", "b.pdf"))
        result = list(ocr.collect([source, other], blocked))
        self.assertEqual(calls, [URL])
        self.assertTrue(all(x["status"] == "failed" for x in result))

    def test_changed(self):
        source = dict(url=URL, size=100, pages=[dict(page=1, needsImage=True)])
        result = next(ocr.collect([source], lambda *args: b"different"))
        self.assertEqual(result["status"], "failed")
        self.assertIn("再解析", result["reason"])

    def test_no_text_leak(self):
        with patch("trial_news_ocr.subprocess.run") as run:
            run.return_value.returncode = 1
            run.return_value.stderr = b"private-data"
            with self.assertRaises(RuntimeError) as exc:
                ocr.recognize([b"private-data"])
            self.assertNotIn("private-data", str(exc.exception))


def letters(string, x, y):
    return [(x+i*.007, y, c) for i, c in enumerate(string)]


def table():
    glyphs = [(.51, y, c) for c, y in zip("中央石川勝連", [.35, .36, .386, .394, .42, .43])]
    glyphs += letters("行事", .59, .32) + letters("日時", .73, .32)
    for y, event, time in [(.36, "おはなし会", "1/9(土)11:00~"),
                           (.39, "Let'sgoとしょかん", "1/9(土)10:30~"),
                           (.42, "おはなしパラダイス", "1/9(土)11:00~")]:
        glyphs += letters(event, .55, y) + letters(time, .71, y)
    return glyphs


class LibraryTest(unittest.TestCase):
    def test_rollover(self):
        self.assertEqual(lib.schedule_day("1/9（土）10：30～", "2026-12").isoformat(), "2027-01-09T10:30:00+09:00")

    def test_invalid(self):
        for value in ["1/9(月)10:30", "1/9(土)25:00", "1/9(土)10:6", "1/9(土)10:60", "2/6(土)10:30", "8/1出10:30~"]:
            with self.assertRaises(ValueError):
                lib.schedule_day(value, "2026-12")

    def test_columns(self):
        located = lib.locate(table(), "2026-12")
        self.assertEqual(len(located), 1)
        self.assertEqual(located[0][0].strftime("%H:%M"), "10:30")

    def test_missing_header(self):
        for omit in ["中", "川", "連", "行", "時"]:
            with self.assertRaises(ValueError):
                lib.locate([x for x in table() if x[2] != omit], "2026-12")

    def test_change(self):
        for label in ("中止", "延期", "日程変更", "休止"):
            with self.assertRaises(ValueError):
                lib.locate(table() + letters(label, .84, .39), "2026-12")

    def test_network_error(self):
        def fail(*args):
            raise OSError("unavailable")
        result = lib.collect({"a": dict(status="checked", url=URL)}, NOW, fail)
        self.assertEqual(result[0]["status"], "failed")
        self.assertNotIn("startsAt", result[0])

    def test_different_days(self):
        cells = table() + letters("Let'sgoとしょかん", .55, .402) + letters("1/16(土)10:30~", .71, .402)
        dates = lib.locate(cells, "2026-12")
        self.assertEqual([x[0].day for x in dates], [9, 16])

    def test_cross_check(self):
        event = lib.locate(table(), "2026-12")[0]
        name = line("Let's go としよかん", 550, 385)
        time = line("1/9(土)10:30~", 710, 385)
        self.assertEqual(lib.compare(event, [name, time], 1000, 1000, "2026-12"), event[0])
        for other in (dict(time, y=355, bottom=365), dict(time, text="1/9(土)11:00~")):
            with self.assertRaises(ValueError):
                lib.compare(event, [name, other], 1000, 1000, "2026-12")

    def test_cropped_row(self):
        when = lib.schedule_day("1/9(土)10:30", "2026-12")
        first = line("Let'sgoとしょかん", 0)
        last = line("1/9(土)10:30", 150)
        self.assertTrue(lib.matches_row([first, last], when, "2026-12"))
        self.assertFalse(lib.matches_row([first, dict(last, text="1/9出10:30")], when, "2026-12"))

    def test_grouping(self):
        first = lib.schedule_day("1/9(土)10:30", "2026-12")
        second = first.replace(day=16)
        data = {k: dict(url=URL + k, status="checked") for k in ("a", "b")}
        results = lib.collect(data, NOW, lambda *a: [(first, 1, 2400), (second, 1, None)])
        self.assertEqual([x["status"] for x in results], ["review", "review", "duplicate", "review"])
        self.assertEqual(results[0]["relatedUrls"], [URL+"b"])
        self.assertNotIn("startsAt", results[1])
        self.assertTrue(all(not r["autoPublish"] for r in results))

    def test_past(self):
        old = NOW.replace(day=1)
        res = lib.collect({"a": dict(url=URL, status="checked")}, NOW, lambda *args: [(old, 1, 2400)])
        self.assertEqual(res[0]["status"], "pastStart")


if __name__ == "__main__":
    unittest.main()
