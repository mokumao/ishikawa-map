"""行事一覧と個別告知の突合。ネット接続は使わない。"""
from datetime import datetime, timedelta
import json
import unittest
from urllib.error import HTTPError

import trial_news_library_events as ev

NOW = datetime(2026, 12, 27, tzinfo=ev.site.JST)
FIRST = "令和9年1月10日(日)"
SECOND = "令和9年1月17日(日)"
HOUR = "午後3時30分~"
BOTH = f"①{FIRST}②{SECOND}いずれも{HOUR}"
TITLE = "冬の特別行事「かるた大会」"
URL = ev.FOLDER + "p000124.html"


def listing(times=BOTH, venue=ev.VENUE, title=TITLE):
    return (f"<h3>{title}</h3><table><tr><td rowspan='2'></td>"
            "<td>参加対象</td><td>日時</td><td>場所</td></tr>"
            f"<tr><td>子ども</td><td>{times} 申込不要 石川図書館 000-000-0000</td>"
            f"<td>{venue}</td></tr></table>")


def index(row=None, link=URL):
    if row is None:
        row = listing()
    return (f"<main id='tmp_contents'><h2>中央図書館</h2>{listing(venue='中央図書館')}"
            f"<h2>石川図書館</h2>{row}<h2>勝連図書館</h2>{listing(venue='勝連図書館')}</main>"
            f"<a href='{link}'>令和8年度 {TITLE}のお知らせ！(石川図書館)</a>").encode()


def detail(first=FIRST, second=SECOND, venue=ev.VENUE, extra=""):
    return (f"<main id='tmp_contents'><h1>{TITLE}のお知らせ!(石川図書館)</h1>"
            f"<p>日時:①{first}{HOUR}</p><p>②{second}{HOUR}</p>"
            f"<p>場所:うるま市立{venue}(000-000-0000)</p>{extra}</main>").encode()


def run(index_html=None, body=None, now=NOW):
    pages = {ev.INDEX: index() if index_html is None else index_html, URL: body or detail()}
    return ev.collect(pages.__getitem__, now)


class DateTest(unittest.TestCase):
    def test_numbered_dates(self):
        self.assertEqual(ev.dates(BOTH), ev.dates(f"①{FIRST}{HOUR}②{SECOND}{HOUR}"))
        self.assertEqual([v.day for v in ev.dates(BOTH)], [10, 17])
        self.assertEqual(ev.dates("令和9年1月16日(土) 午後2時30分～(約30分)")[0].hour, 14)

    def test_clock(self):
        for time, h, minute in [("午前12時", 0, 0), ("午後12時", 12, 0), ("午前10時半", 10, 30)]:
            stamp = ev.dates(FIRST + time + "~")[0]
            self.assertEqual((stamp.hour, stamp.minute), (h, minute))

    def test_no_guess(self):
        for bad in [BOTH.replace("いずれも", ""), BOTH.replace(SECOND, FIRST), BOTH.replace("(日)", "(月)"),
                    BOTH.replace("30分", "60分"), BOTH.replace("午後3", "午後15"), BOTH + "中止",
                    "毎月第1土曜日", BOTH.replace("1月10日", "2月31日"), FIRST + HOUR + SECOND]:
            with self.assertRaises(ValueError, msg=bad):
                ev.dates(bad)


class EventTest(unittest.TestCase):
    def test_two_dates_in_one_notice(self):
        result = run()
        self.assertFalse(result["issues"])
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(len({x["id"] for x in result["items"]}), 2)
        self.assertEqual([i["id"] for i in run(now=NOW + timedelta(days=1))["items"]],
                         [i["id"] for i in result["items"]])
        self.assertNotIn("000-000", json.dumps(result))
        for record in result["items"]:
            self.assertEqual(record["status"], "review")
            self.assertIsNone(record["publishedAt"])
            self.assertFalse(record["autoPublish"])
            self.assertEqual(record["relatedUrls"], [ev.INDEX])

    def test_second_date_still_future(self):
        result = run(now=datetime(2027, 1, 10, 15, 30, tzinfo=ev.site.JST))
        self.assertEqual([x["status"] for x in result["items"]], ["expired", "review"])

    def test_mismatched_notice(self):
        for body in [detail(venue="勝連図書館"), detail(first="令和9年1月3日(日)"),
                     detail(extra="<p>中止になりました</p>"), detail(extra="<p>1月24日追加</p>"),
                     detail().replace("午後3".encode(), "午後2".encode(), 1)]:
            result = run(body=body)
            self.assertFalse(result["items"])
            self.assertTrue(result["issues"])

    def test_untrusted_table(self):
        for row in [listing(venue="中央図書館"), listing(times=BOTH + "延期"), listing() * 2,
                    listing().replace("場所", "問合せ先"), listing(times=BOTH + " 1月24日も開催")]:
            result = run(index(row))
            self.assertFalse(result["items"])
            self.assertTrue(result["issues"])

    def test_missing_or_ambiguous_section(self):
        for raw in [b"<main></main>", index(""), index("<h2>石川図書館</h2>" + listing())]:
            with self.assertRaises(ValueError):
                run(raw)

    def test_external_link(self):
        with self.assertRaises(ValueError):
            run(index(link="https://example.org/a.html"))

    def test_http_limit(self):
        def blocked(url):
            if url == ev.INDEX:
                return index()
            raise HTTPError(url, 429, "limit", {}, None)
        report = ev.collect(blocked, NOW)
        self.assertFalse(report["items"])
        self.assertTrue(report["issues"][0]["failed"])


if __name__ == "__main__":
    unittest.main()
