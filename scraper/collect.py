import os
import csv
import hashlib
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

try:
    from playwright.sync_api import sync_playwright
    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False

try:
    from scraper.scoring import score_application, extract_sqm
except ImportError:
    from scoring import score_application, extract_sqm

CSV_PATH = os.path.join("data", "bygglov_applications.csv")

FIELDNAMES = [
    "tgw_score",
    "submitted_date",
    "municipality",
    "reference",
    "address",
    "description",
    "floor_area_sqm",
    "applicant",
    "status",
    "matched_keywords",
    "application_url",
    "source",
]

MUNICIPAL_FEEDS = [
    {"municipality": "Helsingborg", "url": "https://anslagstavla.helsingborg.se/", "base_url": "https://anslagstavla.helsingborg.se", "js": True},
    {"municipality": "Göteborg", "url": "https://goteborg.se/wps/portal?uri=gbglnk%3A201841715816166", "base_url": "https://goteborg.se", "js": True},
    {"municipality": "Jönköping", "url": "https://www.jonkoping.se/kommun--politik/anslagstavla-plan--och-bygglagen-pbl", "base_url": "https://www.jonkoping.se", "js": False},
    {"municipality": "Jönköping", "url": "https://www.jonkoping.se/kommun--politik/anslagstavla-for-jonkopings-kommun", "base_url": "https://www.jonkoping.se", "js": False},
    {"municipality": "Örebro", "url": "https://www.orebro.se/kommun--politik/politik--beslut/digital-anslagstavla.html", "base_url": "https://www.orebro.se", "js": False},
    {"municipality": "Eskilstuna", "url": "https://www.eskilstuna.se/kommun-och-politik/anslagstavla", "base_url": "https://www.eskilstuna.se", "js": False},
    {"municipality": "Norrköping", "url": "https://norrkoping.se/organisation/anslagstavla", "base_url": "https://norrkoping.se", "js": False},
    {"municipality": "Sigtuna", "url": "https://www.sigtuna.se/kommun-och-politik/handlingar-beslut-och-rattssakerhet/anslagstavla.html", "base_url": "https://www.sigtuna.se", "js": False},
    {"municipality": "Västerås", "url": "https://www.vasteras.se/kommun-och-politik/moten-handlingar-och-protokoll/anslagstavla.html", "base_url": "https://www.vasteras.se", "js": False},
    {"municipality": "Alingsås", "url": "https://www.alingsas.se/kommun-och-politik/politik-och-beslut/digital-anslagstavla/", "base_url": "https://www.alingsas.se", "js": False},
    {"municipality": "Linköping", "url": "https://ciceron-anslagstavlan.linkoping.se/", "base_url": "https://ciceron-anslagstavlan.linkoping.se", "js": True},
    {"municipality": "Halmstad", "url": "https://www.halmstad.se/kommunochpolitik/overklagabeslutrattssakerhet/anslagstavla.n330.html", "base_url": "https://www.halmstad.se", "js": False},
    {"municipality": "Gävle", "url": "https://www.gavle.se/tyck-till-och-paverka-gavle/kommunal-anslagstavla/", "base_url": "https://www.gavle.se", "js": False},
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
}

EXCLUDED_TERMS = [
    # Vehicle & bicycle removal
    "flytt av fordon", "flyttning av fordon", "fordonsflytt", "flyttade cyklar",
    # Private residential / small-scale housing
    "enbostadshus", "enkelbostadshus", "tvåbostadshus", "flerbostadshus",
    "villa", "radhus", "parhus", "kedjehus", "fritidshus", "sommarstuga",
    "komplementbyggnad", "komplementbostadshus", "attefall", "friggebod",
    "garage", "carport", "förråd", "altan", "uterum", "inglasning",
    "skärmtak", "balkong", "takfönster", "takkupa", "mur", "plank",
    "pool", "spabad", "växthus", "solceller på villa", "bergvärme",
    "enskilt avlopp", "bostadshus", "bostäder", "småhus"
]

COMMERCIAL_TERMS = [
    "lager", "logistik", "industri", "verksamhet", "terminal",
    "produktion", "tillverkning", "verkstad", "gods", "frakt",
    "distribution", "hall", "tält", "depå", "uppställning",
    "detaljplan", "planbesked", "samråd", "granskning", "laga kraft",
    "kontor", "handel", "kommersiell"
]



def is_excluded(text: str) -> bool:
    lowered = text.lower()
    return any(bad in lowered for bad in EXCLUDED_TERMS)


def fetch_html_with_js(url: str) -> str:
    if not HAS_PLAYWRIGHT:
        return ""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(user_agent=HEADERS["User-Agent"])
        page.goto(url, wait_until="networkidle", timeout=35000)
        page.wait_for_timeout(2500)
        html = page.content()
        browser.close()
        return html


def fetch_lantmateriet_detaljplaner(limit: int = 200, lookback_days: int = 900, max_pages: int = 15) -> list[dict]:
    lm_user = os.getenv("LANTMATERIET_USER", "").strip()
    lm_pass = os.getenv("LANTMATERIET_PASS", "").strip()
    if not lm_user or not lm_pass:
        print("[Lantmäteriet] Skipping (LANTMATERIET_USER / LANTMATERIET_PASS not set).")
        return []

    url = "https://api.lantmateriet.se/distribution/geodatakatalog/sokning/v1/detaljplan/v2/search"
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=lookback_days)
    datetime_range = f"{start.strftime('%Y-%m-%dT00:00:00Z')}/{now.strftime('%Y-%m-%dT23:59:59Z')}"

    payload = {"limit": limit, "datetime": datetime_range}
    records = []
    next_url = url
    next_method = "POST"

    for page in range(max_pages):
        try:
            if next_method == "POST":
                resp = requests.post(next_url, json=payload, auth=(lm_user, lm_pass), headers=HEADERS, timeout=30)
            else:
                resp = requests.get(next_url, auth=(lm_user, lm_pass), headers=HEADERS, timeout=30)

            if resp.status_code != 200:
                print(f"[Lantmäteriet] HTTP {resp.status_code}: {resp.text[:200]}")
                break

            data = resp.json()
            features = data.get("features", [])
            if not features:
                break

            for feat in features:
                props = feat.get("properties", {})
                title = props.get("planNamn") or props.get("beteckning") or ""
                syfte = props.get("syfte") or ""
                muni = props.get("kommunNamn") or "Okänd kommun"
                status = props.get("planstatus") or "Detaljplan"
                updated = (props.get("updated") or props.get("datetime") or "")[:10]
                ref = props.get("aktbeteckning") or feat.get("id", "")[:16]

                desc = f"Detaljplan: {title} — {syfte}".strip(" —")
                sqm = extract_sqm(desc)
                score, keywords = score_application(desc, muni, sqm)

                if score >= 10:
                    records.append({
                        "tgw_score": score,
                        "submitted_date": updated or now.strftime("%Y-%m-%d"),
                        "municipality": muni,
                        "reference": ref,
                        "address": title or "Se plankarta",
                        "description": desc[:400],
                        "floor_area_sqm": int(sqm) if sqm else "",
                        "applicant": "Kommunal detaljplan",
                        "status": status,
                        "matched_keywords": ", ".join(keywords) if keywords else "Detaljplan",
                        "application_url": feat.get("links", [{}])[0].get("href", "https://detaljplaner.lantmateriet.se"),
                        "source": "Lantmäteriet NGP",
                    })

            next_link = next((lnk for lnk in data.get("links", []) if lnk.get("rel") == "next"), None)
            if not next_link:
                break
            next_url = next_link["href"]
            next_method = next_link.get("method", "GET").upper()
            if next_method == "POST" and "body" in next_link:
                payload = next_link["body"]

        except Exception as exc:
            print(f"[Lantmäteriet] Error on page {page + 1}: {exc}")
            break

    print(f"[Lantmäteriet] Collected {len(records)} matching detaljplaner.")
    return records


def fetch_municipal_anslagstavlor() -> list[dict]:
    records = []
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    for feed in MUNICIPAL_FEEDS:
        muni = feed["municipality"]
        try:
            html = ""
            if feed.get("js"):
                html = fetch_html_with_js(feed["url"])
            else:
                resp = requests.get(feed["url"], headers=HEADERS, timeout=20, verify=False)
                if resp.status_code != 200:
                    print(f"[{muni}] HTTP {resp.status_code} ({feed['url']})")
                    continue
                html = resp.text

            if not html:
                print(f"[{muni}] Empty HTML ({feed['url']})")
                continue

            soup = BeautifulSoup(html, "lxml")
            found_for_muni = 0
            seen_texts = set()

            for tag in soup.find_all(["a", "article", "li", "tr", "div"]):
                # Skip large wrapper containers
                if tag.name == "div" and len(tag.find_all("div")) > 3:
                    continue

                text = " ".join(tag.get_text(" ", strip=True).split())
                if len(text) < 25 or len(text) > 500:
                    continue

                if text in seen_texts:
                    continue

                if is_excluded(text):
                    continue

                if not any(term in text.lower() for term in COMMERCIAL_TERMS):
                    continue

                seen_texts.add(text)
                link_tag = tag if tag.name == "a" else tag.find("a", href=True)
                href = link_tag["href"] if (link_tag and link_tag.has_attr("href")) else feed["url"]
                full_url = href if href.startswith("http") else f"{feed['base_url'].rstrip('/')}/{href.lstrip('/')}"

                sqm = extract_sqm(text)
                score, keywords = score_application(text, muni, sqm)
                if score == 0:
                    score = 10

                ref_hash = hashlib.md5(f"{muni}:{text[:80]}".encode()).hexdigest()[:8].upper()
                status = "Beviljat bygglov" if "beviljat" in text.lower() else "Kungörelse / Planärende"

                records.append({
                    "tgw_score": score,
                    "submitted_date": today,
                    "municipality": muni,
                    "reference": f"PBL-{ref_hash}",
                    "address": text[:90],
                    "description": text[:400],
                    "floor_area_sqm": int(sqm) if sqm else "",
                    "applicant": "Se diarium",
                    "status": status,
                    "matched_keywords": ", ".join(keywords) if keywords else "PBL / Bygglov",
                    "application_url": full_url,
                    "source": f"{muni} Anslagstavla",
                })
                found_for_muni += 1

            print(f"[{muni}] Matched {found_for_muni} notices.")
        except Exception as exc:
            print(f"[{muni}] Scrape error: {exc}")

    return records


def load_existing(path: str) -> dict[str, dict]:
    if not os.path.exists(path):
        return {}
    existing = {}
    with open(path, mode="r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if is_excluded(f"{row.get('address', '')} {row.get('description', '')}"):
                continue
            key = f"{row['municipality']}::{row['reference']}"
            existing[key] = row
    return existing


def main():
    os.makedirs("data", exist_ok=True)
    merged = load_existing(CSV_PATH)
    lookback_days = int(os.getenv("LOOKBACK_DAYS", "30"))

    new_rows = []
    new_rows.extend(fetch_lantmateriet_detaljplaner(limit=200, lookback_days=lookback_days, max_pages=15))
    new_rows.extend(fetch_municipal_anslagstavlor())

    for row in new_rows:
        key = f"{row['municipality']}::{row['reference']}"
        merged[key] = row

    sorted_rows = sorted(
        merged.values(),
        key=lambda r: (int(r.get("tgw_score") or 0), r.get("submitted_date") or ""),
        reverse=True,
    )

    with open(CSV_PATH, mode="w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(sorted_rows)

    print(f"Saved {len(sorted_rows)} total applications to {CSV_PATH}.")


if __name__ == "__main__":
    main()
