"""添付PDFの対象範囲・誤判定・再取得を防ぐオフライン試験。"""
import unittest
from unittest.mock import patch
import trial_news_pdf_links as links
import trial_news_pdf as pdf

URL = links.CITY + "documents/123/test.pdf"


class Sources(unittest.TestCase):
    def test_target(self):
        self.assertTrue(links.attachment(URL))
        for value in ("http://www.city.uruma.lg.jp/test.pdf", URL+"?test", URL+"/a", URL+"#page=2",
                      "https://example.org/x.pdf", links.CITY+"%2e%2e/a.pdf"):
            self.assertFalse(links.attachment(value))

    def test_headings(self):
        doc = links.page(('<div id="tmp_contents"><h3>講座A</h3><a href="/a.pdf">案内</a>'
                          '<a href="/a.pdf#p">再掲</a><a href="https://example.org/b.pdf">外部</a>'
                          '<h3>講座B</h3><a href="/b.pdf">別講座</a></div>').encode())
        row = dict(url=links.CITY, title="講座A", sourceId="IS-62")
        self.assertEqual(links.links(doc, row), [dict(url=links.CITY+"a.pdf", label="案内")])
        with self.assertRaises(ValueError):
            links.links(doc, dict(row, title="講座C"))

    def test_deduplication(self):
        rows = [dict(url=links.CITY, id=i, pdfs=[dict(url=URL)]) for i in ("a", "b")]
        with patch.object(pdf, "inspect_pdf", return_value={"pages": []}) as inspect:
            docs = list(pdf.collect(rows, [URL, URL], read=lambda *args: b"test"))
            inspect.assert_called_once()
        self.assertEqual(docs[0]["sources"], ["a", "b"])
        with self.assertRaises(ValueError):
            list(pdf.collect(rows, [links.CITY+"unlisted.pdf"]))

    def test_failed(self):
        rows = [dict(url=links.CITY, id="a", pdfs=[dict(url=URL)])]
        docs = list(pdf.collect(rows, [URL], read=lambda *args: b"broken"))
        self.assertIn("error", docs[0])
        self.assertNotIn("pages", docs[0])


class Content(unittest.TestCase):
    def test_no_text(self):
        self.assertTrue(pdf.inspect_text("", 1)["needsImage"])

    def test_places(self):
        self.assertEqual(pdf.inspect_text("石川県 金沢市 石川さん", 1)["local"], [])
        self.assertIn("石川図書館", pdf.inspect_text("石 川 図 書 館", 4)["local"])

    def test_school(self):
        raw = "入学説明会\n1 宮森小学校 000-0000 令和9年1月21日 (木） 14:30 15:00 校内体育館"
        info = pdf.inspect_text(raw, 1)
        self.assertNotIn("000-0000", str(info))
        event = info["schoolRows"][0]
        self.assertEqual(event["start"], "2027-01-21")
        self.assertEqual(event["time"], "15:00")
        self.assertEqual(event["reception"], "14:30")
        self.assertFalse(pdf.school_rows(raw.replace("木", "金")))
        self.assertFalse(pdf.school_rows(raw.replace("14:30", "\n14:30")))
        self.assertFalse(pdf.school_rows(raw.replace("宮森小学校", "宮森小学校 伊波小学校")))

    def test_period(self):
        raw = "入学説明会\n石川中学校 令和9年1月２５日～2月5日 オンデマンド"
        event = pdf.school_rows(raw)[0]
        self.assertEqual(event["end"], "2027-02-05")
        self.assertNotIn("time", event)
        self.assertFalse(pdf.school_rows(raw.replace("2月5日", "1月5日")))

    def test_page_dates_are_not_events(self):
        result = pdf.inspect_text("石川図書館 令和9年1月2日 中央図書館 2月6日", 1)
        self.assertEqual(result["pageDates"], ["令和9年1月2日", "2月6日"])
        self.assertNotIn("schoolRows", result)
        self.assertNotIn("eventStartsAt", result)


if __name__ == "__main__":
    unittest.main()
