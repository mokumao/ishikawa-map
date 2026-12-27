"""同日別件や関連リンクを取得済みの証拠にしないことを確認。"""
import unittest

from trial_news_day_compare import compare


class DayCompareTest(unittest.TestCase):
    def setUp(self):
        self.event = dict(startsAt="2027-01-02T13:00+09:00", title="新春闘牛", venue="石川多目的ドーム",
                          group="matches", status="review", autoPublish=False, url="https://example.org/demo")
        self.agenda = dict(asOf="2026-12-27T10:00+09:00", complete=True, issues=[], items=[self.event], autoPublish=False)
        self.row = dict(id="one", title="１月２日 新春 闘牛", eventStartsAt="2027-01-01T15:00Z",
                        url=self.event["url"], status="duplicate")
        self.snapshot = dict(candidates=[self.row], count=1, updated="2026-12-27T09:00+09:00")

    def check(self, expected):
        self.assertEqual(compare(self.snapshot, self.agenda)["summary"], {expected: 1})

    def test_related_link_to_separate_match(self):
        self.row.update(title="元日の開催見送り", url="https://example.org/new", relatedUrls=[self.event["url"]])
        self.check("referenceOnly")

    def test_same_date_different_event(self):
        self.row.update(title="別の大会", url="https://example.org/new")
        self.check("notIdentified")

    def test_timezone_and_different_date(self):
        self.check("duplicatesOnly")
        self.row.update(eventStartsAt="2027-01-01T14:59Z")
        self.check("referenceOnly")

    def test_multiple_references_to_one_event(self):
        self.snapshot.update(count=2, candidates=[self.row, dict(self.row, id="two", status="review")])
        self.check("review")
        self.snapshot["candidates"][1].update(id="one")
        with self.assertRaises(ValueError):
            compare(self.snapshot, self.agenda)

    def test_media_title_requires_venue(self):
        self.event.update(venue="石川体育館", title="マルシェ in うるま市石川体育館", group="media")
        self.row.update(title="石川体育館でマルシェ", status="review", url="https://example.org/new")
        self.check("review")
        self.row.update(title="市役所でマルシェ")
        self.check("notIdentified")

    def test_snapshot_error_kept_even_after_recheck(self):
        self.snapshot["sourceResults"] = [dict(id="blog", status="error"), dict(id="city", status="success")]
        report = compare(self.snapshot, self.agenda)
        self.assertEqual(report["sourceCounts"], {"success": 1, "error": 1})
        self.assertEqual(report["unconfirmedSources"], ["blog"])
        self.assertFalse(report["dailyTrialEligible"])

    def test_no_source_log_is_not_success(self):
        report = compare(self.snapshot, self.agenda)
        self.assertEqual(report["sourceCounts"], {})
        self.assertFalse(report["dailyTrialEligible"])

    def test_later_snapshot_or_incomplete_trial(self):
        for changes in [dict(asOf="2026-12-27T08:00+09:00"), dict(complete=False), dict(autoPublish=True)]:
            with self.assertRaises(ValueError):
                compare(self.snapshot, dict(self.agenda, **changes))


if __name__ == "__main__":
    unittest.main()
