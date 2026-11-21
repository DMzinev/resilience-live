> Historical specification (14 Nov 2026), kept unchanged because code comments cite its sections. Module names in §2 and Appendix A (`watcher.py`, `incidents.py`, stdlib server, `resilience-watch`) refer to the earlier prototype; the current layout is in [architecture.md](architecture.md).

# Resilience Watch: Multi-Hazard Indirect-Cost Engine

Technical proposal for CASSINI Hackathon 12, Challenge 2 (Space-enabled crisis response and civil resilience)
Event: 27-29 Nov 2026. Draft date: 14 Nov 2026. Pilot: Burgas south / Tsarevo.

Evidence labels used throughout: **[verified]** = checked against a source while writing this document, **[repo]** = stated in the repository README, **[unverified]** = plausible but must be checked in the first hours, **[assumption]** = a modelling choice the team owns.

---

## 0. Summary and decisions needed

**One-sentence pitch.** When a flood, fire or earthquake cuts a road or bridge, authorities see damage maps but not the *indirect* cost: people cut off from care, detour hours, closed services. Resilience Watch turns published hazard information into that number, in person-hours, automatically and with an honest uncertainty range.

**What "amenities" means in this proposal.** The team's working definition: *indirect costs of a hazard*, i.e. losses that arise without physical damage to the thing that is lost (people who cannot reach a hospital, trips that take longer, services that cannot operate). Repair and rebuilding cost are out of scope (direct cost). The challenge text itself does not use this word and does not define it [verified: public challenge text only asks to improve situational awareness, support emergency response and strengthen civil resilience], so state the definition on slide 2 of the pitch.

**Where the project stands (important).** The repository already contains most of the flood/bridge pipeline [repo]: OSM road network extract, Dijkstra routing to hospitals, person-hours from user-entered traffic, an incident state machine (suspected / reported / confirmed / reopened), an official-source watcher, and a replay of the Sept 2023 Tsarevo flood. This proposal is therefore a **gap plan**, not a restart. Section 3 lists what is new work for the hackathon weekend.

**Decisions needed from the team before Friday:**

| # | Decision | Recommendation |
|---|---|---|
| D1 | Headline metric | Person-hours (as already decided). Euro only if the user supplies a value of time. |
| D2 | Hazards in the demo | Flood (done), **fire (new, core)**, earthquake (stretch, clearly labelled as scenario). |
| D3 | AI agent role | Explains and prioritises from tool outputs. Never computes numbers (Section 6). |
| D4 | Fire replay event | Candidate EMSR738 (Bulgaria, 18 Jul 2024) or EMSR740 (Slavyanka, 24 Jul 2024). Verify products first (Section 5). |
| D5 | Scope of "new code at the hackathon" | Write down exactly which modules are new on Friday (Section 8), in case judges ask. |

---

## 1. Problem and value

Direct damage is counted after the event by municipalities. For the Sept 2023 Tsarevo flood, the eco-ministry report put damage at about BGN 38 million, and sources report two destroyed bridges affecting roughly 4,000 people [verified: Wikipedia summary citing 3e-news.net and BTA]. Those are direct-damage and exposure figures. Nobody published the *access* cost: how many people lost how many hours of access to emergency care, and which crossing matters most to restore first.

Literature is consistent on what indirect cost is and that it is hard:

- Network-risk work separates direct costs (cleanup, repair) from indirect costs (additional vehicle travel time and missed trips) [verified: Hackl et al., NHESS 2018].
- Indirect consequences depend on disruption duration and severity, the quality of alternative routes, traffic volume and composition, and time values [verified: Eidsvig et al., EGU22-2918].
- No widely accepted methodology exists, and delay cost is a non-linear function of travel time [verified: EGU2017-6253 abstract]. So the demo must show ranges and state assumptions, not a single "true" figure.

**Who uses it (audience-first, per earlier decision):** regional civil-protection and road-agency operators deciding which crossing to restore first and where to send supplies. Citizens are secondary.

---

## 2. What is already built [repo]

| Capability | Where (per README) | Note |
|---|---|---|
| Road network, 74 bridge crossings, settlements, hospitals for Burgas south | `data/burgas_south.json`, `build_network.py`, `network.py` | OSM-derived, bundled so Overpass is not called per request |
| Closure scenario: detour, people losing hospital access within T minutes, disconnected settlements, person-hours | `/api/infrastructure/scenario` | Person-hours use user-entered vehicles/day and occupancy |
| Incident lifecycle and evidence list | `incidents.py`, `/operations` | Satellite flags risk, a human confirms failure |
| Official-source watcher | `watcher.py` | Road-agency DATEX II, flood-extent GeoJSON (if configured), CEMS Rapid Mapping AOIs, GloFAS, Meteoalarm |
| Replay of 5 Sept 2023 + 13-day DATEX II record | `data/replay/` | Kiten bridge becomes "reported"; one closure duration is assumed |
| Fire and flood context | `hazards.py`, `ml.py`, `fire_ml.py` | EFFIS burnt areas, FWI, FIRMS, GloFAS, rule-based weather risk |
| Evacuation directions (advisory) | `hazards.evacuation_plan` | Straight-line, not road-routed |

**Key lesson already in the repo, confirmed independently:** CEMS activation EMSR693 (Tsarevo) has **no flood delineation**. The public API lists the single DEL product as "Not produced because of remote sensing limitations" even though a COSMO-SkyMed SAR scene of 8 Sept 2023 was acquired [verified: API response for EMSR693]. The activation reason text does say "The main road Tsarevo - Sinemoretz is closed" [verified]. Consequence: **the Tsarevo replay cannot depend on a satellite flood polygon.** It must be driven by reported closures (road-agency records, official statements), with satellite data used for flagging and context. This is a strength for the pitch: it is a documented case where the satellite product failed and operational data filled the gap.

---

## 3. Gaps and work packages

New work, in priority order. Effort in team-hours is a rough estimate for planning only.

| WP | Title | Why it matters | Est. |
|---|---|---|---|
| WP1 | Hazard adapter interface (flood, fire, earthquake) | Makes "multi-hazard" real, not a slide | 6-8 h |
| WP2 | `costs.py`: indirect-cost model with ranges | Currently cost logic is embedded in the closure scenario; the challenge story needs a clean, testable model | 6-8 h |
| WP3 | Service-access tiers beyond hospitals | Delivers the "amenities" idea (Section 4) | 4-6 h |
| WP4 | Demand layer: population and seasonal traffic | Tsarevo's summer population differs hugely from winter | 4 h |
| WP5 | AI analyst agent with deterministic tools | The "AI agent demonstrates how it works" part of the brief | 8-10 h |
| WP6 | Backtest and validation pack | Credibility with judges | 6 h |
| WP7 | Galileo role (design + small demo) | Challenge asks for Copernicus *and* Galileo | 3-4 h |

---

## 4. Indirect-cost model (WP2, WP3, WP4)

### 4.1 Taxonomy

| Cost component | Definition | Unit | Hazards |
|---|---|---|---|
| C1 Detour delay | Extra travel time for trips that still reach their destination | person-hours | all |
| C2 Access loss | People for whom time to a service moves from under T to over T minutes | people, plus person-hours of isolation | all |
| C3 Isolation | People in settlements with no route at all to a service | people × hours (reported separately, never as "infinite") | all |
| C4 Service outage | A service itself is closed (fire perimeter, damaged building) | service-hours | fire, earthquake |
| C5 Displacement | People evacuated or unable to occupy buildings | person-days | fire, earthquake |
| C6 Economic activity (optional) | C1-C3 multiplied by a user-entered value of time | EUR | all, only if supplied |

Headline = **C1 + C3 in person-hours**, with C2 and C4 shown as counts. C5 and C6 are secondary and clearly marked as assumption-driven.

### 4.2 Formulas

Let the road graph be `G`, with free-flow edge travel times `t_e`. For a scenario with closed edge set `X` (bridges and road segments), compute `G' = G \ X`.

```
Detour delay (C1) per origin-destination class k:
    ΔT_k = t'_k - t_k                      (minutes; only where a route still exists)
    C1   = Σ_k  trips_k × occupancy × days × ΔT_k / 60

Access loss (C2) for service tier s and threshold T_s:
    P_lost_s = Σ_i  P_i · 1[ t_is ≤ T_s < t'_is ]

Isolation (C3):
    P_iso_s  = Σ_i  P_i · 1[ no path from i to any facility of tier s in G' ]
    C3       = P_iso × duration_hours

Duration: user-entered, or from a source (e.g. DATEX II closure start/end).
```

These match the closure logic already in the repo [repo]; WP2 extracts them into `costs.py`, adds tiers and ranges, and makes them hazard-agnostic.

### 4.3 Service tiers (WP3)

| Tier | Facilities (OSM tags, check availability in the bundled extract) | Threshold T [assumption] | Weight |
|---|---|---|---|
| 1 Life-critical | `amenity=hospital`, `clinic`, ambulance/fire station (`emergency=*`) | 30 min | 1.0 |
| 2 Essential | pharmacy, school, supermarket, fuel, water/power sites | 45-60 min | 0.5 |
| 3 Community/economic | bank, post office, municipal office, public transport | 60+ min | 0.2 |

Weights and thresholds are **assumptions**, exposed as constants in one place (like `ml.FACTORS` in the repo). Do not present weights as empirical.

### 4.4 Demand layer (WP4)

- Population per settlement: OSM place tags are already used [repo]. Upgrade candidate: a gridded population layer (e.g. GHSL or WorldPop) [unverified: confirm licence and a quick download path before Friday].
- Seasonal multiplier for tourist settlements [assumption]: the Tsarevo coast hosts campsites and hotels in September; reports speak of over 4,000 tourists affected and over 100 evacuated from two campsites [verified: BNT and bne IntelliNews]. Provide a slider "permanent population / peak population" rather than a hidden constant.
- Traffic: no verified source for traffic counts on these roads yet [unverified]. Keep user-entered vehicles/day as the default, and add a clearly labelled "road class default" fallback.

### 4.5 Uncertainty

Run a small Monte Carlo (a few hundred draws) over duration, traffic, speed factors and occupancy. Report the median and P10-P90 range. This is cheap and directly addresses the "no accepted method" problem. Never show more digits than the range supports.

---

## 5. Hazard adapters and data sources (WP1)

### 5.1 Common interface

```python
class HazardFootprint:
    hazard: Literal["flood", "fire", "earthquake"]
    event_id: str                 # e.g. "EMSR738" or a DATEX II id
    observed_at: datetime         # observation time, NOT retrieval time
    source: str                   # provenance, with licence/attribution text
    geometry: GeoJSON             # polygons / lines / points, WGS84 lon,lat
    closed_edges: list[EdgeRef]   # derived: which network edges are unusable
    confidence: Literal["reported","modelled","assumed"]
    duration_hours: DurationEstimate   # value + source + range
    notes: list[str]              # limitations shown in the UI
```

Rules (these already match the repo's philosophy [repo]): missing data is "unknown", never "safe"; satellite data flags, a human confirms; every record keeps its evidence list.

### 5.2 Source table

| Source | Use | Access | Status |
|---|---|---|---|
| Copernicus EMS Rapid Mapping | Activations, AOIs, delineation and grading layers | Public JSON API, no auth: `rapidmapping.emergency.copernicus.eu/backend/dashboard-api/public-activations/?code=EMSR###` and `public-activations-info/?limit=` | [verified] returns data; product lifecycle REF, FEP, DEL, GRA, plus monitoring. Attribution required: "© European Union, Copernicus Emergency Management Service". Use the `rapidmapping.` host; the `mapping.` host was reported to return 404 for the API. |
| EFFIS | Burnt-area perimeters (WFS `nrt.ba.poly`), Fire Weather Index (WMS `mf010.fwi`) | Public | [verified via third-party client docs and repo]. EFFIS maps fires of roughly 30 ha or larger. |
| NASA FIRMS | Thermal detections (gap filler) | Key optional for Europe CSV | [repo] |
| GloFAS (via Open-Meteo) | River discharge forecast | Public | [repo] |
| Copernicus Data Space (STAC, Sentinel Hub, openEO) | Sentinel-1/2 footprints, NDWI/NBR statistics, SAR flood workflows | Account + OAuth for processing | [repo], docs [verified]. An openEO community example for SAR flood monitoring exists. |
| Road agency DATEX II | Closures and restrictions | `datasheet.api.bg` | [repo] |
| Meteoalarm | Warnings | Public | [repo] |
| Earthquake: USGS / EMSC feeds, ShakeMap | Magnitude, location, shaking footprint | Public feeds | [unverified] confirm endpoints and a Balkan example before building |
| OSM (Overpass / extracts) | Roads, bridges, services | Public, ODbL | [repo] |
| Third-party `copernicus-ems` Python package | Convenience client for Rapid Mapping GeoJSON | PyPI | [verified] exists; community package, "lists activations from 2023" only. Prefer plain `httpx` calls in your own code to avoid a dependency. |

### 5.3 Flood adapter (exists; refactor)

Input: DATEX II closure records first, flood-extent GeoJSON when available, CEMS AOI as a weaker signal. Because EMSR693 has no delineation, the replay uses closures. For generality, add a path where a CEMS or GFM flood polygon *is* available: closed edges = bridge or road segments intersecting the polygon (buffer 0-300 m; the repo uses 300 m for inundation proximity [repo]).

### 5.4 Fire adapter (NEW, core)

Candidates seen in the CEMS activation list [verified: list entries only, products not yet inspected]:

- **EMSR738**, "Wildfire in Bulgaria", event 18 Jul 2024, centroid about 27.79 E, 42.02 N, which lies in the same south-east region as the Tsarevo pilot.
- **EMSR740**, "Wildfire in the Slavyanka Mountain, Bulgaria and Greece", event 24 Jul 2024, 2 AOIs, 21 products. One delineation map shows 652.5 ha burnt at monitoring step 3 [verified: map PDF text].
- **EMSR822**, "Wildfire in Bulgaria and Republic of Serbia", event 26 Jul 2025.

**Task 1 for Friday evening:** pull the activation JSON for these three codes (query each code separately: a single fetch of the list endpoint does not return per-product detail) and choose the one with a delivered DEL/GRA product on roads and settlements that overlap the bundled network. If none overlaps Burgas south, either extend the OSM extract (re-run `build_network.py`) or choose the fire that overlaps the existing network.

Logic:
1. Closed edges = edges inside the burnt perimeter plus an assumed buffer [assumption: 0 m inside, a configurable smoke/safety buffer such as 500 m].
2. Duration from the monitoring sequence (first delineation to last monitoring), or user input.
3. C4: services (OSM points) inside the perimeter plus buffer are marked out of service.
4. C5: settlement population inside the perimeter plus buffer, times assumed evacuation hours.
5. Pre-event risk (optional, nice for the pitch): EFFIS FWI plus the existing rule-based fire risk, with the closure model run on "what if fire reaches here" for the top-3 high-consequence crossings. Label as scenario, not forecast.

### 5.5 Earthquake adapter (stretch)

A European earthquake with delivered grading products and clear road/building damage exists: EMSR648, Türkiye, 6 Feb 2023, M7.8, 20 areas of interest; by 10 Feb the team reported 53 maps and 4,042 buildings or blocks and 72 km of roads possibly damaged or destroyed [verified: CEMS bulletin]. Two honest options:

- **Option A (recommended, time-boxed):** run the *same engine* on one small AOI from EMSR648 to prove the adapter interface works on a different hazard and country. Requires a new OSM extract and graph build for that AOI (hours, not minutes). Caveat: it shows generality, not Bulgarian relevance.
- **Option B:** hypothetical M6+ scenario on the Burgas network: closed edges from an assumed shaking footprint and a simple bridge-fragility rule [assumption]. Must be labelled "hypothetical". Do not present as a prediction.

Include only if WP1-WP5 are done by Saturday evening.

---

## 6. AI analyst agent (WP5)

### 6.1 Principle

The repo currently runs local computation with no LLM at runtime [repo]. Keep that property for all numbers. The agent is an **orchestration and explanation layer** over deterministic tools. It must never invent, estimate or silently round a figure.

### 6.2 Tool contract

| Tool | Returns |
|---|---|
| `list_hazards(region, status)` | Active/recent incidents with evidence lists |
| `get_footprint(event_id)` | `HazardFootprint` (Section 5.1) |
| `run_scenario(closed_edges, duration, assumptions)` | C1-C5 with P10-P90, affected settlements, rerouted paths |
| `rank_crossings(hazard, top_n)` | Crossings ranked by modelled consequence |
| `compare(scenario_a, scenario_b)` | Differences, e.g. "restore bridge X first" vs "bridge Y" |
| `assumptions_report()` | Every assumed constant with source/owner |

### 6.3 Output contract

```json
{
  "headline": {"person_hours_p50": 0, "p10": 0, "p90": 0, "unit": "person-hours"},
  "top_settlements": [{"name": "", "population": 0, "status": "isolated|detour", "hours": 0}],
  "priority_actions": [{"action": "", "reason": "", "evidence_ids": []}],
  "assumptions": [{"name": "", "value": "", "owner": "team|user|source"}],
  "data_gaps": [""],
  "confidence": "low|medium|high",
  "narrative": ""
}
```

### 6.4 Guardrails (testable)

1. **Numeric check:** a validator extracts every number in `narrative` and fails the response if it does not appear in the tool outputs of the same run.
2. **No "safe" claims:** the validator rejects phrases such as "safe" or "no risk" for any area with a missing input.
3. **Evidence required:** every `priority_action` must cite at least one `evidence_id` that exists in the incident record.
4. **Operator confirmation:** the agent may propose "confirm closure of crossing X", but only an operator action changes status to `confirmed` (as in the repo's rule F1-F4 [repo]).
5. **Prompt-injection hygiene:** feed texts (DATEX II descriptions, news, CEMS reason text) are passed as quoted data fields, never as instructions.
6. **Failure mode:** if the agent or its API is unavailable, the dashboard still shows all numbers; only the narrative card is hidden.

### 6.5 Deployment

The live app is a small stdlib Python server on a free Render plan [repo], with no secrets in the browser. Keep the agent call server-side, key in environment variables, cache the narrative per scenario hash, and rate-limit it. For the pitch, record one successful run as a fallback in case the live API or Wi-Fi fails.

---

## 7. Galileo and the CASSINI toolkit (WP7)

**What CASSINI provides** (per the organiser guide for the 11th/12th editions [verified]): a prepared Copernicus data cube limited in geography and time, access to the Copernicus Data Space Ecosystem with training, a cloud IoT maker platform, GNSS receivers with built-in satcom, Arduino kits, an expert community, and a shared code repository. I found **no CASSINI-supplied algorithm** for indirect cost or network disruption. If a mentor offers one, ask for the name and licence; do not assume it exists.

**Honest role of Galileo.** Galileo does not give road-closure or traffic data. Credible uses, in order of strength:

1. **Authenticated positioning for field verification:** a responder or patrol confirms a crossing is impassable with a GNSS-stamped report. Galileo OSNMA authentication would prevent spoofed positions. This fits the "satellite flags, human confirms" loop. [unverified for the specific receivers in the CASSINI kit: check what the kit supports.]
2. **Alert output channel (design only):** Galileo's Emergency Warning Satellite Service is designed to let civil-protection authorities send authenticated alerts to a target area through navigation signals, using a Common Alert Protocol (CAP) message that is converted for the Galileo ground segment [verified: EC/CNES material]. Service declaration was planned for 2025 in 2023 material, and a 2025 slide still lists it as "under preparation" [verified]. Treat it as **not operational for our purposes**. A mock CAP message generated from a confirmed incident is a cheap and honest demo of the output side.
3. **Search and Rescue Return Link:** operational, but a distress-beacon service, not a planning input. Mention at most as context.
4. **Routing on GNSS traces:** not available to us as data (no open fleet traces). Do not claim it.

Do **not** say the app "uses Galileo" unless a specific feature does. The README already notes the prototype does not verify which constellation the browser uses [repo].

---

## 8. Architecture

```mermaid
flowchart LR
  subgraph Sources
    A[CEMS Rapid Mapping API]
    B[EFFIS / FIRMS]
    C[DATEX II + Meteoalarm]
    D[GloFAS / ECMWF]
    E[Earthquake feeds - stretch]
    O[OSM extract]
  end
  subgraph Adapters
    F[Flood adapter]
    G[Fire adapter - NEW]
    H[Quake adapter - stretch]
  end
  A --> F & G & H
  B --> G
  C --> F
  D --> F
  E --> H
  F & G & H --> I[HazardFootprint + closed edges]
  O --> J[Network graph + services + population]
  I --> K[costs.py - C1..C6 + Monte Carlo - NEW]
  J --> K
  K --> L[Incident store + operator confirm]
  L --> M[Agent tools - NEW]
  M --> N[AI analyst agent - NEW]
  K --> P[Operations console / map]
  N --> P
  L --> Q[Mock CAP alert - optional]
```

**New code on the weekend (write this down on Friday):** `hazard_adapters/` (interface, fire adapter, quake stretch), `costs.py`, service tiers in `build_network.py`, agent tools and validator, backtest pack. Existing modules are reused unchanged where possible.

---

## 9. Scenarios and validation (WP6)

### 9.1 Scenario pack

| ID | Hazard | Event | Driven by | Network | Purpose |
|---|---|---|---|---|---|
| S1 | Flood | Tsarevo, 5 Sept 2023 | Closures (DATEX II, official statements); CEMS AOI as weak signal | Burgas south (exists) | Main demo. Shows satellite gap and operational fallback |
| S2 | Fire | EMSR738 or EMSR740 (decide after Task 1) | CEMS delineation/monitoring + EFFIS | Burgas south or extended extract | Proves multi-hazard |
| S3 | Earthquake | EMSR648 small AOI, or hypothetical | CEMS grading, or assumed footprint | New extract | Generality (stretch) |

### 9.2 What can and cannot be validated

- **Cannot validate** the absolute indirect cost against a ground truth: none was published. State this openly.
- **Can validate** the physical layer:
  - closed edges match the reported closures (precision and recall against the DATEX II record and activation reason text);
  - affected settlements match press reports (e.g., four villages cut off because bridges were destroyed [verified: Sofia Globe via bizmedia]);
  - assumed duration is plausible: a temporary steel bridge on the Tsarevo-Ahtopol road was announced within about two days [verified: BNT, 7 Sept 2023]. Use this as a sanity anchor for the duration range, not as a measured value.
- **Can show** sensitivity: tornado chart of which assumption moves the headline most.
- **Do not compare** the indirect-cost figure to the BGN 38 million figure; that is a different quantity (direct damage).

### 9.3 Acceptance tests (agent-runnable)

1. Closing a known bridge in S1 changes at least one settlement from "detour" to "isolated" or increases hospital time, and the diff matches an independent recomputation with `networkx`.
2. Re-running a scenario with identical inputs gives identical C1-C3 medians (seeded Monte Carlo).
3. Removing all inputs for a source shows "unknown", never a zero or "safe".
4. Agent validator rejects a narrative containing a number absent from tool output.
5. Fire adapter on the chosen event returns at least one closed edge or service, or explicitly reports "no overlap" with the network.

---

## 10. Timeline (13 days to the event, then 48 h)

**Before the event (public commits, so the work is visible and compliant):**

- Days 1-3: Task 1 (inspect EMSR738/740/822 products; pick fire event); extend OSM extract if needed; decide D1-D5.
- Days 4-8: `HazardFootprint` interface; `costs.py` with unit tests; service tiers; population upgrade if a source is confirmed.
- Days 9-12: agent tools and validator on a mocked LLM; backtest pack for S1; demo script rehearsal; fallback recording.

**Hackathon weekend:**

- **Fri evening:** confirm scenario list and roles; rebase on the shared data cube (check what it contains).
- **Sat:** fire adapter live on S2; Monte Carlo ranges in the UI; agent narrative wired to the console; sensitivity chart.
- **Sun morning:** quake stretch only if everything else passes; polish; record fallback demo.
- **Sun pitch (target 3-5 min):** (1) problem in one sentence, (2) S1 replay: satellite polygon missing, closure record fills the gap, bridge confirmed, cost clock starts, (3) switch to S2 fire, same engine, (4) agent briefing with evidence ids and range, (5) ask: authorities' feedback and a data-sharing pilot.

**Roles** (from the repo's team guide [repo]): GIS (adapters, Sentinel), routes/networks (graph, tiers, Galileo note), cost model (`costs.py`, Monte Carlo), data/ML (validation, backtest), development (console, agent wiring), business/presentation (pitch, TAIKAI submission).

---

## 11. Risks and honest limitations

- **Free-tier hosting** sleeps and loses state on restart [repo]. Pre-warm before the pitch and keep the recorded fallback.
- **API and rate limits:** CEMS and Overpass can be slow; cache JSON locally and ship the replay data in the repo.
- **Model validity:** free-flow speeds, assumed traffic and assumed thresholds. Say so on the UI, as the existing app already does [repo].
- **Not an emergency service.** Keep the existing boundary statement [repo].
- **Fresh-code rule.** The organiser guide states that all code must be written at the hackathon or publicly available [verified: organiser application guide]. The repo is public with a visible commit history [verified], and every pre-event commit should be pushed publicly. Check the wording against the participant Terms and Conditions on TAIKAI, and prepare a one-line answer for "what did you build this weekend?" using the list in Section 8.
- **Third-party data licensing:** CEMS requires attribution; OSM requires ODbL attribution; follow each source's terms.
- **Earthquake stretch** can consume the weekend. It is optional by design.

---

## 12. Open questions to resolve in the first hours

1. Which of EMSR738 / EMSR740 / EMSR822 has delivered products overlapping the network? (Query each code separately.)
2. What exactly is in the CASSINI data cube (area, time range, layers)? Does it help with S1/S2?
3. Is there a usable, licensed gridded population source and a traffic-count source for Bulgarian roads?
4. Which earthquake feed and which small EMSR648 AOI, if S3 is attempted?
5. Do the CASSINI GNSS receivers support Galileo authentication (OSNMA)?

---

## Appendix A. Brief for a coding agent

Paste this into the coding agent's first message, together with the repository.

> You are extending the repository `resilience-watch` (Python standard-library server, Leaflet UI, OSM extract in `data/burgas_south.json`). Read `README.md` and `DESIGN.md` first.
>
> Goal: add a hazard-agnostic indirect-cost engine and an explainer agent, without breaking existing tests (`py -3 -m unittest discover -s resilience -p "test_*.py"` and the node tests listed in the README).
>
> Constraints: (1) missing data must be reported as unknown, never as safe or zero; (2) no fabricated records; (3) all numeric outputs come from deterministic code; the LLM only explains tool outputs; (4) every assumed constant lives in one module and is returned by an `assumptions_report()` function; (5) keep dependencies minimal; if you add one, justify it in the pull request; (6) never commit secrets; (7) CEMS and OSM attribution strings must appear in API responses and the UI.
>
> Tasks, in order, each with tests:
> 1. `hazard_adapters/base.py`: the `HazardFootprint` dataclass from Section 5.1 of `TECHNICAL_PROPOSAL.md`.
> 2. Refactor the existing flood/closure logic behind that interface with no behaviour change (existing tests must still pass).
> 3. `costs.py`: C1-C5 per Section 4, seeded Monte Carlo (P10/P50/P90), service tiers as constants.
> 4. Fire adapter: closed edges and out-of-service facilities from a burnt perimeter plus configurable buffer; fixtures from a real CEMS fire activation saved under `data/replay/`.
> 5. Agent tools and the output validator from Section 6; a mock LLM for tests; the real LLM call behind an environment variable, off by default.
> 6. Backtest script for S1 with precision/recall of closed edges and the sensitivity table; write results to `docs/backtest.md`.
>
> Definition of done: acceptance tests 1-5 in Section 9.3 pass; README gets a section describing new modules and their limitations; no claim in the UI or docs goes beyond what the tests demonstrate.

## Appendix B. Source list

- CEMS Rapid Mapping public API (EMSR693, activation list): `https://rapidmapping.emergency.copernicus.eu/backend/dashboard-api/`
- CEMS bulletin on EMSR648 (Türkiye earthquake): `https://e.copernicus.eu/CEMS_IB165`
- CEMS situational note on the Burgas flood: `https://mapping.emergency.copernicus.eu/news/flood-in-burgas-bulgaria/`
- CASSINI 12 challenges: `https://www.cassini.eu/hackathons/node/105`; organiser guide: `https://www.cassini.eu/hackathons/sites/default/files/2025-12/Application%20Guide%20April%20and%20November%202026_update%202025-12-02.pdf`
- Hackl et al., "Estimating network related risks", NHESS 18 (2018): `https://nhess.copernicus.org/articles/18/2273/2018/`
- Eidsvig et al., EGU22-2918: `https://meetingorganizer.copernicus.org/EGU22/EGU22-2918.html`
- EGU2017-6253, indirect cost of natural hazards in transport: `https://meetingorganizer.copernicus.org/EGU2017/EGU2017-6253.pdf`
- Boeing, OSMnx: `https://geoffboeing.com/share/osmnx-paper.pdf`
- Galileo EWSS: `https://www.unoosa.org/documents/pdf/icg/2023/ICG-17/icg17_wgb_20.pdf`; CNES poster: `https://cnes.fr/sites/default/files/2025-12/RTN-2025_Poster_61_Emergency_Warning_Satellite_Service.pdf`
- Tsarevo flood: Wikipedia "Floods in Bulgaria"; BNT 7 Sept 2023 (`https://bnt.bg/news/bulgaria-39s-southern-black-sea-coast-is-recovering-from-the-flooding-320880news.html`); bne IntelliNews 5 Sept 2023
- Repository: `https://github.com/DimMiz1/resilience-watch`
