import os
import csv
import hashlib
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup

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
    {"municipality": "Jönköping", "url": "https://www.jonkoping.se/kommun--politik/anslagstavla-plan--och-bygglagen-pbl", "base_url": "https://www.jonkoping.se"},
    {"municipality": "Jönköping", "url": "https://www.jonkoping.se/kommun--politik/anslagstavla-for-jonkopings-kommun", "base_url": "https://www.jonkoping.se"},
    {"municipality": "Örebro", "url": "https://www.orebro.se/kommun--politik/politik--beslut/digital-anslagstavla.html", "base_url": "https://www.orebro.se"},
    {"municipality": "Helsingborg", "url": "https://helsingborg.se/kommun-och-politik/kommunens-organisation/anslagstavla/", "base_url": "https://helsingborg.se"},
    {"municipality": "Eskilstuna", "url": "https://www.eskilstuna.se/kommun-och-politik/anslagstavla", "base_url": "https://www.eskilstuna.se"},
    {"municipality": "Borås", "url": "https://www.boras.se/kommunochpolitik/anslagstavla.4.7243a99c1586e13f1c86535.html", "base_url": "https://www.boras.se"},
    {"municipality": "Norrköping", "url": "https://norrkoping.se/organisation/anslagstavla", "base_url": "https://norrkoping.se"},
    {"municipality": "Sigtuna", "url": "https://www.sigtuna.se/kommun-och-politik/anslagstavla.html", "base_url": "https://www.sigtuna.se"},
    {"municipality": "Västerås", "url": "https://www.vasteras.se/kommun-och-politik/anslagstavla.html", "base_url": "https://www.vasteras.se"},
    {"municipality": "Nyköping", "url": "https://nykoping.se/kommun--politik/anslagstavla", "base_url": "https://nykoping.se"},
    {"municipality": "Alingsås", "url": "https://www.alingsas.se/kommun-och-politik/politik-och-beslut/digital-anslagstavla/", "base_url": "https://www.alingsas.se"},
]


HEADERS = {
    "User-Agent": "TGW-Nordics-Planning-Intelligence/0.2 (+https://github.com/tgw-nordics)"
}


def fetch_lantmateriet_detaljplaner(limit: int = 500, lookback_days: int = 900, max_pages: int = 20) -> list[dict]:
    """
    Queries Lantmäteriet's STAC Detaljplan API across a lookback_days window
    (default 900 days) and follows STAC pagination links.
    """
    url = "https://api.lantmateriet.se/stac-detaljplan/v1/search"
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=lookback_days)
    datetime_range = f"{start.strftime('%Y-%m-%dT00:00:00Z')}/{now.strftime('%Y-%m-%dT23:59:59Z')}"

    payload = {
        "limit": limit,
        "datetime": datetime_range,
    }
    records = []
    next_url = url
    next_method = "POST"

    for page in range(max_pages):
        try:
            if next_method == "POST":
                resp = requests.post(next_url, json=payload, headers=HEADERS, timeout=30)
            else:
                resp = requests.get(next_url, headers=HEADERS, timeout=30)

            if resp.status_code != 200:
                print(f"[Lantmäteriet] HTTP {resp.status_code} on page {page + 1}")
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

                if score >= 15:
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
                        "application_url": feat.get("links", [{}])[0].get("href", "https://www.lantmateriet.se"),
                        "source": "Lantmäteriet NGP",
                    })

            # Check for STAC pagination 'next' link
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

    print(f"[Lantmäteriet] Collected {len(records)} matching detaljplaner over last {lookback_days} days.")
    return records


def fetch_municipal_anslagstavlor() -> list[dict]:
    records = []
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    for feed in MUNICIPAL_FEEDS:
        muni = feed["municipality"]
        try:
            resp = requests.get(feed["url"], headers=HEADERS, timeout=20)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

            for link in soup.find_all("a", href=True):
                text = " ".join(link.get_text(" ", strip=True).split())
                if len(text) < 25:
                    continue
                if any(bad in text.lower() for bad in ["flytt av fordon", "flyttning av fordon", "fordonsflytt"]):
                    continue
                if not any(term in text.lower() for term in ["bygglov", "förhandsbesked", "grannehörande", "kungörelse", "lager", "logistik", "industri"]):
                    continue

                href = link["href"]
                full_url = href if href.startswith("http") else f"{feed['base_url'].rstrip('/')}/{href.lstrip('/')}"
                sqm = extract_sqm(text)
                score, keywords = score_application(text, muni, sqm)
                if score == 0:
                    score = 10  # Base score for verified PBL/bygglov/detaljplan notice

                if score >= 10:

                    ref_hash = hashlib.md5(full_url.encode()).hexdigest()[:8].upper()
                    status = "Beviljat bygglov" if "beviljat" in text.lower() else "Kungörelse / Grannehörande"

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
                        "matched_keywords": ", ".join(keywords) if keywords else "Bygglov",
                        "application_url": full_url,
                        "source": f"{muni} Anslagstavla",
                    })
        except Exception as exc:
            print(f"[{muni}] Scrape error: {exc}")

    return records


def load_existing(path: str) -> dict[str, dict]:
    if not os.path.exists(path):
        return {}
    existing = {}
    with open(path, mode="r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            key = f"{row['municipality']}::{row['reference']}"
            existing[key] = row
    return existing


def main():
    os.makedirs("data", exist_ok=True)
    merged = load_existing(CSV_PATH)
    merged = {
        k: v for k, v in merged.items()
        if not any(
            bad in f"{v.get('address', '')} {v.get('description', '')}".lower()
            for bad in ["flytt av fordon", "flyttning av fordon", "fordonsflytt"]
        )
    }
    lookback_days = int(os.getenv("LOOKBACK_DAYS", "30"))

    new_rows = []
    new_rows.extend(fetch_lantmateriet_detaljplaner(limit=500, lookback_days=lookback_days, max_pages=25))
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
