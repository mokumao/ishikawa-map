"""日付のない記事や見送り告知を経由した誤統合の再発を防ぐ。"""
from copy import deepcopy
from itertools import permutations
import unittest

from test_trial_news_bull_audit import make, TITLE, BODY, DATED
import trial_news_regroup as regroup


class RegroupTest(unittest.TestCase):
    def setUp(self):
        replacement = "2027年1月3日（日）"
        other = make(3, TITLE.replace(DATED, replacement), BODY.replace(DATED, replacement))
        self.rows = [make(), make(2), other, make(4, "元日の開催見送り", "今帰仁闘牛場")]
        self.audit = dict(snapshotUpdated="x", items=[dict(
            id="2", eventStartsAt="2027-01-02T13:00+09:00", title="新春華牛大闘牛大会", venue=regroup.VENUE,
            status="review", autoPublish=False, url=make(2)["url"])])

    def test_no_bridge(self):
        originals = deepcopy(self.rows)
        groups = regroup.regroup(self.rows)
        self.assertEqual(sorted(len(x["articleIds"]) for x in groups), [1, 1, 2])
        self.assertEqual(self.rows, originals)
        for perm in permutations(self.rows):
            self.assertEqual(regroup.regroup(perm), groups)

    def test_manual_decision(self):
        self.rows[1]["manualDecision"] = "reject"
        self.assertEqual(len(regroup.regroup(self.rows)), 4)

    def test_bad_candidate_ids(self):
        with self.assertRaises(ValueError):
            regroup.regroup(self.rows + [self.rows[0]])

    def test_same_day_different_title_or_time(self):
        other = make(5, TITLE.replace("華牛", "特別"), BODY.replace("華牛", "特別"))
        later = make(6, summary=BODY.replace("13時", "15時"))
        self.assertEqual(len(regroup.regroup([self.rows[0], other, later])), 3)

    def test_approval_requires_matching_evidence(self):
        self.rows[2]["eventStartsAt"] = "2027-01-03"
        snapshot = dict(updated="x", candidates=self.rows)
        groups = regroup.assess(snapshot, self.audit)["conflicts"][0]["groups"]
        self.assertEqual([x["confirmedId"] for x in groups if x["confirmedId"]], ["2"])
        for field, wrong in [("eventStartsAt", "2027-01-02T10:00+09:00"), ("venue", "今帰仁闘牛場"),
                             ("title", "別大会"), ("url", "https://example.org/")]:
            changed = deepcopy(self.audit)
            changed["items"][0][field] = wrong
            result = regroup.assess(snapshot, changed)
            self.assertFalse(any(x["confirmedId"] for x in result["conflicts"][0]["groups"]))

    def test_calendar_never_in_blog(self):
        tour = dict(make(5), sourceId=regroup.TOUR, scheduleGroup="tourist-bullfighting-calendar",
                    url=regroup.URL)
        self.assertEqual(len(regroup.regroup([make(1), tour])), 2)


if __name__ == "__main__":
    unittest.main()
