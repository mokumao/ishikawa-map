"""保留分の再判定用。ネットワークは使わない。"""
import unittest
from datetime import date, datetime

import recheck_trial_news as review
import trial_ishikawa_news as trial


NOW = datetime(2026, 12, 23, 23, 30, tzinfo=trial.JST)


def item(i, title, body, now=NOW):
    old = dict(title=title, sourceId=f"IS-{i+1:02}", url=trial.URLS[i], status="review",
               publishedAt=None, localEvidence=[], relatedUrls=[], reviewReasons=["以前の保留理由"])
    return review.recheck(old, trial.page(body.encode()), now)


class RecheckTest(unittest.TestCase):
    def test_unknown_publication_date(self):
        row = item(0, "はたちの集い", '<p id="tmp_update">更新日：2026年12月18日</p>'
                   '<div id="tmp_contents">日時 令和9年1月10日(日) 場所 石川会館</div>')
        self.assertEqual(row["group"], "dated")
        self.assertEqual(row["status"], "review")
        self.assertEqual(row["updatedAt"], "2026-12-18")
        self.assertIsNone(row["publishedAt"])

    def test_dates(self):
        row = item(0, "巡業の駐車場", '<div id="tmp_contents">巡業開催日 2026/12/19(土) 12:00会場 '
                   '2026/12/20(日) 9:00会場 ■会場 石川多目的ドーム</div>')
        self.assertEqual(row["group"], "expired")
        self.assertEqual(row["eventEndsAt"], "2026-12-20")
        self.assertEqual(review.slash_dates("巡業開催日 2026/12/19(土) ほか翌月も開催 ■会場"), [])
        with self.assertRaises(ValueError):
            review.slash_dates("巡業開催日 2026/12/19(月) ■会場")

    def test_closure_month(self):
        row = {"title": "11月の休所日について", "publishedAt": "2026-10-31"}
        body = "【休所日】11月2日(月)・9日(月)・30日(月)"
        self.assertTrue(review.month_over(row, body, NOW.date()))
        self.assertFalse(review.month_over(row, body, date(2026, 11, 30)))
        self.assertFalse(review.month_over(row, body + " 12月末も休所", NOW.date()))

    def test_conflicting_dates(self):
        row = item(1, "図書館の休館", '<div id="tmp_contents">令和8年12月28日(月)～令和8年1月5日(火)</div>')
        self.assertEqual(row["group"], "conflict")
        self.assertIsNone(row["eventEndsAt"])

    def test_safety(self):
        row = item(6, "石川野球場 利用休止", '<div class="content">危険のため当面の間休止</div>')
        self.assertEqual(row["group"], "safety")

    def test_weather(self):
        body = ('<meta property="article:published_time" content="2026-11-01T12:00:00+09:00">'
                '<main>開催日 2026年12月29日(火) 19:00~20:30 悪天候時は開催を中止し、事前にご連絡いたします。')
        row = item(2, "星あそび", body + "</main>")
        self.assertEqual(row["group"], "candidate")
        self.assertEqual(row["expiresAt"], "2026-12-29T20:30:00+09:00")
        for change in ("中止が決定しました", "延期", "開催しません", "振替開催"):
            self.assertEqual(item(2, "星あそび", body + change + "</main>")["group"], "safety")
        after = NOW.replace(day=29, hour=20, minute=30)
        self.assertEqual(item(2, "星あそび", body + "</main>", after)["group"], "expired")

    def test_index(self):
        row = dict(title="芝居「冬の物語」", localEvidence=["石川図書館"], eventStartsAt="2027-01-16")
        body = ('<div id="tmp_contents"><h2>石川図書館</h2><h3>芝居「冬の物語」</h3>'
                '<table><tr><td>令和9年1月16日(土) 石川図書館</td></tr></table></div>')
        self.assertEqual(review.confirm_library(trial.page(body.encode()), [row]), [row])
        for wrong in (body.replace("16日(土)", "17日(日)"), body.replace("石川", "中央", 1)):
            self.assertFalse(review.confirm_library(trial.page(wrong.encode()), [row]))

    def test_failure_is_separate(self):
        def unavailable(url):
            raise OSError("取得不可")
        old = dict(status="review", sourceId="IS-01", url=trial.URLS[0])
        result = review.run(dict(checkedAt="前回", items=[old, dict(status="expired")]), unavailable, NOW)
        self.assertEqual(result["totals"], {"failed": 1})
        self.assertNotIn("group", old)


if __name__ == "__main__":
    unittest.main()
