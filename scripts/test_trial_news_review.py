"""石川ニュース再調査のオフライン試験。"""
from datetime import datetime
import unittest

import trial_news_facts as f
import trial_news_review as v

NOW = datetime(2026, 12, 26, tzinfo=v.JST)


def bull(i, day="2027年1月2日(土)", name="新春華牛大闘牛大会"):
    return dict(id=str(i), title=day + name, url=f"https://togyu.ti-da.net/e{i}.html",
                summary=f"{name} 日時：{day} 場所：うるま市石川多目的ドーム",
                sourceId=v.BLOG, fingerprint="same", duplicateOf="old", status="duplicate",
                contentCheck={"status": "checked"}, eventStartsAt="2027-01-02")


def rebuild(*candidates):
    return v.rebuild_bulls({"candidates": candidates}, NOW.date())


class BullTest(unittest.TestCase):
    def test_old_cluster(self):
        a, b, c = rebuild(bull(1), bull(2, name=" 新春華牛大闘牛大会"),
                          bull(3, "2027年1月3日(日)"))
        self.assertEqual([a["status"], b["status"], c["status"]], ["collected", "duplicate", "collected"])
        self.assertEqual(b["duplicateOf"], a["id"])
        self.assertEqual(a["relatedUrls"], [b["url"]])
        self.assertNotEqual(a["fingerprint"], c["fingerprint"])

    def test_two_names(self):
        a, b = rebuild(bull(1), bull(2, name="新春スペシャルマッチ大闘牛大会"))
        self.assertEqual([a["status"], b["status"]], ["collected", "collected"])

    def test_unrelated_cancellation(self):
        post = dict(bull(1), title="元日の大会開催見送り", summary="今帰仁闘牛場 別の日時：2027年1月2日")
        a, b = rebuild(post, bull(2))
        self.assertEqual(a["status"], "rejected")
        self.assertIsNone(a["eventStartsAt"])
        self.assertEqual(b["status"], "collected")

    def test_mixed_or_uncertain(self):
        post = bull(1)
        for change in (dict(summary=post["summary"] + " 中止"), dict(summary=post["summary"] + " 日時:2027年1月3日"),
                       dict(summary=post["summary"].replace("石川多目的ドーム", "別会場")),
                       dict(title="202611月29日 沖縄闘牛大会"), dict(contentCheck={"status": "failed"}),
                       dict(summary=post["summary"].replace("2日", "3日"))):
            with self.subTest(change=change):
                self.assertEqual(rebuild(dict(post, **change))[0]["status"], "review")

    def test_same_tour_link(self):
        def tour(i, date):
            return dict(bull(i), sourceId=v.TOUR, url=v.URLS[8],
                        title=f"石川多目的ドーム 観光闘牛の開催日程（次回{date}）", summary="開催予定：" + date)
        a, b = rebuild(tour(1, "2026年11月14日"), tour(2, "2026年12月27日"))
        self.assertEqual([a["status"], b["status"]], ["expired", "collected"])


def article(number, title, body):
    row = dict(sourceId=f"IS-{number:02d}", title=title, previous="review", url="https://example.org")
    doc = f.page(('<main><div id="tmp_contents">' + body + '</div></main>').encode())
    return row, f.extract(doc, row)


class CheckTest(unittest.TestCase):
    def test_year_end(self):
        row, facts = article(1, "年末年始のごみ収集", "家庭ごみの収集 令和8年12月31日(木) 令和9年1月4日(月) "
                             "石川地域 令和8年12月28日(月) 令和9年1月4日(月)")
        self.assertEqual(v.assess(row, facts, NOW)[0], "candidate")
        self.assertEqual(row["serviceDates"]["ishikawaNightSoil"][0], "2026-12-28")
        self.assertEqual(row["expiresOn"], "2027-01-04")
        facts["ishikawa"][1] = "令和9年1月5日"
        self.assertEqual(v.assess(row, facts, NOW)[0], "review")

    def test_ticket(self):
        row, facts = article(6, "チケット", "販売開始 2026年12月26日(土) 12:00 ご利用期間 "
                             "2026年12月27日(日)〜2027年1月31日(日) 前日の23:59")
        self.assertEqual(v.assess(row, facts, NOW)[0], "candidate")
        self.assertEqual((row["saleStartsAt"], row["eventStartsAt"]), ("2026-12-26 12:00", "2026-12-27"))
        self.assertEqual(v.assess(row, dict(facts, flags=["中止"]), NOW)[0], "review")

    def test_rss_only(self):
        data = "<rss><item><link>https://example.org</link><description>学校行事 個人の連絡先</description></item></rss>"
        row = dict(sourceId="IS-49", title="体育祭", url="https://example.org", id="1")
        facts = f.school_feed(data.encode(), [row])["1"]
        self.assertEqual(v.assess(row, facts, NOW)[0], "limited")
        self.assertNotIn("連絡先", str(facts))

    def test_hall_image(self):
        row, facts = article(22, "受付再開", "<h3>受付再開</h3><p>石川会館</p><h3>別行事</h3>中止")
        self.assertEqual(facts["flags"], ["再開"])
        facts.update(updatedAt="2026-12-16")
        proof = dict(url=row["url"], updatedAt="2026-12-16", reopened="2026-05-01")
        self.assertEqual(v.assess(row, facts, NOW)[0], "review")
        self.assertEqual(v.assess(row, facts, NOW, proof)[0], "expired")
        facts.update(updatedAt="2026-12-25")
        self.assertEqual(v.assess(row, facts, NOW, proof)[0], "review")

    def test_safety(self):
        row, facts = article(4, "利用について", '<div class="sub-single__main">危険</div>')
        row["previous"] = "skipped"
        self.assertEqual(v.assess(row, facts, NOW)[0], "review")

    def test_library_fiscal_year(self):
        row = dict(sourceId="IS-20", title="令和8年度講座")
        facts = dict(scope="section", dates=["1月4日(月)"])
        self.assertEqual(v.assess(row, facts, NOW)[0], "review")
        self.assertEqual(v.assess(row, facts, NOW.replace(year=2027))[0], "expired")

    def test_campaign(self):
        row, facts = article(1, "血圧測定キャンペーン", "キャンペーン期間 令和8年12月1日〜令和9年2月28日 "
                             "測定場所 住所:うるま市石川")
        row["previous"] = "skipped"
        self.assertEqual(v.assess(row, facts, NOW)[0], "candidate")
        self.assertEqual(v.assess(row, dict(facts, scope="page"), NOW)[0], "limited")
        self.assertNotEqual(v.assess(row, dict(facts, local=[]), NOW)[0], "candidate")
        self.assertEqual(v.assess(row, facts, NOW.replace(year=2027))[0], "expired")

    def test_distributor_is_not_venue(self):
        row, facts = article(1, "公演", "整理券配布場所 石川地区公民館")
        self.assertEqual(v.assess(row, facts, NOW)[0], "excluded")


if __name__ == "__main__":
    unittest.main()
