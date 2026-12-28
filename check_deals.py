from datetime import datetime, timezone
import hashlib
import html
import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
SEEN_FILE = "seen.json"
DEALS_FILE = "deals.json"
MAX_SEEN = 500
MAX_DEALS = 100

FEEDS = [
    {
        "name": "r/beermoneyindia",
        "url": "https://www.reddit.com/r/beermoneyindia/new/.rss",
        "strict": False,
    },
    {
        "name": "r/IndiaDeals",
        "url": "https://www.reddit.com/r/IndiaDeals/new/.rss",
        "strict": True,
    },
    {
        "name": "DesiDime",
        "url": "https://www.desidime.com/posts.atom",
        "strict": True,
    },
    {
        "name": "Google News (Vouchers)",
        "url": "https://news.google.com/rss/search?q=%22amazon+voucher%22+OR+%22gift+card%22+app+India+when:2d&hl=en-IN&gl=IN&ceid=IN:en",
        "strict": True,
    },
    {
        "name": "Google News (Reward Apps)",
        "url": "https://news.google.com/rss/search?q=%22survey+app%22+OR+%22rewards+app%22+OR+%22beta+test%22+India+when:2d&hl=en-IN&gl=IN&ceid=IN:en",
        "strict": True,
    },
]

POSITIVE_KEYWORDS = [
    "amazon voucher",
    "amazon pay",
    "gift card",
    "gift voucher",
    "flipkart voucher",
    "free voucher",
    "viewpoints",
    "opinion rewards",
    "microsoft rewards",
    "survey",
    "research study",
    "user testing",
    "beta test",
    "earning app",
    "reward app",
    "rewards app",
    "cashback",
    "upi",
    "loot",
    "freebie",
    "payout",
    "payment proof",
]

BEERMONEY_EXTRA = [
    "app",
    "website",
    "panel",
    "task",
    "testing",
    "voucher",
    "bonus",
    "referral",
    "paying",
    "legit",
]

BLOCKLIST = [
    "deposit",
    "recharge",
    "color prediction",
    "colour prediction",
    "investment",
    "usdt",
    "betting",
    "gambling",
    "rummy",
    "fantasy cricket",
    "dream11",
    "loan app",
    "trading signal",
    "crypto mining",
    "doubler",
    "telegram task",
]


def load_json_list(path):
    if not os.path.exists(path):
        return [], True
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else [], False
    except Exception:
        return [], False


def save_json_list(path, items, limit):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(items[:limit], f, indent=2, ensure_ascii=False)


def clean_text(raw):
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def detect_category(title, summary):
    text = f"{title} {summary}".lower()
    if any(k in text for k in ["voucher", "gift card", "amazon pay", "flipkart"]):
        return "Voucher"
    if any(k in text for k in ["survey", "viewpoints", "opinion", "beta", "testing", "panel", "study"]):
        return "Survey / Beta"
    return "Cashback / App"


def fetch_feed(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "IndiaEarningAlertBot/1.0 (Personal RSS Reader)",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read()


def parse_entries(xml_bytes):
    entries = []
    root = ET.fromstring(xml_bytes)
    atom_ns = "{http://www.w3.org/2005/Atom}"

    for entry in root.findall(f"{atom_ns}entry"):
        title = clean_text(entry.findtext(f"{atom_ns}title"))
        summary = clean_text(
            entry.findtext(f"{atom_ns}summary")
            or entry.findtext(f"{atom_ns}content")
        )
        link = ""
        for link_el in entry.findall(f"{atom_ns}link"):
            href = link_el.attrib.get("href", "")
            if href:
                link = href
                if link_el.attrib.get("rel") == "alternate":
                    break
        if title and link:
            entries.append({"title": title, "summary": summary, "link": link})

    for item in root.findall(".//item"):
        title = clean_text(item.findtext("title"))
        summary = clean_text(item.findtext("description"))
        link = (item.findtext("link") or "").strip()
        if title and link:
            entries.append({"title": title, "summary": summary, "link": link})

    return entries


def is_relevant(title, summary, strict):
    combined = f"{title} {summary}".lower()

    for bad in BLOCKLIST:
        if bad in combined:
            return False

    keywords = POSITIVE_KEYWORDS if strict else POSITIVE_KEYWORDS + BEERMONEY_EXTRA
    return any(kw in combined for kw in keywords)


def send_ntfy(title, body, click_url=None, tags="bell"):
    if not NTFY_TOPIC:
        return

    safe_title = title.encode("ascii", "ignore").decode("ascii").strip()
    if not safe_title:
        safe_title = "New India Earning Alert"

    headers = {
        "Title": safe_title[:120],
        "Priority": "default",
        "Tags": tags,
    }
    if click_url:
        headers["Click"] = click_url

    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=body.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def main():
    if not NTFY_TOPIC:
        raise SystemExit("Error: NTFY_TOPIC environment variable not set.")

    seen_list, is_first_run = load_json_list(SEEN_FILE)
    deals_list, _ = load_json_list(DEALS_FILE)
    seen_set = set(seen_list)
    existing_deal_ids = {d.get("id") for d in deals_list if isinstance(d, dict)}
    now_iso = datetime.now(timezone.utc).isoformat()
    new_matches = []

    for feed in FEEDS:
        try:
            xml_bytes = fetch_feed(feed["url"])
            items = parse_entries(xml_bytes)
            print(f"[{feed['name']}] fetched {len(items)} items")
        except Exception as exc:
            print(f"[{feed['name']}] skipped ({exc})")
            continue

        for item in items:
            uid = hashlib.sha256(item["link"].encode("utf-8")).hexdigest()[:16]
            already_seen = uid in seen_set
            if not already_seen:
                seen_set.add(uid)
                seen_list.append(uid)

            if is_relevant(item["title"], item["summary"], feed["strict"]):
                deal_obj = {
                    "id": uid,
                    "title": item["title"],
                    "summary": item["summary"][:220],
                    "link": item["link"],
                    "source": feed["name"],
                    "category": detect_category(item["title"], item["summary"]),
                    "found_at": now_iso,
                }
                if uid not in existing_deal_ids:
                    deals_list.insert(0, deal_obj)
                    existing_deal_ids.add(uid)
                if not already_seen:
                    new_matches.append(deal_obj)

    to_send = new_matches[:3] if is_first_run else new_matches[:10]

    for match in to_send:
        snippet = match["summary"][:180]
        body = f"[{match['category']} · {match['source']}]\n{match['title']}"
        if snippet and snippet.lower() not in match["title"].lower():
            body += f"\n\n{snippet}..."
        try:
            send_ntfy(
                f"{match['category']}: {match['source']}",
                body,
                click_url=match["link"],
                tags="money_with_wings",
            )
            time.sleep(1)
        except Exception as exc:
            print(f"Failed to notify for {match['link']}: {exc}")

    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen_list[-MAX_SEEN:], f, indent=2)
    save_json_list(DEALS_FILE, deals_list, MAX_DEALS)
    print(f"Done. Sent {len(to_send)} alert(s). Total saved deals: {len(deals_list[:MAX_DEALS])}.")


if __name__ == "__main__":
    main()
