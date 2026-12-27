"""地域報道の原典照合に関する非公開試験。"""
from datetime import datetime
import unittest

import trial_news_media as media

TITLE = "【うるま市】石川体育館で2027年1月31日にマルシェを開催"
URL = media.HOME + "2026/12/26/sample/"
POSTED = "2026-12-26T14:15:00+09:00"
NOW = datetime(2026, 12, 27, tzinfo=media.site.JST)
BODY = "2027年1月31日(日)、うるま市石川体育館で「テスト行事」が開催されます。時間は11時から15時30分までです。"


def run(body=BODY, url=URL, posted=POSTED, now=NOW):
    rows = [dict(title=TITLE + media.SUFFIX, publishedAt=posted, status=status, id=str(i), sourceId=str(i))
            for i, status in enumerate(["review", "duplicate", "duplicate", "duplicate"])]
    index = f"<a href='{url}'><h1>{TITLE}</h1></a>"
    article = (f"<meta property='og:url' content='{URL}'><article><h1>{TITLE}</h1>"
               f"<time class='published' datetime='2026-12-26 14:15'></time>"
               f"<div class='singleBox01'><p>{body}</p></div></article>")
    return media.collect(dict(candidates=rows), now, {media.HOME: index.encode(), URL: article.encode()}.__getitem__)


class MediaTest(unittest.TestCase):
    def test_paths_fold(self):
        result = run()
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertEqual(item["paths"], 4)
        self.assertEqual(item["eventStartsAt"], "2027-01-31T11:00+09:00")
        self.assertEqual(item["eventEndsAt"], "2027-01-31T15:30+09:00")
        self.assertEqual(item["status"], "review")
        self.assertFalse(item["autoPublish"])

    def test_mismatch(self):
        for body in [BODY.replace("体育館", "会館"), BODY.replace("11時", "17時"),
                     BODY.replace("日)", "月)"), BODY + " 中止", BODY.replace("31日", "30日")]:
            self.assertFalse(run(body)["items"])
        self.assertFalse(run(posted=POSTED.replace("14:15", "15:15"))["items"])

    def test_foreign_site(self):
        with self.assertRaises(ValueError):
            run(url="https://example.org/2026/12/26/sample/")

    def test_expiry(self):
        result = run(now=datetime(2027, 1, 31, 15, 30, tzinfo=media.site.JST))
        self.assertEqual(result["items"][0]["status"], "expired")


if __name__ == "__main__":
    unittest.main()
