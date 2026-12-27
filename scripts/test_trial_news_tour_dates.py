"""観光闘牛の時間と非公開の比較試験。"""
from copy import deepcopy
from datetime import datetime, timedelta
import unittest

import trial_news_bull_impact as impact
import trial_news_tour_dates as tour

NOW = datetime(2026, 12, 27, 9, 56, tzinfo=tour.site.JST)
BLOCK = """<dl class="togyu">
<dt>日程</dt><dd><span>2026年 12月27日(日) 2027年 2月20日(土)</span>
<p>9:00 受付 / 9:30 開場</p><p>10:00 プログラム開始</p><p>10:25~11:00 2試合</p></dd>
<dt>1月23日・24日 特別開催</dt><dd><span>2027年 1月23日(土) / 1月24日(日)</span>
<p>13:00 受付 開始 14:00~15:50</p></dd>
<dt>会場</dt><dd>うるま市石川多目的ドーム(闘牛場)</dd></dl>"""


def collect(html=BLOCK, now=NOW):
    return tour.collect({tour.CITY: f'<a href="{tour.URL}">公式</a>'.encode(),
                         tour.URL: html.encode()}.__getitem__, now)


class CalendarTest(unittest.TestCase):
    def test_ordinary(self):
        row = collect()["nextEvent"]
        self.assertEqual(row["eventStartsAt"], "2026-12-27T10:00+09:00")
        self.assertIsNone(row["eventEndsAt"])
        self.assertFalse(row["autoPublish"])

    def test_special(self):
        rows = collect(now=NOW.replace(hour=10, minute=0))
        self.assertEqual(rows["nextEvent"]["eventStartsAt"], "2027-01-23T14:00+09:00")
        self.assertEqual(rows["nextEvent"]["eventEndsAt"], "2027-01-23T15:50+09:00")
        self.assertEqual(rows["items"][2]["eventStartsAt"], "2027-01-24T14:00+09:00")

    def test_ended(self):
        self.assertIsNone(collect(now=NOW + timedelta(days=90))["nextEvent"])

    def test_uncertain(self):
        for html in [BLOCK.replace("石川多目的ドーム", "今帰仁闘牛場"),
                     BLOCK.replace("23日・24日", "22日・24日"), BLOCK + BLOCK, BLOCK + "日程変更",
                     BLOCK.replace("10:00 プログラム開始", "10:00 開場"),
                     BLOCK.replace("2027年", ""), BLOCK.replace("日(土)", "日(月)")]:
            with self.assertRaises(ValueError):
                collect(html)

    def test_no_city_link(self):
        with self.assertRaises(ValueError):
            tour.collect(lambda url: b"<a href='https://example.com/'>tour</a>", NOW)


class ImpactTest(unittest.TestCase):
    def setUp(self):
        self.snapshot = dict(updated=NOW.isoformat(), candidates=[
            dict(id="1", url="a", sourceId=impact.BLOG, status="published"),
            dict(id="2", url="b", sourceId=impact.BLOG, status="duplicate"),
            dict(id="3", url="c", sourceId=impact.BLOG, status="rejected", manualDecision="reject"),
            dict(id="4", url="d", sourceId="reader", status="published"),
        ])
        self.audit = dict(snapshotUpdated=NOW.isoformat(), checkedAt=NOW.isoformat(), items=[
            dict(id="2", url="b", venue=impact.VENUE, autoPublish=False, status="review",
                 eventStartsAt="2027-01-02T13:00+09:00", fingerprint="example")
        ])

    def test_preview_does_not_mutate(self):
        initial = deepcopy(self.snapshot)
        result = impact.compare(self.snapshot, self.audit, NOW)
        self.assertEqual(result["held"], ["1"])
        self.assertEqual(result["previewOnly"], ["2"])
        self.assertEqual(result["unchanged"], 2)
        self.assertEqual(self.snapshot, initial)
        self.assertFalse(result["autoPublish"])

    def test_wrong_run_or_link(self):
        with self.assertRaises(ValueError):
            impact.compare(self.snapshot, self.audit, NOW + timedelta(days=2))
        with self.assertRaises(ValueError):
            impact.compare(self.snapshot, dict(self.audit, snapshotUpdated="other"), NOW)
        self.audit["items"][0]["url"] = "d"
        with self.assertRaises(ValueError):
            impact.compare(self.snapshot, self.audit, NOW)


if __name__ == "__main__":
    unittest.main()
