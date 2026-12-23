"""非公開の掲載条件比較。通信不要。"""
from datetime import datetime
import unittest

import trial_ishikawa_news as trial
import trial_news_policy as policy


NOW = datetime(2026, 12, 24, 0, 10, tzinfo=trial.JST)
EVENT = "はたちの集い 日時 令和9年1月10日(日) 開式14時 場所 うるま市石川会館"
SCHEDULE = ('<main>観光闘牛<dl class="togyu"><dt>日程</dt><dd>2026年 12月27日(日) 2027年 2月20日(土)</dd>'
            '<dt>特別開催</dt><dd>2027年1月23日(土) / 1月24日(日) 開始 14:00〜15:50</dd>'
            '<dt>会場</dt><dd>石川多目的ドーム</dd></dl></main>')


def example(body=EVENT, schedule=None, now=NOW, title="はたちの集い"):
    url = "https://www.city.uruma.lg.jp/event"
    pages = {trial.URLS[0]: f'<p class="news_item_ttl"><a href="/event">{title}</a></p>',
             url: f'<p id="tmp_update">更新日：2026年12月18日</p><div id="tmp_contents">{body}</div>'}
    if schedule:
        pages[trial.URLS[8]] = schedule
    seen = set()

    def read(link):
        if link not in pages:
            raise OSError("対象外の試験ページ")
        if link in seen:
            raise AssertionError("比較中の二重取得")
        seen.add(link)
        return pages[link].encode()

    return policy.compare(read, now)


class TestPolicy(unittest.TestCase):
    def test_single_official_event(self):
        result = example()
        row = result["items"][0]
        self.assertEqual(row["before"], "review")
        self.assertEqual(row["status"], "collected")
        self.assertIsNone(row["publishedAt"])
        self.assertEqual(row["venue"], "石川会館")
        self.assertEqual(row["updatedAt"], "2026-12-18")
        self.assertEqual(result["after"]["collected"], 1)
        self.assertIn("初回公開日時は不明", policy.report(result))

    def test_library(self):
        row = example("芝居 日時:令和9年1月16日(土) 午後2時30分~(約30分) 場所:石川図書館 出演:劇団",
                      title="芝居のお知らせ（石川図書館）")["items"][0]
        self.assertEqual(row["venue"], "石川図書館")
        self.assertEqual(row["eventEndsAt"], "2027-01-16")

    def test_false_venue_and_changed_event(self):
        for body in (EVENT.replace("場所 うるま市石川会館", "会場 中央図書館 問合せ 石川会館"),
                     EVENT.replace("日(日)", "日(月)"), EVENT + " 中止", EVENT + " 延期",
                     EVENT + " 通行止め", EVENT + " 開催未定", EVENT + " 日時 令和9年2月2日"):
            with self.subTest(body=body):
                self.assertNotEqual(example(body)["items"][0]["status"], "collected")

    def test_life_and_safety_information(self):
        for title in ("ごみ収集", "芝居の駐車場について", "芝居の交通規制", "芝居の安全情報", "休館"):
            with self.subTest(title=title):
                self.assertNotEqual(example(title=title)["items"][0]["status"], "collected")

    def test_other_city_event_requires_end_time(self):
        body = "工作教室 日時 2027年1月16日(土) 10:00~12:00 場所 石川図書館"
        title = "工作教室(石川図書館)"
        row = example(body, title=title)["items"][0]
        self.assertEqual(row["status"], "collected")
        self.assertEqual(row["expiresAt"], "2027-01-16T12:00:00+09:00")
        for wrong in (body.replace("~12:00", ""), body.replace("工作教室", "防災工作教室"),
                      body.replace("場所", "問い合わせ場所")):
            self.assertEqual(example(wrong, title=title)["items"][0]["status"], "review")

    def test_show_rollover(self):
        for hour, minute, date in ((15, 49, "2027-01-23"), (15, 50, "2027-01-24")):
            now = datetime(2027, 1, 23, hour, minute, tzinfo=trial.JST)
            row = example(schedule=SCHEDULE, now=now)["items"][-1]
            self.assertEqual(row["status"], "collected")
            self.assertEqual(row["eventStartsAt"], date)
            self.assertTrue(row["expiresAt"].endswith("15:50:00+09:00"))
            self.assertEqual(row["remainingDates"][-1], "2027-02-20")

    def test_conflicting_schedule_or_cancellation(self):
        for content in (SCHEDULE.replace("27日(日)", "27日(土)"), SCHEDULE + "開催中止",
                        SCHEDULE.replace("石川多目的ドーム", "別会場")):
            result = example(schedule=content)
            self.assertFalse(any(row["sourceId"] == "IS-09" and row["status"] == "collected"
                                 for row in result["items"]))

    def test_past_events(self):
        now = datetime(2027, 2, 21, tzinfo=trial.JST)
        result = example(schedule=SCHEDULE, now=now)
        self.assertEqual(result["after"], {"expired": 2})


if __name__ == "__main__":
    unittest.main()
