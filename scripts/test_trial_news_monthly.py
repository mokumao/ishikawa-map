"""市の月刊資料を模したオフライン試験。"""
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

import trial_news_monthly as m

ROOT = m.CITY + "shiseijouhou/kouhou/"
JAN = "No.262：広報うるま 令和９年１月１日号（PDF版）"
DEC = "No.261：広報うるま 令和8年12月1日号（PDF版）"


def html(heading, body):
    return f'<h1>{heading}</h1><div id="tmp_contents">{body}</div>'.encode()


def link(name, path):
    return f'<a href="{path}">{name}</a>'


class MonthlyTest(unittest.TestCase):
    def setUp(self):
        self.docs = {
            m.BULLETIN: html("広報うるま", link("2026年(令和8年)広報うるまPDF版", ROOT+"old.html")
                             + link("2027年(令和9年)広報うるまPDF版", ROOT+"new.html")),
            ROOT+"new.html": html("2027年", ""),
            ROOT+"old.html": html("2026年", link(JAN, "jan.html") + link(DEC, "dec.html")),
            ROOT+"jan.html": html(JAN, link("P01", "/p01.pdf") + link("全ページ一括ダウンロード", "/full.pdf")),
            m.LIBRARY: html("としょかんだより1月号", "<h2>2027年</h2>" + link("1月号", "/a.pdf")
                            + "<h2>2026年</h2>" + link("12月号", "/b.pdf")),
        }
        self.inspect = Mock(return_value=dict(pageCount=1, pages=[{"page": 1}], truncated=False))

    def run_check(self, previous=None, raw=b"first"):
        return m.check(self.docs.__getitem__, previous, lambda reader, url: raw, self.inspect)

    def test_previous_archive_and_whole_issue(self):
        entry = m.bulletin(self.docs.__getitem__)
        self.assertEqual(entry["issue"], "2027-01")
        self.assertEqual(entry["url"], m.CITY+"full.pdf")
        self.assertEqual(entry["linkCount"], 2)

    def test_library_year_not_filename_or_position(self):
        entry = m.library(self.docs.__getitem__)
        self.assertEqual(entry["issue"], "2027-01")
        self.assertEqual(entry["url"], m.CITY+"a.pdf")

    def test_wrong_issue(self):
        self.docs[ROOT+"jan.html"] = html(DEC, link("一括版", "/full.pdf"))
        result = self.run_check()
        self.assertEqual(result["広報うるま"]["status"], "review")
        self.assertEqual(result["としょかんだより"]["status"], "checked")

    def test_no_whole_issue(self):
        self.docs[ROOT+"jan.html"] = html(JAN, link("P01", "/p01.pdf"))
        self.assertEqual(self.run_check()["広報うるま"]["status"], "review")

    def test_ambiguous_attachments(self):
        self.docs[m.LIBRARY] = html("としょかんだより1月号", "<h2>2027年</h2>"
                                    + link("1月号", "/a.pdf") + link("1月号", "/b.pdf"))
        self.assertEqual(self.run_check()["としょかんだより"]["status"], "review")

    def test_missing_and_external(self):
        self.docs[m.LIBRARY] = html("としょかんだより1月号", "<h2>2027年</h2>"
                                    + link("1月号", "https://example.org/no.pdf"))
        self.assertEqual(self.run_check()["としょかんだより"]["status"], "review")

    def test_dates(self):
        self.assertEqual(m.issue_label("広報うるま令和元年5月号"), "2019-05")
        with self.assertRaises(ValueError):
            m.year_label("2027年(令和8年)")
        with self.assertRaises(ValueError):
            m.issue_label("広報うるま2027年13月号")

    def test_unchanged_and_corrected(self):
        first = self.run_check()
        second = self.run_check(first)
        self.assertEqual(self.inspect.call_count, 2)
        self.assertTrue(all(x["reused"] for x in second.values()))
        third = self.run_check(second, b"revision")
        self.assertEqual(self.inspect.call_count, 4)
        self.assertTrue(all(not x["reused"] and not x["autoPublish"] for x in third.values()))

    def test_older_issue(self):
        previous = self.run_check()
        previous["広報うるま"]["issue"] = "2027-02"
        self.assertEqual(self.run_check(previous)["広報うるま"]["status"], "review")

    def test_stop_on_rate_limit(self):
        read = Mock(side_effect=HTTPError(m.BULLETIN, 429, "busy", {}, None))
        result = m.check(read)
        read.assert_called_once()
        self.assertTrue(all(x["status"] == "review" for x in result.values()))


if __name__ == "__main__":
    unittest.main()
