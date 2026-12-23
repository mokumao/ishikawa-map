"""石川ニュースの単発・非公開試験。Python 3.10+ と lxml。公開処理とは接続しない。"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import urljoin, urlsplit, urldefrag
from urllib.request import build_opener, Request, HTTPRedirectHandler

from lxml import etree, html

JST = timezone(timedelta(hours=9))
NAMES = [
    "市役所 新着情報",
    "市立図書館 お知らせ",
    "ビオスの丘 イベント",
    "県立石川青少年の家",
    "うるま市観光物産協会",
    "CAVE OKINAWA お知らせ",
    "石川総合運動施設",
    "うるま市社会福祉協議会",
    "レキオツーリスト 観光闘牛",
    "市地域まちづくり応援事業"
]
URLS = [
    "https://www.city.uruma.lg.jp/shinchaku/index.html",
    "https://www.city.uruma.lg.jp/kosodatekyouiku/shakaikyouiku/toshokan/toshokanoshirase/index.html",
    "https://www.bios-hill.co.jp/event/",
    "https://www.unai-sc.net/",
    "https://uruma-ru.jp/blog/",
    "https://www.cave.okinawa/news/",
    "https://urumaishikawa-sf.com/",
    "https://www.uruma-shakyo.net/",
    "https://www.lequio-tourist.okinawa/travel_03.php",
    "https://www.city.uruma.lg.jp/1006001000/contents/p000091.html"
]
FEEDS = {0: "https://www.city.uruma.lg.jp/shinchaku/shinchaku.xml",
         7: "https://www.uruma-shakyo.net/feed/?post_type=info"}
LINKS = [
    "//p[@class='news_item_ttl']/a", "//*[@id='tmp_contents']//a",
    "//a[@class='c-newsCard-wapper']", "//a[@class='c-news__link']",
    "//a[@class='c-card01']", "//section[@class='itemList']/div/a",
    "//article[@class='homeNews']//dd/a", "//h4[@class='entryTitle']/a",
]
BODIES = [
    "//*[@id='tmp_contents']", "//*[@id='tmp_contents']", "//main",
    "//div[@class='sub-single__main']", "//main//div[@class='l-wrapper narrow'][last()]",
    "//main", "//div[@class='content']", "//div[contains(@class,'entry-content')]",
]
FACILITIES = {2: "ビオスの丘", 3: "石川青少年の家", 5: "CAVE OKINAWA", 6: "石川総合運動施設"}
LOCAL = re.compile(r"石川(?:多目的(?:ドーム|広場)|図書館|会館|体育館|公園|漁港|ハーリー|野球場|運動広場|"
                   r"運動場|プール|地域|地区|歴史民俗資料館|青少年の家|嘉手苅|東恩納|伊波)|うるま市石川(?!県|さん)")
PROBE = re.compile(r"石川|はたちの集い|ごみ収集|発表会|公共交通計画|合唱団|大相撲|獅子舞|観光闘牛|"
                   r"講座|講演|相談会|説明会|無料法律相談|通行止|交通規制|沖縄自動車道|ぐるっとバス|"
                   r"福祉まつり|福祉団体|地域共生|図書館の休館|行事案内|行事カレンダー|としょかんだより")
ALERT = re.compile(r"警報|台風|事故|犯罪|中止|延期|見送り|閉店|危険|制限|休止|災害|訃報|通行止")
LABELS = dict(collected="日程候補", review="要確認", expired="期限切れ", rejected="地域根拠なし",
              duplicate="重複", skipped="本文未調査", unavailable="取得失敗", index="一覧へのリンク")


def clean(value):
    return " ".join(unicodedata.normalize("NFKC", value).split())


def text(node):
    return clean(" ".join(node.itertext()))


def select(node, path):
    return " ".join(text(n) for n in node.xpath(path))


def same_site(base, url):
    target = urlsplit(url)
    return target.scheme == "https" and target.netloc == urlsplit(base).netloc


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Reader:
    def __init__(self):
        self.last = {}
        self.opener = build_opener(NoRedirect())

    def __call__(self, url):
        if not any(same_site(base, url) for base in URLS):
            raise ValueError("対象外のホスト")
        host = urlsplit(url).netloc
        time.sleep(max(0, self.last.get(host, 0) + 1.1 - time.monotonic()))
        self.last[host] = time.monotonic()
        req = Request(url, headers={"User-Agent": "IshikawaMapNewsTrial/1.0 (+https://github.com/mokumao/ishikawa-map)"})
        with self.opener.open(req, timeout=15) as res:
            data = res.read(2_000_001)
            if len(data) > 2_000_000:
                raise ValueError("サイズ上限超過")
            return data


def page(data):
    root = html.fromstring(data, parser=html.HTMLParser(encoding="utf-8", no_network=True))
    for node in root.xpath("//script|//style|//nav|//footer|//*[@class='inquiry_parts']"):
        node.drop_tree()
    return root


def stamp(value):
    match = re.search(r"(20\d\d)[年.-](\d\d?)[月.-](\d\d?)", value)
    if not match:
        return None
    return date(*map(int, match.groups())).isoformat()


def listing(i, root):
    for a in root.xpath(LINKS[i]):
        url = urldefrag(urljoin(URLS[i], a.get("href", ""))).url
        if not same_site(URLS[i], url) or url == URLS[i] or (i == 7 and "/info/" not in url):
            continue
        title, posted = text(a), ""
        if i == 2:
            title = title.removeprefix("イベント ")
        elif i == 3:
            posted, title = title[:10], re.sub(r"^\d{4}\.\d\d\.\d\d\s*(お知らせ)?\s*", "", title)
        elif i == 4:
            title, posted = select(a, ".//h3"), select(a, ".//span[@class='date']")
        elif i == 5:
            title, posted = select(a, "../dl/dt"), select(a, "../dl/dd")
        elif i == 6:
            posted = select(a, "../preceding-sibling::dt[1]")
        elif i == 7:
            posted = select(a, "../../p/span[@class='infoDate']")
        if title:
            yield title, url, stamp(posted)


def feed(i, data):
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    for item in root.xpath("//*[local-name()='item']"):
        def get(name):
            return item.xpath("string(*[local-name()=$name])", name=name).strip()
        url = urldefrag(get("link")).url
        if get("title") and same_site(URLS[i], url):
            published = parsedate_to_datetime(get("pubDate")).astimezone(JST).isoformat() if get("pubDate") else None
            yield clean(get("title")), url, published


def city_events(root):
    body = root.xpath("//*[@id='tmp_contents']")[0]
    fiscal = re.search(r"令和(\d+)年度", select(body, "./p[1]"))
    for header in body.xpath("./h5"):
        parts = []
        for n in header.itersiblings():
            if n.tag in ("h2", "h3", "h4", "h5", "hr"):
                break
            if n.tag == "p":
                parts.append(text(n))
        yield text(header), " ".join(parts), 2018 + int(fiscal[1]) if fiscal else None


def bull_dates(root):
    dates = set()
    for dl in root.xpath("//dl[contains(@class,'togyu')]"):
        if "石川多目的ドーム" not in select(dl, "./dt[normalize-space()='会場']/following-sibling::dd[1]"):
            continue
        for dt in dl.xpath("./dt"):
            if text(dt) != "日程" and "特別開催" not in text(dt):
                continue
            year = None
            for y, m, d in re.findall(r"(?:(20\d\d)年\s*)?(\d\d?)月(\d\d?)日", select(dt, "./following-sibling::dd[1]")):
                year = int(y) if y else year
                if not year:
                    raise ValueError("闘牛の日程に年の記載なし")
                dates.add(date(year, int(m), int(d)))
    if not dates:
        raise ValueError("観光闘牛の会場・日程を取得できません")
    return sorted(dates)

# 日付の意味を推測しないよう、見出しやラベルで対象範囲を絞ってから読む。
DAY = re.compile(r"(?<!\d)(?:(20\d\d)年\s*)?(\d\d?)(?:月|/)(\d\d?)(?:日|(?!\d))"
                 r"(?:\s*\(([月火水木金土日])(?:曜日)?\))?")


def period(body, *, fiscal=None, year=None, single=False):
    body = re.sub(r"令和(\d+)年", lambda m: f"{2018 + int(m[1])}年", clean(body))
    if fiscal:
        body = body.split("場所")[0]
    elif "【年末年始のお休み】" in body:
        body = body.split("【年末年始のお休み】")[1]
    elif "家庭ごみの収集" in body:
        body = body.split("家庭ごみの収集")[1].split("粗大ごみ")[0]
    else:
        label = re.search(r"(?:開催期間|展示期間|開催日|日時)\s*:?\s*(?=20\d\d年\d+月)", body)
        if label:
            body = body[label.end():]
        elif not re.search(r"20\d\d年\d+月\d+日.{0,6}\s*[~〜]", body):
            return None, None, "開催日・期間を特定できず"
    body = re.sub(r"\d{1,2}:\d{2}", " 時刻 ", body)
    matches = list(DAY.finditer(body))
    if not matches:
        return None, None, "日付なし"
    days = []
    for m in matches[:2]:
        y, month, day, weekday = m.groups()
        month = int(month)
        if days:
            gap = body[matches[0].end():m.start()]
            if not (re.fullmatch(r"\s*[~〜・]\s*", gap) or ("年始" in gap and "収集" in gap)):
                break
        if y:
            anchor = int(y)
        elif fiscal:
            anchor = fiscal + (month < 4)
        elif days:
            anchor = days[0].year + (days[0].month == 12 and month == 1)
        elif year:
            anchor = year
        else:
            return None, None, "開始年が不明"
        try:
            value = date(anchor, month, int(day))
        except ValueError:
            return None, None, "存在しない日付"
        if days and value < days[0]:
            return days[0], None, "終了日が開始日より前"
        if weekday and weekday != "月火水木金土日"[value.weekday()]:
            return days[0] if days else None, None, "曜日が不一致"
        days.append(value)
    if len(days) == 1 and (not single or re.match(r"\s*(?:[~〜・]|から)", body[matches[0].end():])):
        return days[0], None, "終了日が不明"
    return days[0], days[-1], None


def evidence(i, body):
    if "石川県" in body or "金沢市" in body:
        return []
    if i in FACILITIES:
        return [FACILITIES[i]]
    return sorted(set(LOCAL.findall(body)))


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()[:20]


def classify(row, i, body, today, fiscal=None, schedule=None):
    title = row["title"]
    proof = evidence(i, title + " " + body)
    reasons = row["reviewReasons"]
    if i == 1 and "図書館の休館" in title and not proof:
        proof = ["市立図書館全館の対象範囲を確認"]
        reasons.append("石川館への適用を確認")
    if not proof:
        row["status"] = "rejected"
        return
    row.update(localEvidence=proof, localScore=40 if reasons else 60 + 15 * (i in (0, 1, 9)))
    start = end = None
    if schedule:
        remaining = [d for d in schedule if d >= today]
        row["remainingDates"] = [str(d) for d in remaining]
        start = end = remaining[0] if remaining else schedule[-1]
    elif i == 1 and "行事案内" in title:
        reasons.append("複数館・複数日程を含む")
    elif i in (0, 1, 2, 4, 9) or (i == 3 and "年末年始" in title):
        published = row["publishedAt"]
        start, end, issue = period(body, fiscal=fiscal, year=int(published[:4]) if i == 3 and published else None,
                                   single=i == 9 or bool(re.search("はたちの集い|芝居|星あそび|獅子舞|ハーリー", title)))
        if issue:
            reasons.append(issue)
    elif i in (5, 6) and re.search("リニューアル|結果発表|台風", title) and row["publishedAt"]:
        row["category"] = "news"
        end = date.fromisoformat(row["publishedAt"][:10]) + timedelta(days=6)
    else:
        reasons.append("有効期間を特定できず")
    if not row["publishedAt"]:
        reasons.append("原典の公開日時不明")
    caution = re.sub(r"中止(?:となる場合|する場合|の場合)", "", body)
    if ALERT.search(title + " " + caution):
        reasons.append("中止・変更・安全情報の確認")
    if "ごみ収集" in title:
        reasons.append("家庭ごみの年末最終日と年始再開日。収集区分ごとに異なる")
    if start:
        row["eventStartsAt"] = str(start)
        row["eventEndsAt"] = str(end) if end else None
    if end:
        row["expiresAt"] = f"{end}T23:59:59+09:00"
    row["status"] = "expired" if end and end < today else "review" if reasons else "collected"
    row["confidence"] = 60 if reasons else 85


def collect(read, now):
    rows, errors, counts, seen = [], [], {}, {}
    repeats = Counter()
    today = now.astimezone(JST).date()
    checked = now.astimezone(JST).isoformat(timespec="seconds")

    def add(i, title, url, published=None, via="一覧", body=None, fiscal=None, schedule=None):
        key = url if i != 9 else f"{url}|{fiscal}|{title}|{body.split('場所')[0]}"
        ident = digest(key)
        row = dict(id=ident, title=title, url=url, sourceId=f"IS-{i+1:02}", sourceName=NAMES[i],
                   sourceType="official" if i in (0, 1, 9) else "organization", via=via,
                   publishedAt=published, discoveredAt=checked, checkedAt=checked,
                   eventStartsAt=None, eventEndsAt=None, expiresAt=None, category="event",
                   localScore=0, localEvidence=[], confidence=0, reviewReasons=[], fingerprint=ident,
                   relatedUrls=[], duplicateOf=None, contentCheck="skipped")
        rows.append(row)
        if key in seen:
            repeats[i, via, key] += 1
            row.update(status="duplicate", duplicateOf=ident, id=digest(f"{i}|{via}|{key}|{repeats[i, via, key]}"))
            return
        seen[key] = row
        if url == URLS[9] and i != 9:
            row.update(status="index")
            return
        if body is None:
            if not ((i in FACILITIES and "スタッフ募集" not in title) or PROBE.search(title)):
                row.update(status="skipped")
                return
            try:
                root = page(read(url))
                body = select(root, BODIES[i])
                if not body:
                    raise ValueError("本文の構造を確認")
                meta = root.xpath("//meta[@property='article:published_time']/@content")
                if meta:
                    row["publishedAt"] = datetime.fromisoformat(meta[0].replace("Z", "+00:00")).astimezone(JST).isoformat()
                row["updatedAt"] = stamp(select(root, "//*[@id='tmp_update']"))
            except (OSError, ValueError, etree.LxmlError) as exc:
                row.update(status="unavailable", contentCheck="unavailable")
                row["reviewReasons"].append(str(exc))
                errors.append([NAMES[i], url, str(exc)])
                return
        row["contentCheck"] = "checked"
        if i == 4 and "観光闘牛" in title and URLS[8] in body and not ALERT.search(title + body):
            row["relatedUrls"].append(URLS[8])
            row["reviewReasons"].append("主催者の日程表への案内")
            row.update(status="review")
            return
        classify(row, i, body, today, fiscal, schedule)

    for i, base in enumerate(URLS):
        for via, url in [("一覧", base)] + ([("RSS", FEEDS[i])] if i in FEEDS else []):
            label = f"{NAMES[i]} {via}"
            before = len(rows)
            try:
                data = read(url)
                if i == 8:
                    dates = bull_dates(page(data))
                    add(i, "観光闘牛", url, body="石川多目的ドーム", schedule=dates)
                elif i == 9:
                    for title, body, fiscal in city_events(page(data)):
                        add(i, title, url, body=body, fiscal=fiscal)
                else:
                    entries = feed(i, data) if via == "RSS" else listing(i, page(data))
                    for title, link, published in entries:
                        add(i, title, link, published, via)
                if len(rows) == before:
                    raise ValueError("抽出0件。ページ構造を確認")
            except (OSError, ValueError, IndexError, etree.LxmlError) as exc:
                errors.append([label, url, str(exc)])
            counts[label] = len(rows) - before
    # 同一回の大会本編とプログラム。日付だけ、または会場だけではまとめない。
    races = {}
    for row in rows:
        edition = re.search(r"第\d+回石川ハーリー大会", row["title"].replace(" ", ""))
        if not edition or not row["eventEndsAt"] or ALERT.search(row["title"]):
            continue
        key = (edition[0], row["eventStartsAt"], row["eventEndsAt"])
        if key in races:
            races[key]["relatedUrls"].append(row["url"])
            row.update(status="duplicate", duplicateOf=races[key]["id"])
        else:
            races[key] = row
    schedule = seen.get(URLS[8])
    if schedule and schedule.get("remainingDates"):
        for row in rows:
            if URLS[8] in row["relatedUrls"] and row["status"] == "review":
                schedule["relatedUrls"].append(row["url"])
                row.update(status="duplicate", duplicateOf=schedule["id"])
    return dict(checkedAt=checked, counts=counts, totals=dict(Counter(r["status"] for r in rows)),
                errors=errors, items=rows)


def report(result):
    rows = result["items"]
    active = [r for r in rows if r["status"] in ("collected", "review")]
    dated = [r for r in active if r["eventStartsAt"] and r["eventEndsAt"]]
    pending = sum(r["status"] == "review" for r in dated)
    lines = ["# 石川ニュース　非公開の収集試験", "", f"確認時刻　{result['checkedAt']}（日本時間）", "",
             "公開先への書き込みなし。日程候補も未掲載。件数は記事・一覧内の個別行事・定期開催のまとまりを含みます。",
             "", f"抽出は延べ{len(rows)}件、取得エラーは{len(result['errors'])}件です。"
             f"開始・終了の両方を取得した候補は{len(dated)}件。そのうち{pending}件には確認事項があります。",
             "市の更新日は記事の初回公開日と区別しています。発表日を確認できない記事は日程が明確でも保留です。",
             "", "## 日程が読み取れた候補（以下の判定結果の内数）", "",
             "| 日程 | 情報 | 判定 |", "|---|---|---|"]
    for row in sorted(dated, key=lambda r: r["eventStartsAt"]):
        when = row["eventStartsAt"]
        if row.get("remainingDates"):
            when = f"次回 {when}（全{len(row['remainingDates'])}日程）"
        elif "ごみ収集" in row["title"]:
            when += " 最終 ／ " + row["eventEndsAt"] + " 再開"
        elif row["eventEndsAt"] != when:
            when += " 〜 " + row["eventEndsAt"]
        title = row["title"].replace("|", "｜")
        lines.append(f"| {when} | {title} | {LABELS[row['status']]} |")
    lines += ["", "## 判定結果", ""]
    for status, label in LABELS.items():
        lines.append(f"- {label}　{result['totals'].get(status, 0)}件")
    lines += ["", "「地域根拠なし」は確認範囲で石川との関係が見つからなかったものです。"
              "「本文未調査」は見出しで絞り込んだため、地域外と確定したものではありません。",
              "", "## 情報源ごとの抽出数（重複を含む）", ""]
    for source, count in result["counts"].items():
        lines.append(f"- {source}　{count}件")
    for status in ("collected", "review", "expired", "unavailable"):
        lines += ["", f"## {LABELS[status]}", ""]
        for row in sorted(rows, key=lambda r: r["eventStartsAt"] or "9999"):
            if row["status"] != status:
                continue
            start, end = row["eventStartsAt"], row["eventEndsAt"]
            dates = start or "日程未確定"
            if row["category"] == "news" and row["expiresAt"]:
                dates = "試験上の掲載期限 " + row["expiresAt"][:10]
            if start and start != end:
                dates += " 〜 " + (end or "終了日未確定")
            if "ごみ収集" in row["title"] and start and end:
                dates = f"家庭ごみ　年末最終 {start} ／ 年始再開 {end}"
            if row.get("remainingDates"):
                dates = "次回以降 " + "、".join(row["remainingDates"])
            title = re.sub(r"([\[\]<>\\])", r"\\\1", row["title"])
            lines += [f"- **{dates}**　[{title}](<{row['url']}>)",
                      "  - " + " ／ ".join([row["sourceName"], *row["localEvidence"], *row["reviewReasons"]])]
    if result["errors"]:
        lines += ["", "## 取得エラー", ""]
        lines += [f"- {name}　{msg}" for name, _, msg in result["errors"]]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="リポジトリ外の新規フォルダー")
    out = parser.parse_args().out.resolve()
    if out.is_relative_to(Path(__file__).resolve().parents[1]) or out.exists():
        parser.error("リポジトリ外の未使用の出力先を指定してください")
    result = collect(Reader(), datetime.now(JST))
    out.mkdir(parents=True)
    (out / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "report.md").write_text(report(result), encoding="utf-8")
    print(result["totals"], "取得エラー", len(result["errors"]))
    return int(bool(result["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
