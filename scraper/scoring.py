import re

KEYWORD_WEIGHTS = {
    "automatiserat höglager": 30,
    "höglager": 25,
    "logistikcenter": 25,
    "logistikbyggnad": 22,
    "logistikfastighet": 22,
    "lager- och logistik": 20,
    "kombiterminal": 20,
    "e-handelslager": 20,
    "kyl- och fryslager": 20,
    "centrallager": 20,
    "distributionscentral": 18,
    "lagerbyggnad": 15,
    "lagerlokal": 12,
    "industri och lager": 12,
    "verksamhetsområde": 8,
    "nybyggnad av lager": 18,
    "tillbyggnad av lager": 14,
}

PRIORITY_MUNICIPALITIES = {
    "göteborg", "jönköping", "helsingborg", "örebro", "eskilstuna",
    "borås", "sigtuna", "norrköping", "malmö", "västerås",
    "härryda", "nyköping", "katrineholm", "upplands-bro", "staffanstorp"
}


def score_application(description: str, municipality: str, floor_area_sqm: float | None) -> tuple[int, list[str]]:
    text = (description or "").lower()
    muni = (municipality or "").lower().strip()

    score = 0
    matched = []

    for kw, weight in KEYWORD_WEIGHTS.items():
        if kw in text:
            score += weight
            matched.append(kw)

    if muni in PRIORITY_MUNICIPALITIES:
        score += 15

    if floor_area_sqm:
        if floor_area_sqm >= 30000:
            score += 25
        elif floor_area_sqm >= 15000:
            score += 18
        elif floor_area_sqm >= 5000:
            score += 10

    return min(score, 100), matched


def extract_sqm(text: str) -> float | None:
    if not text:
        return None
    match = re.search(r"(\d[\d\s\.,]{1,10})\s*(?:kvm|m2|m²|bta)", text, re.IGNORECASE)
    if not match:
        return None
    raw = match.group(1).replace(" ", "").replace("\xa0", "").replace(",", ".")
    try:
        val = float(raw)
        return val if val >= 500 else None
    except ValueError:
        return None
