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
MAX_SEEN = 500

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

# Keywords for real voucher, survey, beta-test, and reward opportunities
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

# Extra keywords allowed on r/beermoneyindia (already India-focused)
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

# Scam / spam red flags to automatically ignore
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


def load_seen():
    if not os.path.exists(SEEN_FILE):
        return [], True
    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else [], False
    except Exception:
        return [], False


def save_seen(seen_ids):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen_ids[-MAX_SEEN:], f, indent=2)


def clean_text(raw):
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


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

    # Atom feeds (Reddit, DesiDime)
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

    # RSS 2.0 feeds (Google News, standard RSS)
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
        print("NTFY_TOPIC secret is missing.")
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

    seen_list, is_first_run = load_seen()
    seen_set = set(seen_list)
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
            if uid in seen_set:
                continue

            seen_set.add(uid)
            seen_list.append(uid)

            if is_relevant(item["title"], item["summary"], feed["strict"]):
                new_matches.append({**item, "source": feed["name"]})

    if is_first_run:
        send_ntfy(
            "India Earning Alerts is Live!",
            "Your automated monitor is connected. You will get alerts here whenever a new voucher, survey, or earning opportunity drops.",
            tags="tada",
        )
        # Send up to 3 latest matches on the very first run so your phone isn't flooded
        to_send = new_matches[:3]
    else:
        to_send = new_matches[:10]

    for match in to_send:
        snippet = match["summary"][:180]
        body = f"[{match['source']}]\n{match['title']}"
        if snippet and snippet.lower() not in match["title"].lower():
            body += f"\n\n{snippet}..."
        try:
            send_ntfy(
                f"New Deal ({match['source']})",
                body,
                click_url=match["link"],
                tags="money_with_wings",
            )
            time.sleep(1)
        except Exception as exc:
            print(f"Failed to notify for {match['link']}: {exc}")

    save_seen(seen_list)
    print(f"Done. Sent {len(to_send)} alert(s).")


if __name__ == "__main__":
    main()
