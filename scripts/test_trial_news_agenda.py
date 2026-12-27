"""入力の欠落・時刻の矛盾・保留・期限切れを確認する試験。"""
from copy import deepcopy
from datetime import datetime, timedelta
import unittest

import trial_news_agenda as ag

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=ag.JST)
CHECKED = NOW - timedelta(minutes=5)


def candidate(group, days=1):
    return dict(title="試験用の催し", venue="石川図書館",
                checkedAt=CHECKED.isoformat(), autoPublish=False,
                startsAt=(NOW + timedelta(days=days)).isoformat(), page=1, status="review",
                url="https://" + ag.HOSTS[group] + "/sample",
                checks=dict(title=True, time=True, date=True, weekday=True))


def inputs():
    reports = {k: dict(items=[], checkedAt=CHECKED.isoformat(), autoPublish=False) for k in ag.FILES}
    reports["library"] = [candidate("library")]
    return reports


class AgendaTest(unittest.TestCase):
    def test_same_and_different_dates(self):
        reports = inputs()
        reports["notices"]["items"] = [dict(candidate("notices"), url="https://www.city.uruma.lg.jp/a.html"),
                                       candidate("notices", 2)]
        saved = deepcopy(reports)
        result = ag.merge(reports, NOW)
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(result["items"][0]["relatedUrls"], ["https://www.city.uruma.lg.jp/a.html"])
        self.assertEqual(reports, saved)
        self.assertFalse(result["autoPublish"])

    def test_time_conflict(self):
        data = inputs()
        data["notices"]["items"] = [candidate("notices", 1.05)]
        result = ag.merge(data, NOW)
        self.assertFalse(result["complete"])
        self.assertEqual(result["items"], [])

    def test_stale_results(self):
        for now in [CHECKED - timedelta(seconds=5), CHECKED + timedelta(hours=25)]:
            report = ag.merge(inputs(), now)
            self.assertFalse(report["complete"])
            self.assertFalse(report["items"])

    def test_unauthorized_url_and_publish_flag(self):
        for kwargs in [dict(url="https://example.org/"), dict(autoPublish=True),
                       dict(checks={}), dict(title="催しの中止"), dict(endsAt=NOW.isoformat())]:
            data = inputs()
            data["library"][0].update(kwargs)
            result = ag.merge(data, NOW)
            self.assertFalse(result["complete"])
            self.assertFalse(result["items"])

    def test_no_hit_vs_unavailable(self):
        data = inputs()
        self.assertTrue(ag.merge(data, NOW)["complete"])
        for missing in [None, dict(autoPublish=False, checkedAt=CHECKED.isoformat(), items=[], issues=[dict(failed=True)])]:
            data["media"] = missing
            merged = ag.merge(data, NOW)
            self.assertFalse(merged["complete"])
            self.assertEqual(merged["issues"][0]["group"], "media")
            self.assertEqual(len(merged["items"]), 1)

    def test_next_calendar(self):
        data = inputs()
        data["calendar"]["items"] = [dict(candidate("calendar", d), title="観光闘牛", venue="石川多目的ドーム")
                                       for d in (9, 4, 0)]
        first = ag.merge(data, NOW - timedelta(seconds=1))
        second = ag.merge(data, NOW)
        self.assertEqual(first["items"][0]["startsAt"], "2026-12-27T10:00+09:00")
        self.assertEqual(second["items"][-1]["startsAt"], "2026-12-31T10:00+09:00")
        self.assertEqual(len(second["items"]), 2)

    def test_regular_calendar_date_held_without_evidence(self):
        record = inputs()
        record["library"] = [dict(status="review", tableDate="2027-01-01", autoPublish=False)]
        r = ag.merge(record, NOW)
        self.assertEqual(r["counts"]["library"]["pending"], 1)
        self.assertFalse(r["items"])

    def test_both_timestamp_fields_must_agree(self):
        for wrong in [dict(eventStartsAt="2026-12-28T11:00+09:00"),
                      dict(eventEndsAt="2026-12-28T12:00+09:00", endsAt="2026-12-28T11:00+09:00")]:
            data = inputs()
            data["library"][0].update(wrong)
            self.assertFalse(ag.merge(data, NOW)["complete"])
        data = inputs()
        data["library"][0]["eventStartsAt"] = "2026-12-28T01:00Z"
        self.assertTrue(ag.merge(data, NOW)["complete"])

    def test_calendar_source_is_preserved_and_checked(self):
        data = inputs()
        city = "https://www.city.uruma.lg.jp/link"
        data["calendar"].update(relatedUrls=[city], items=[dict(candidate("calendar", 2), relatedUrls=[city])])
        result = ag.merge(data, NOW)
        self.assertEqual(result["items"][-1]["relatedUrls"], [city])
        data["calendar"]["relatedUrls"] = ["https://example.org/"]
        self.assertFalse(ag.merge(data, NOW)["complete"])

    def test_first_calendar_conflict_is_not_hidden(self):
        data = inputs()
        data["calendar"]["items"] = [candidate("calendar", d) for d in (4, 4.05, 8)]
        result = ag.merge(data, NOW)
        self.assertFalse(result["complete"])
        self.assertEqual([row["group"] for row in result["items"]], ["library"])

    def test_missing_offset(self):
        with self.assertRaises(ValueError):
            ag.parse_time("2027-01-01T10:30")


if __name__ == "__main__":
    unittest.main()
