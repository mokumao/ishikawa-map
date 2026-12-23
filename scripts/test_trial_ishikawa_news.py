"""通信不要の石川ニュース収集試験。"""
from datetime import date, datetime
import json
import unittest

import trial_ishikawa_news as trial


NOW = datetime(2026, 12, 23, 10, tzinfo=trial.JST)


def fixture(pages):
    def read(url):
        if url not in pages:
            raise OSError("試験用の取得失敗")
        return pages[url].encode()
    return trial.collect(read, NOW)


class PeriodTest(unittest.TestCase):
    def test_era_and_date_of_birth(self):
        day = date(2027, 1, 10)
        self.assertEqual(trial.period("日時：令和９年１月１０日（日）対象 2008年1月1日", single=True),
                         (day, day, None))

    def test_inconsistent_year(self):
        self.assertEqual(trial.period("令和8年12月28日（月曜日）～令和8年1月5日（火曜日）"),
                         (date(2026, 12, 28), None, "終了日が開始日より前"))

    def test_omitted_year(self):
        self.assertEqual(trial.period("【年末年始のお休み】12月28日(月)～1月4日(月)", year=2026),
                         (date(2026, 12, 28), date(2027, 1, 4), None))

    def test_no_end_date(self):
        self.assertEqual(trial.period("展示期間 2027年1月9日（土）～開花終了まで"),
                         (date(2027, 1, 9), None, "終了日が不明"))

    def test_wrong_weekday(self):
        self.assertEqual(trial.period("開催日 2027年1月10日(月)", single=True)[2], "曜日が不一致")

    def test_fiscal_year(self):
        self.assertEqual(trial.period("日時：7/25(土)・7/26(日) 時間/別紙", fiscal=2026),
                         (date(2026, 7, 25), date(2026, 7, 26), None))
        self.assertEqual(trial.period("日時：1/10(日)/10:00～12:00", fiscal=2026, single=True)[0],
                         date(2027, 1, 10))


class CollectorTest(unittest.TestCase):
    def test_place(self):
        for body in ("石川県", "うるま市 石川さん", "石川警察署", "石川県の石川公園"):
            self.assertFalse(trial.evidence(0, body))
        self.assertTrue(trial.evidence(0, "会場 うるま市石川会館"))

    def test_body_only_and_rss(self):
        url = "https://www.city.uruma.lg.jp/article"
        pages = {
            trial.URLS[0]: '<p class="news_item_ttl"><a href="/article">はたちの集い</a></p>',
            trial.FEEDS[0]: f'<rss><item><title>はたちの集い</title><link>{url}</link></item></rss>',
            url: '<div id="tmp_contents">日時 令和9年1月10日(日) 場所 石川会館 本文保存禁止</div>',
        }
        result = fixture(pages)
        first, second = result["items"]
        self.assertEqual(first["eventStartsAt"], "2027-01-10")
        self.assertEqual(first["localEvidence"], ["石川会館"])
        self.assertEqual(first["status"], "review")
        self.assertEqual(second["duplicateOf"], first["id"])
        self.assertNotIn("本文保存禁止", json.dumps(result, ensure_ascii=False))
        self.assertEqual(first["id"], fixture(pages)["items"][0]["id"])

    def test_two_events_same_venue(self):
        events = "".join(f"<h5>催し{n}</h5><p>日時：12/23(水)</p><p>場所：石川公園</p>" for n in (1, 2))
        rows = fixture({trial.URLS[9]: f'<div id="tmp_contents"><p>令和8年度</p>{events}</div>'})["items"]
        self.assertEqual([r["status"] for r in rows], ["review", "review"])
        self.assertNotEqual(rows[0]["id"], rows[1]["id"])
        self.assertEqual(rows[0]["expiresAt"], "2026-12-23T23:59:59+09:00")

    def test_schedule_and_unrelated_cancellation(self):
        result = fixture({
            trial.URLS[8]: '<dl class="togyu"><dt>日程</dt><dd>2026年10月17日 / 12月27日 2027年2月20日</dd>'
                           '<dt>特別開催</dt><dd>2027年1月23日 / 1月24日</dd><dt>会場</dt><dd>石川多目的ドーム</dd></dl>',
            trial.URLS[4]: '<a class="c-card01" href="/other"><h3>元日の観光闘牛見送り</h3></a>',
            "https://uruma-ru.jp/other": '<main><div class="l-wrapper narrow">石川多目的ドーム ' + trial.URLS[8] + '</div></main>',
        })
        other, row = result["items"]
        self.assertEqual(other["status"], "review")
        self.assertEqual(row["remainingDates"], ["2026-12-27", "2027-01-23", "2027-01-24", "2027-02-20"])
        self.assertEqual(row["eventEndsAt"], "2026-12-27")
        self.assertFalse(row["relatedUrls"])

    def test_disallowed_host_and_no_results(self):
        url = trial.URLS[0]
        self.assertFalse(trial.same_site(url, "https://www.city.uruma.lg.jp.example.com/"))
        self.assertFalse(trial.same_site(url, "http://www.city.uruma.lg.jp/"))
        self.assertIn("抽出0件", fixture({url: "<main>新しい構造</main>"})["errors"][0][2])

    def test_expired(self):
        result = fixture({trial.URLS[9]: '<div id="tmp_contents"><p>令和8年度</p><h5>催し</h5>'
                                        '<p>日時：12/22(火)</p><p>場所：石川会館</p></div>'})
        self.assertEqual(result["items"][0]["status"], "expired")

    def test_report_and_conditional_cancellation(self):
        result = fixture({
            trial.URLS[2]: '<a class="c-newsCard-wapper" href="/winter">冬のイベント</a>',
            "https://www.bios-hill.co.jp/winter":
                '<meta property="article:published_time" content="2026-12-01T03:00:00+00:00">'
                '<main>開催期間 2026年12月12日(土)～2027年1月11日(月) 中止する場合があります。</main>',
        })
        self.assertEqual(result["items"][0]["status"], "collected")
        self.assertIn("両方を取得した候補は1件", trial.report(result))


if __name__ == "__main__":
    unittest.main()
