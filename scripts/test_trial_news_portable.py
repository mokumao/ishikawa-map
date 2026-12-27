"""本番サイト・ネットワーク・OCRモデルなしで行う移植性試験。"""
from datetime import datetime
import json
from subprocess import CompletedProcess, TimeoutExpired
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from PIL import Image

import trial_news_portable as trial

NOW = datetime(2026, 12, 27, tzinfo=trial.JST)
URL = trial.CITY + "documents/2516/sample.pdf"
WHEN = datetime(2027, 1, 9, 10, 30, tzinfo=trial.JST)


def cells(*values):
    return [[{"text": v}] for v in values]


def issue(url=URL):
    return dict(issue="2026-12", status="checked", url=url, sha256="0" * 64,
                pages=[dict(page=1, local=["石川図書館"], signals=["おはなし会"])], pageCount=1)


class WorkerTest(unittest.TestCase):
    def response(self, index=1, **fields):
        row = dict(text="日", x=1, y=1, right=9, bottom=9)
        row.update(fields)
        return CompletedProcess([], 0, json.dumps(dict(index=index, lines=[row])).encode())

    def test_valid(self):
        with patch.object(trial.subprocess, "run", return_value=self.response()) as mock:
            self.assertEqual(trial.recognize([b"image"])[0][0]["text"], "日")
            self.assertEqual(mock.call_args.args[0][-1], "pages")
            self.assertEqual(mock.call_args.kwargs["stderr"], trial.subprocess.DEVNULL)

    def test_limits(self):
        for imgs, langs in [([], None), ([b"a"] * 4, None), ([b"a"], ["bad"]), ([b"a"], [])]:
            with self.assertRaises(ValueError):
                trial.recognize(imgs, langs)

    def test_invalid_response(self):
        for data in [self.response(index=2), self.response(bottom=0), self.response(text=None),
                     CompletedProcess([], 0, b"bad"), CompletedProcess([], 0, b"")]:
            with patch.object(trial.subprocess, "run", return_value=data), self.assertRaises(RuntimeError):
                trial.recognize([b"image"])

    def test_timeout(self):
        with patch.object(trial.subprocess, "run", side_effect=TimeoutExpired("node", 1)):
            with self.assertRaises(RuntimeError):
                trial.recognize([b"a"])


class CellTest(unittest.TestCase):
    def setUp(self):
        self.good = [trial.library.TITLE, "1/9", "(土)", "10:30"]

    def test_columns(self):
        for value in [self.good, ["Let's go", "としょかん", "１／９", "（土）", "１０：３０"]]:
            self.assertTrue(all(trial.check_cells(cells(*value), WHEN, "2026-12").values()))

    def test_mismatches(self):
        for index, bad in [(0, "おはなしワールド"), (1, "1/19"), (1, "①/9"), (2, "(出)"),
                           (2, "(日)"), (2, ""), (3, "10:00"), (3, "10:30中止")]:
            values = self.good.copy()
            values[index] = bad
            self.assertFalse(all(trial.check_cells(cells(*values), WHEN, "2026-12").values()))

    def test_multiple_lines(self):
        values = cells(*self.good)
        values[0].append({"text": "中止"})
        self.assertFalse(trial.check_cells(values, WHEN, "2026-12")["title"])

    def test_wrong_year(self):
        with self.assertRaises(ValueError):
            trial.check_cells(cells(*self.good), WHEN, "2025-12")

    def test_caption(self):
        def line(s, y, start):
            return [(start + i * .01, y, c) for i, c in enumerate(s)]
        chars = line("定例おはなし会(12月中旬~1月初旬)", .3, .50) + line("行事日時サークル名等", .32, .59)
        self.assertEqual(trial.table_header(chars, "2026-12"), (.59, .32, False))
        for bad, key in [(chars, "2026-11"), (chars * 2, "2026-12")]:
            with self.assertRaises(ValueError):
                trial.table_header(bad, key)

    def test_brackets(self):
        image = Image.new("L", (64, 64), 255)
        for x in [4, 30, 60]:
            for y in range(12, 52):
                image.putpixel((x, y), 0)
        result = trial.separate_brackets(image)
        self.assertEqual(result.size, (104, 64))
        self.assertEqual(result.histogram()[0], image.histogram()[0])
        with self.assertRaises(ValueError):
            trial.separate_brackets(Image.new("L", (256, 40), 255))


class TrialTest(unittest.TestCase):
    def test_no_unverified_sources(self):
        for row in [issue("https://example.org/a.pdf"), dict(issue(), truncated=True),
                    dict(issue(), sha256=""), dict(issue(), pages=[{"needsImage": True}]),
                    dict(issue(), pages=issue()["pages"] * 2)]:
            with self.assertRaises(ValueError):
                trial.inspect_issue(None, row, lambda *_: self.fail("unexpected download"))

    def test_changed_pdf(self):
        with self.assertRaisesRegex(ValueError, "差し替え"):
            trial.inspect_issue(None, issue(), lambda *_: b"changed")

    def test_429(self):
        calls = []

        def reject(_, url):
            calls.append(url)
            raise HTTPError(url, 429, "limit", {}, None)

        rows = trial.collect({"a": issue(), "b": issue(URL.replace("sample", "second"))}, NOW, reject)
        self.assertEqual(calls, [URL])
        self.assertEqual(rows[0]["status"], "failed")
        self.assertFalse(any(x["autoPublish"] or "startsAt" in x for x in rows))

    def test_hold_partial_match_and_duplicates(self):
        checks = dict(title=True, date=True, weekday=True, time=True)
        results = [[(WHEN, 1, checks)], [(WHEN, 1, checks)], [(WHEN, 1, dict(checks, weekday=False))]]
        inputs = {s: issue(URL.replace("sample", s)) for s in "abc"}
        with patch.object(trial, "inspect_issue", side_effect=results):
            rows = trial.collect(inputs, NOW)
        self.assertEqual([r["status"] for r in rows], ["review", "duplicate", "review"])
        self.assertEqual(rows[0]["relatedUrls"], [inputs["b"]["url"]])
        self.assertNotIn("startsAt", rows[2])
        self.assertFalse(rows[2]["checks"]["weekday"])
        self.assertFalse(any(r["autoPublish"] for r in rows))

    def test_failure_has_no_false_evidence(self):
        with patch.object(trial, "inspect_issue", side_effect=RuntimeError("private text")):
            rows = trial.collect({"a": issue()}, NOW)
        self.assertEqual(rows[0]["status"], "failed")
        self.assertNotIn("private text", str(rows))
        self.assertNotIn("startsAt", rows[0])


if __name__ == "__main__":
    unittest.main()
