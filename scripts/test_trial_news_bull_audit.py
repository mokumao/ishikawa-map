"""闘牛の見送り・別大会・日付の上書きを防ぐ回帰試験。"""
from datetime import datetime
import unittest
from urllib.error import HTTPError

import trial_news_bull_audit as bull

NOW = datetime(2026, 12, 27, tzinfo=bull.site.JST)
DATED = "2027年1月2日（土）"
TITLE = DATED + "新春華牛大闘牛大会"
BODY = "新春華牛大闘牛大会 日時：" + DATED + " 時間：13時試合開始 場所：うるま市石川多目的ドーム"


def page(title=TITLE, body=BODY):
    return (f"<h2 class='title'>{title}</h2><div class='main-post'><div class='ssp_body'>{body}</div></div>"
            "<div class='main-post'><div class='set-relevance'>元日大会の開催見送り</div></div>").encode()


def make(i=1, title=TITLE, summary=BODY, date="2027-01-02"):
    return dict(id=str(i), url=f"https://togyu.ti-da.net/e{i}.html", status="duplicate",
                sourceId=bull.BLOG, fingerprint="shared", title=title, summary=summary,
                publishedAt=f"2026-12-0{i}", eventStartsAt=date)


def audit(items, read=lambda url: page()):
    return bull.audit({"candidates": items}, NOW, read)


class AuditTest(unittest.TestCase):
    def test_cancelled_event_does_not_inherit_related_date(self):
        row = make(title="元日の闘牛大会開催見送りのお知らせ", summary="今帰仁闘牛場。なお、石川多目的ドームは1月2日開催")
        row["status"] = "published"
        result = audit([row], lambda url: self.fail("見送りを開催扱いした"))
        self.assertFalse(result["items"])
        self.assertEqual(len(result["issues"]), 1)
        self.assertFalse(result["autoPublish"])

    def test_body_only_and_nearby_articles(self):
        self.assertFalse(audit([make()], lambda _: page(body=BODY + " 開催延期"))["items"])
        good = audit([make()])["items"][0]
        self.assertEqual(good["eventStartsAt"], "2027-01-02T13:00+09:00")
        self.assertFalse(good["autoPublish"])

    def test_only_true_duplicates_fold(self):
        d = "2027年1月3日（日）"
        second = make(3, TITLE.replace(DATED, d), BODY.replace(DATED, d), "2027-01-03")
        third = make(4, TITLE.replace("華牛", "特別"), BODY.replace("華牛", "特別"))
        rows = [make(1), make(2), second, third]
        pages = {x["url"]: page(x["title"], x["summary"]) for x in rows}
        result = audit(rows, pages.__getitem__)
        self.assertEqual(len(result["conflictingGroups"]), 1)
        self.assertEqual(len(result["items"]), 3)
        self.assertEqual(len({r["fingerprint"] for r in result["items"]}), 3)
        self.assertEqual(sum(len(r["archivedRelatedUrls"]) for r in result["items"]), 1)

    def test_conflicting_archived_time(self):
        self.assertFalse(audit([make(1, summary=BODY.replace("13時", "14時")), make(2)])["items"])

    def test_ambiguous_sources(self):
        for body in [BODY.replace("石川多目的ドーム", "今帰仁闘牛場"),
                     BODY.replace("13時", "25時"), BODY.replace("2日", "3日"),
                     BODY.replace("土", "月"), BODY + " 場所:別会場", BODY.replace("華牛", "特別")]:
            self.assertFalse(audit([make()], lambda _: page(body=body))["items"], body)

    def test_incomplete_or_redirected(self):
        for raw in [b"", b"<html>empty</html>", page() * 2, page(title=TITLE.replace("華牛", "別"))]:
            result = audit([make()], lambda _: raw)
            self.assertFalse(result["items"])
        with self.assertRaises(ValueError):
            bull.read_post("https://example.org/e1234.html")

    def test_429_stops_fetching(self):
        calls = []

        def reject(url):
            calls.append(url)
            raise HTTPError(url, 429, "limit", {}, None)

        result = audit([make(), make(2, title=TITLE.replace("華牛", "スペシャル"))], reject)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(result["issues"]), 2)
        self.assertTrue(all(i["failed"] for i in result["issues"]))


if __name__ == "__main__":
    unittest.main()
