import os
import csv
import hashlib
from datetime import datetime, timezone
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
    {
        "municipality": "Jönköping",
        "url": "https://www.jonkoping.se/anslagstavla",
        "base_url": "https://www.jonkoping.se",
    },
    {
        "municipality": "Helsingborg",
        "url": "https://helsingborg.se/kommun-och-politik/kommunens-organisation/anslagstavla/",
        "base_url": "https://helsingborg.se",
    },
    {
        "municipality": "Örebro",
        "url": "https://www.orebro.se/kommun--politik/anslagstavla.html",
        "base_url": "https://www.orebro.se",
    },
    {
        "municipality": "Eskilstuna",
        "url": "https://www.eskilstuna.se/kommun-och-politik/anslagstavla",
        "base_url": "https://www.eskilstuna.se",
    },
    {
        "municipality": "Borås",
        "url": "https://www.boras.se/kommunochpolitik/anslagstavla.4.7243a99c1586e13f1c86535.html",
        "base_url": "https://www.boras.se",
    },
]

HEADERS = {
    "User-Agent": "TGW-Nordics-Planning-Intelligence/0.2 (+https://github.com/tgw-nordics)"
}


def fetch_lantmateriet_detaljplaner(limit: int = 100) -> list[dict]:
    url = "https://api.lantmateriet.se/stac-detaljplan/v1/search"
    payload = {"limit": limit}
    records = []

    try:
        resp = requests.post(url, json=payload, headers=HEADERS, timeout=25)
        if resp.status_code != 200:
            print(f"[Lantmäteriet] HTTP {resp.status_code} - skipping")
            return records

        features = resp.json().get("features", [])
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
                    "submitted_date": updated or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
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
    except Exception as exc:
        print(f"[Lantmäteriet] Error: {exc}")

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

                if not any(term in text.lower() for term in ["bygglov", "förhandsbesked", "grannehörande", "kungörelse", "lager", "logistik", "industri"]):
                    continue

                href = link["href"]
                full_url = href if href.startswith("http") else f"{feed['base_url'].rstrip('/')}/{href.lstrip('/')}"
                sqm = extract_sqm(text)
                score, keywords = score_application(text, muni, sqm)

                if score >= 15:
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

    new_rows = []
    new_rows.extend(fetch_lantmateriet_detaljplaner())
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
