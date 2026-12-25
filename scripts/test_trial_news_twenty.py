"""追加10情報源と既存候補の再照合。通信不要。"""
from datetime import datetime
from unittest import TestCase, main

import trial_news_twenty as w


NOW = datetime(2026, 12, 26, tzinfo=w.t.JST)
EXHIBIT = ("会場 うるま市立石川歴史民俗資料館 企画展示室 開催期間・開館時間 "
           "令和８年11月3日(火)～令和９年２月28日(日) 午前9時～午後5時 休館日 月曜")
SITE = "開催期間 2026年10月31日(土)〜2027年1月4日(月) 主催 沖縄県うるま市"
CAMP = "要予約 会場 石川多目的広場周辺 開催日 10/31〜1/4"
PARENT = dict(url=w.SOURCES[11][1], period=["2026-10-31", "2027-01-04"])


def page(body):
    return w.t.page(f'<div id="tmp_contents">{body}</div>'.encode())


def one(i, body, seen=None, rows=None):
    rows = [] if rows is None else rows
    errors = []
    w.extra(i, lambda _: body.encode(), NOW, rows, seen or {}, errors)
    return rows, errors


def new(title="まちなかキャンプ"):
    return dict(title=title, publishedAt=None, relatedUrls=[])


class TrialTwenty(TestCase):
    def test_meeting_and_distribution(self):
        row = new("令和9年新春交歓会")
        body = "新春交歓会 日時 2027年1月8日(金曜日)16時00分 開催場所 うるま市石川体育館(受付) 費用 2,000円"
        w.classify_city(row, page(body), NOW)
        self.assertEqual(row["status"], "collected")
        self.assertIn("2,000円", row["note"])
        for other in (body + " 延期", body.replace("開催場所", "配布場所"), body.replace("石川体育館", "石川体育館前")):
            row = new("新春交歓会")
            w.classify_city(row, page(other), NOW)
            self.assertNotEqual(row["status"], "collected")

    def test_community_captions_are_not_courses(self):
        body = '<div id="tmp_contents"><h3>講座の様子はこちら</h3><h3>石川自然講座（講座終了）</h3></div>'
        rows, _ = one(62, body)
        self.assertEqual([r["status"] for r in rows], ["expired"])

    def test_exhibition(self):
        row = new("企画展 伊波メンサー")
        w.classify_city(row, page(EXHIBIT), NOW)
        self.assertEqual(row["status"], "collected")
        self.assertEqual(row["expiresAt"], "2027-02-28T17:00:00+09:00")
        self.assertIn("休館日", row["note"])
        w.classify_city(row, page(EXHIBIT), NOW.replace(year=2027, month=2, day=28, hour=17))
        self.assertEqual(row["status"], "expired")

    def test_cancellation_and_contact(self):
        for body in [EXHIBIT + " 開催中止", "お問い合わせ先 " + EXHIBIT, EXHIBIT.replace("会場", "別会場の案内")]:
            row = new("企画展 伊波メンサー")
            w.classify_city(row, page(body), NOW)
            self.assertNotEqual(row["status"], "collected")

    def test_class_separate(self):
        row = new("体験講座 伊波メンサー")
        w.classify_city(row, page("石川歴史民俗資料館 受付終了 開催日時 令和8年12月12日（土曜日）"), NOW)
        self.assertEqual(row["status"], "expired")

    def test_camp_conditions(self):
        row = new()
        w.classify_base(row, SITE, CAMP, PARENT, NOW)
        self.assertEqual(row["eventEndsAt"], "2027-01-04")
        self.assertEqual(row["status"], "collected")
        for detail, parent in [(CAMP, None), (CAMP, dict(PARENT, hasChange=True)),
                               (CAMP.replace("1/4", "1/2"), PARENT), (CAMP + " 中止", PARENT),
                               ("会場 石川体育館会議室 開催日時 曜日限定", PARENT)]:
            row = new()
            w.classify_base(row, SITE, detail, parent, NOW)
            self.assertEqual(row["status"], "review")

    def test_period(self):
        for last in ("2027年1月4日(火)", "2026年1月4日(日)", "2027年2月30日"):
            with self.assertRaises(ValueError):
                w.period_in("開催期間 2026年10月31日(土)〜" + last, "開催期間")

    def test_matching_articles(self):
        src = '<div id="tmp_contents"><table><tr><td>2026年12月9日</td><td><a href="/item">芝居 石川</a></td></tr></table></div>'
        rows, _ = one(13, src, {"https://www.city.uruma.lg.jp/item": dict(id="previous")})
        self.assertEqual(rows[0]["duplicateOf"], "previous")

    def test_library(self):
        body = ('<div id="tmp_contents"><h2>中央図書館</h2><h3>講座</h3><table><tr><td>中央</td></tr></table>'
                '<h2>石川図書館</h2><h3>ウチナーグチ芝居</h3><table><tr><td>令和9年1月16日(土) 石川図書館</td></tr></table></div>')
        old = dict(id="prior", status="collected", localEvidence=["石川図書館"], title="冬のウチナーグチ芝居",
                   eventStartsAt="2027-01-16", relatedUrls=[])
        rows, errors = one(20, body, rows=[old])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["duplicateOf"], "prior")
        self.assertFalse(errors)

    def test_school_agenda_is_not_public_event(self):
        rss = '<rss><channel><item><title>1月 行事計画</title><link>https://ishikawa-h-hs.note.jp/n/1</link></item></channel></rss>'
        rows, _ = one(49, rss)
        self.assertEqual(rows[0]["status"], "skipped")

    def test_failure_not_empty_news(self):
        def broken(url):
            raise OSError("試験用の失敗")
        result = w.compare(broken, NOW)
        self.assertEqual(len(result["additionalSources"]), 10)
        self.assertTrue(all(s["errors"] for s in result["additionalSources"]))

    def test_bull_events_not_merged_with_cancellation(self):
        articles = []
        for n, (label, name) in enumerate([("1月2日", "新春大会"), ("1月2日", "新春大会"),
                                           ("1月3日", "新春大会"), ("元日", "開催見送り")]):
            articles.append(dict(sourceId="togyu-okinawa-blog", url=f"https://togyu.ti-da.net/e{n}.html",
                                 title=f"2027年{label} {name}", contentCheck={"status": "checked"},
                                 summary="今帰仁闘牛場 石川ドーム" if n == 3 else
                                 f"{name} 日時:2027年{label} 場所:石川多目的ドーム"))
        result = w.audit_bulls(dict(candidates=articles, updated="test"), NOW.date())
        self.assertEqual([x["day"] for x in result["events"]], ["2027-01-02", "2027-01-03"])
        self.assertEqual(len(result["excluded"]), 1)
        self.assertEqual(len(result["events"][0]["relatedUrls"]), 1)


if __name__ == "__main__":
    main()
