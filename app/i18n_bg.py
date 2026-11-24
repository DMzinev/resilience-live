"""Bulgarian renderings of the fixed data-gap messages emitted by the scenario cost model.

English stays the canonical, validated text. Each pattern preserves crossing IDs, settlement names
and counts verbatim; unmatched messages fall back to English instead of being guessed.
"""
from __future__ import annotations

import re

_EXACT: dict[str, str] = {
    "Duration is unknown; time-integrated C1, C3, C4, and C5 cannot be computed.":
        "Продължителността е неизвестна; интегрираните във времето C1, C3, C4 и C5 не могат да бъдат изчислени.",
    "Daily traffic volume (journeys/day) not supplied; detour delay C1 is unknown.":
        "Не е зададен дневен трафик (пътувания/ден); забавянето от обходи C1 е неизвестно.",
    "detour_search_truncated_at_40_pairs":
        "Търсенето на обходи е ограничено до 40 двойки ребра; резултатът може да е непълен.",
    "through-traffic not modelled":
        "Транзитният трафик не е моделиран.",
    "OD shares are assumed, not observed (fixed no-closure baseline gravity assignment; "
    "external validation requires observed AADT or OD counts).":
        "Дяловете в OD матрицата са допуснати, не наблюдавани (гравитационно разпределение върху базовата мрежа "
        "без затваряния; външната валидация изисква наблюдаван средногодишен трафик (AADT) или OD преброявания).",
    "No connected place-to-place baseline OD paths are available; "
    "detour delay and missed trips cannot be estimated from the available inputs.":
        "Няма свързани базови OD маршрути между населени места; забавянето от обходи и пропуснатите пътувания "
        "не могат да бъдат оценени от наличните данни.",
    "unserved_demand_unknown_due_to_detour_truncation":
        "Необслуженото търсене е неизвестно, защото търсенето на обходи е ограничено.",
    "Mixed severed and reroutable closures: share of journeys crossing the severed link not modelled.":
        "Смесени прекъснати и заобиколими затваряния: делът на пътуванията през прекъснатата връзка не е моделиран.",
    "Burnt-area perimeter missing or empty; impact is unknown (never assumed safe).":
        "Периметърът на изгорялата площ липсва или е празен; въздействието е неизвестно (никога не се приема за безопасно).",
    "Fire closure duration not observed; supply duration_hours or monitoring window.":
        "Продължителността на затварянето при пожар не е наблюдавана; задайте duration_hours или период на наблюдение.",
    "No closure or flood polygon inputs supplied.":
        "Не са зададени затваряния или полигон на наводнение.",
    "Flood polygon unavailable (missing satellite delineation); cannot infer road safety.":
        "Няма полигон на наводнението (липсва сателитно очертаване); проходимостта на пътищата не може да бъде изведена.",
    "Flood duration unknown; supply duration_hours or closure end time.":
        "Продължителността на наводнението е неизвестна; задайте duration_hours или крайно време на затварянето.",
}

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^Service tier '(?P<tier>[^']+)' has no mapped facilities in this network extract \(unknown\)\.$"),
     "Ниво на услуга „{tier}“ няма картографирани обекти в тази извадка от мрежата (неизвестно)."),
    (re.compile(r"^(?P<n>\d+) isolated settlement\(s\) lack OSM population tags \((?P<names>.*)\): "
                r"C3 excludes their population\.$"),
     "Изолирани населени места без OSM данни за население: {n} ({names}); C3 не включва тяхното население."),
    (re.compile(r"^Service tier '(?P<tier>[^']+)' excludes population for (?P<n>\d+) affected settlement\(s\) "
                r"without population tags \((?P<names>.*)\)\.$"),
     "Ниво на услуга „{tier}“ не включва населението на засегнати населени места без данни за население: "
     "{n} ({names})."),
    (re.compile(r"^OD population weighting excludes unknown population for (?P<n>\d+) mapped settlement\(s\); "
                r"trip allocation is assumed, not observed\.$"),
     "OD претеглянето по население не включва неизвестното население на картографирани населени места: {n}; "
     "разпределението на пътуванията е допуснато, не наблюдавано."),
    (re.compile(r"^OD model excludes (?P<n>\d+) populated graph node\(s\) beyond its 50-node limit; "
                r"trip allocation is assumed, not observed\.$"),
     "OD моделът изключва населени възли от графа над лимита от 50 възела: {n}; "
     "разпределението на пътуванията е допуснато, не наблюдавано."),
    (re.compile(r"^(?P<n>\d+) settlement\(s\) outside the OD model's (?P<limit>\d+)-place limit "
                r"\(population (?P<pop>\d+)\) are cut off from or delayed to the nearest modelled place; "
                r"their trips are not in C1\.$"),
     "Населени места извън лимита на OD модела от {limit} места (население {pop}), които губят връзка "
     "или пътуват по-дълго до най-близкото моделирано място: {n}; техните пътувания не са в C1."),
    (re.compile(r"^(?P<n>\d+) of (?P<m>\d+) closed crossing\(s\) rest on an assumption, "
                r"not an observation at the road: (?P<names>.+)\.$"),
     "{n} от {m} затворени прехода се основават на допускане, а не на наблюдение на пътя: {names}."),
    (re.compile(r"^Unknown traffic volume for closed crossing\(s\): (?P<ids>.*); "
                r"unanchored flows excluded and not valued in EUR\.$"),
     "Неизвестен трафик за затворени участъци: {ids}; незакотвените потоци са изключени и не са остойностени в EUR."),
    (re.compile(r"^OD-assigned traffic does not match supplied counts at: (?P<ids>.*); "
                r"estimates are not calibrated to each crossing\.$"),
     "Разпределеният по OD трафик не съвпада със зададените стойности при: {ids}; "
     "оценките не са калибрирани по всеки участък."),
    (re.compile(r"^No baseline place-to-place OD path uses crossing\(s\): (?P<ids>.*); "
                r"supplied traffic there is not represented by the OD model\.$"),
     "Нито един базов OD маршрут между населени места не минава през участъци: {ids}; "
     "зададеният там трафик не е представен в OD модела."),
    (re.compile(r"^Traffic is unanchored for (?P<n>\d+) affected OD pair\(s\); "
                r"any numerical OD estimate excludes those flows\.$"),
     "Трафикът не е закотвен за засегнати OD двойки: {n}; всяка числова OD оценка изключва тези потоци."),
    (re.compile(r"^C2 sensitivity excludes population for settlements that could lose access within the speed "
                r"assumption range: (?P<names>.*)\.$"),
     "Чувствителността на C2 не включва населението на населени места, които може да загубят достъп "
     "в диапазона на допусканията за скорост: {names}."),
    (re.compile(r"^(?P<n>\d+) displaced settlement\(s\) lack OSM population tags \((?P<names>.*)\): "
                r"C5 excludes their population\.$"),
     "Населени места в полигона без OSM данни за население: {n} ({names}); C5 не включва тяхното население."),
]


def gap_bg(text: str) -> str | None:
    """Return the Bulgarian rendering of a known data-gap message, or None if it is not recognised."""
    if text in _EXACT:
        return _EXACT[text]
    for pattern, template in _PATTERNS:
        m = pattern.match(text)
        if m:
            return template.format(**m.groupdict())
    return None


def gaps_bg(gaps: list[str]) -> list[str]:
    """Aligned Bulgarian list; unrecognised entries keep their English text."""
    return [gap_bg(g) or g for g in gaps]


# Evidence kinds emitted by the feed adapters and operator actions (app/sources/*, engine.py).
KIND_BG: dict[str, str] = {
    "closure": "затваряне", "report": "сигнал от терен", "warning": "предупреждение",
    "exposure": "прогнозна експозиция", "inundation": "наблюдавано наводнение", "hazard_on_road": "опасност на пътя",
    "restriction": "ограничение", "incident": "инцидент", "planned": "планирано", "chronic": "дълготрайно ограничение",
    "aoi": "зона на картографиране",
}

# Fusion rules from app/fusion.py, keyed by their stable F-code.
RULE_BG: dict[str, str] = {
    "F1": "F1 запис за затваряне или потвърждение от оператор",
    "F2": "F2 наблюдавано наводнение или повреда на пътя + независим източник",
    "F3": "F3 единичен наблюдаван / официален признак за повреда",
    "F4": "F4 само ранно предупреждение или контекст",
    "F5": "F5 няма активни данни",
}

SOURCE_BG: dict[str, str] = {
    "Road agency (DATEX II)": "Пътна агенция (DATEX II)",
    "Flood extent (GFM / CEMS)": "Обхват на наводнение (GFM / CEMS)",
    "Operator": "Оператор",
}


def rule_bg(rule: str | None) -> str:
    m = re.match(r"^(F\d)\b", rule or "")
    return RULE_BG.get(m.group(1), rule or "") if m else (rule or "")


def group_bg(n: int) -> str:
    return f"{n:,}".replace(",", "\u00a0")
