# Last Hour: evidence-led startup execution plan

Planning baseline: 23 November 2026. Horizon: 24 months, with a detailed first
12 weeks. This is a proposed execution plan, not a forecast, valuation, funding
commitment or claim of product-market fit. Targets below are decision gates,
not results already achieved.

## 1. The ambition and the product we should actually sell

Build a trusted analysis workspace for organizations estimating the indirect
consequences of disaster-related infrastructure disruption.

The first sale should not be "an AI disaster platform." It should be a
repeatable, reviewable assessment: which journeys and services become
unreachable, how long disruption lasts, what can defensibly be valued, which
assumptions change the conclusion, and what evidence remains missing.

The potential large-company outcome depends on repeatable customer value,
retention, distribution and defensible data rights. A billion-dollar valuation
is not an engineering milestone and cannot be promised. We should optimize for
paid decisions supported by credible analysis, not a target valuation.

### Recommended first customer segment

Start with engineering and risk consultancies producing infrastructure
disruption assessments for road owners, utilities and public authorities.
These organizations are a proposed initial segment, not validated customers.

| Role | Need to validate in interviews |
|---|---|
| Working analyst or transport economist | Reduce manual network modelling and reconcile assumptions across spreadsheets |
| Technical reviewer | Reproduce a result and challenge its baseline, methods and exclusions |
| Head of consulting or risk practice | Deliver more defensible assessments without proportional analyst hiring |
| Infrastructure owner or public authority | Compare restoration choices and justify decisions to stakeholders |

Utilities, logistics operators, insurers and reinsurers are adjacent segments,
not simultaneous launch markets. Insurance loss assessment additionally needs
policy terms, insured interests and claims evidence that the app does not have.
Do not present modelled travel or access impacts as claim amounts.

This broadens the original authority-first audience at the user's direction.
Citizens remain secondary; a consumer app is not the first business.

## 2. Where the product stands

The [technical proposal](technical-proposal-baseline.md) is the historical
specification. The [assessment](proposal-assessment.md) preserves deviations and
limitations; it is not a current certified readiness score.

| Existing capability | Useful foundation | Remaining commercial limitation |
|---|---|---|
| Flood and fire adapters, bundled Bulgarian regions | Reproducible scenario work without live-feed dependence | Geography and source coverage are limited; derived closures need verification |
| C1 detours and missed trips | Fixed-baseline OD allocation and explicit unserved demand | Population-weighted OD shares and traffic defaults are not observed demand |
| C2 service access and C3 isolation | Separate access and wall-clock exposure measures | Facility type, capability, availability and population coverage can be incomplete |
| C4 facilities and C5 footprint exposure | Identify mapped facilities and settlement points in a buffered footprint | These proxies do not establish real service failure or evacuation |
| C6 optional monetary valuation | Explicit value-of-time conversion of C1 only | Not total disaster loss, business interruption or an insurance valuation |
| Repair comparisons | Existing options, assumptions and conditional comparisons | Tsarevo reference values and broader valuation assumptions need case-specific review |
| Deterministic analyst | Grounded explanations and guarded optional LLM output | Guardrails do not prove economic validity or guarantee an LLM makes no misleading claim |
| Run manifests and bounded caches | Traceable inputs and repeatable computation | Full audit packages, data lifecycle and organizational review workflows remain work |
| EU deployment configuration | Frankfurt configuration and a self-hosted deployment path | Residency, backups, subprocessors, identity and contracts still require verification |

The named `Last_Hour_Project_Description_Final.docx` was not available in this
checkout or the session files when this plan was written. Its contents have not
been inferred. Reconcile it with this plan when the document becomes available.
Three other planning documents supplied on 23 November support the narrower
flood/road-recovery demonstration: show the cost of delay, compare restoration
choices, keep emergency access separate from money, and distinguish satellite
exposure from confirmed road closure. They are not empirical validation or
substitutes for the unavailable document.

## 3. Non-negotiable economic boundaries

Keep these rules in the code, reports, demonstrations and sales material.

1. Separate physical damage and reconstruction cost from indirect effects.
2. Keep active travel delay, lost access, wall-clock isolation, facility outage
   and footprint exposure separate. Equal-looking units do not establish that
   the components can be added.
3. Treat missed trips as unvalued loss unless an explicit, reviewed demand and
   welfare model supports a valuation. No travel does not mean no harm.
4. Distinguish an event scenario from an annual risk measure. Do not calculate
   annual expected loss without defensible event probabilities and dependence.
5. Do not equate population at settlement points with people physically present,
   displaced, evacuated or unable to work.
6. Do not equate a mapped clinic, hospital, fire station and ambulance station
   with interchangeable medical capacity. The current tier is an assumption;
   operational suitability needs additional evidence.
7. Show missing traffic, population, baseline paths and unavailable facilities.
   Numeric subsets are not complete totals or validated lower bounds.
8. Keep monetary price year, currency, geography, appraisal purpose and source
   visible. Do not imply that a generic value of time is locally calibrated.
9. Review overlap before adding isolation, logistics, business interruption,
   supply-chain and welfare losses. Costs to one organization can be transfers
   rather than net social losses.
10. Describe P10-P90 as assumption sensitivity until a justified probabilistic
    model and independent evidence support stronger interpretation.

## 4. Depth roadmap: improve the existing workflow

### A. Inputs and the counterfactual

Make each analysis explicit about the geography, period, unaffected baseline,
closure evidence, population vintage, traffic counts and relevant users.
Retain a source and owner for each override. Separate closure observations from
derived proximity assumptions and from hypothetical analyst scenarios.

Deepen the current adapters rather than adding new hazards first. Require
meaningful unknown/no-overlap distinctions and test coordinate systems,
timestamps, geometry boundaries, incomplete feeds and changed replay files.
Updating a source must invalidate every dependent cache.

Delivered: every scenario response carries `closure_evidence`, which labels each
closed crossing observed (closure record or operator confirmation), derived
(observed hazard at the road, or inside a mapped hazard extent) or assumed
(early warning only, safety buffer only, or analyst-selected). Analyst crossing
lists are now labelled as what-if or historical reconstructions instead of
reported road-agency closures. Assumed closures raise a data gap, show in the
scenario report and add a review checklist item (see `docs/cost-model.md`).
Each such scenario is also rerun on the evidence alone (no buffer, or no
assumed closure) and reports the share of every base value that rests on the
assumed closures; on EMSR738, 68.2% of C2 and 49.5% of C3 rest on the 500 m
buffer. Uploaded footprints get the same rerun. Operators' reports can now
confirm a closure or reopen a crossing, each with a source, owner and
observation time (on scenarios and uploaded footprints); the closure class, map,
reruns, brief and review checklist follow the reports, and review packages
pin them. Still open: any check of the reports themselves (a report is a
statement the reviewer must keep, not an independent observation).

### B. C1 demand and transport effects

Expose OD coverage, omitted populated nodes, count-assignment residuals,
unserved demand and the distinction between modelled shares and observations.
Use customer-supplied counts before road-class assumptions where available.

Delivered: per-crossing count reconciliation, unserved demand and an
`od.coverage` block that states the modelled share of places and population
and names omitted settlements the closure cuts off or delays (lower bound;
their trips are not in C1), shown in the scenario report and C1 explanation and
raised in the review checklist (see `docs/cost-model.md`). Road-class default
traffic now anchors at each closed crossing instead of being spread over all
place pairs, which had understated road-class C1 and missed trips. Added opt-in
multiplicative IPF count calibration (`calibrate_counts=true`) on the fixed
no-closure baseline, leave-one-out traffic validation and bounded gravity-beta
calibration (`POST /v1/calibrate/traffic` with `low_power_warning` when fewer
than 3 crossings have baseline OD paths), plus a top-level `evidence_ledger`
on scenarios and repair comparisons summarizing observed/derived/assumed/unknown
counts, closure shares and up to 3 sensitivity-ranked leverage actions. Still
open: external validation against held-out real-world AADT / OD surveys and
lifting the 50-place cap with evidence that it changes decisions.

Next, validate traffic allocation against held-out counts. Compare methods on
the same fixed baseline; do not silently renormalize away blocked trips.
Only add freight classes, time-of-day demand or congestion after a pilot
supplies the data and a reviewer approves the interpretation.

### C. C2-C5 access and service consequences

Use the same open-facility graph for component values, settlement explanations
and maps. Include facility closures, not just road closures. Surface small
travel-time changes that cross an access threshold.

Extend the existing detail views with coverage and facility-specific evidence.
A future capacity-aware assessment must distinguish reachability from a
facility's actual ability to serve demand. Do not add capacity numbers without
a source.

Delivered: every modelled service tier lists each settlement that crosses its
access threshold, with before/after minutes, the new nearest open facility and
smallest change first (`threshold_crossings`, see `docs/cost-model.md`). The
scenario report shows the list and the C2 explanation names the smallest
crossing; the review checklist asks for local confirmation of travel times near
the threshold. Still open: calibrated thresholds and capacity evidence.

### D. Existing comparison and sensitivity tools

Make every recommendation conditional on its named objective, input completeness
and assumptions. Show ties, excluded losses and conditions that reverse the
ranking. Maintain separate operational and economic views.

Prioritize multi-assumption stress testing of existing options over new
optimization algorithms. Restoration sequence optimization comes later, only
after its cost objective, resource constraints and unserved demand are
defensible.

Delivered: a one-at-a-time ranking stress test at the team band edges, plus
switching values for each assumption over its full valid input range, with the
smallest one named as the critical switch (see `docs/cost-model.md`,
`ranking_stress_test`), and a joint stress test that draws all assumptions
together inside their bands, re-runs the full comparison per draw, and reports
each option's share of draws, regret and the lowest-P90-regret option
(`joint_stress_test`), repeated with related assumptions moving together
(`joint_stress_test.linked`: valuation rates, seasonal traffic and population,
works durations; common random numbers so differences come from the linking).
Still open: dependence estimated from data rather than the two extremes, and
calibrated bands from local data.

### E. Reproducibility and analyst review

Produce a review package containing the scenario inputs, source references,
network and code versions, assumptions, exclusions, outputs and sensitivity
settings. An independent analyst should be able to rerun it without the original
author explaining undocumented steps.

Delivered (first version): the comparison card and the S1, S2 and
single-crossing scenario reports export a review package, and
`scripts/rerun_review.py` reruns it offline and reports match, mismatch with
field paths, tampered or not reproducible offline (see `docs/cost-model.md`,
"Review packages"). Each package carries a bilingual reviewer checklist derived
from the stored output, protected by its own checksum, and blank sign-off
fields that the verifier echoes but does not authenticate. Live-incident
scenarios pin the incident record and closed crossings in a checksummed
`source_snapshot`, so they rerun offline after the feed has moved on. A
deployment key (`REVIEW_SEAL_KEY`) adds an HMAC-SHA256 seal over the request,
metadata and digests; `--require-seal` rejects packages it does not verify.
Digests now survive browser and `jq` re-saving, which had made every
UI-downloaded compare package verify as tampered. Still open: per-reviewer
signatures with asymmetric keys, a signed sign-off, and key rotation records.

Keep explanations downstream of deterministic calculation. Preserve unknown
values. Scope caches to the actual network, source revision, inputs and selected
explanation provider. Return isolated copies so one caller cannot mutate another
caller's result.

## 5. Phase gates

Timing is a planning guide. If a gate fails, stop expansion and address the
failure rather than automatically moving to the next phase.

| Phase | Proposed timing | Deliverable | Exit gate |
|---|---|---|---|
| 0: reliable demonstrator | Days 1-14 | Consistent existing features, repeatable offline demonstration, honest claims | Critical correctness regressions covered; no known contradictory figures across API, briefing and UI in the acceptance scenarios |
| 1: problem and data validation | Weeks 3-6 | Discovery evidence and scoped design-partner agreements | At least 5 of 15 qualified interviews confirm the same costly workflow; 3 partners can provide usable data and a named reviewer |
| 2: paid pilot candidate | Weeks 7-12 | Reviewed assessments and reproducible report packages | At least 2 paid pilots or equivalent documented procurement commitments; reviewers accept the scope and exclusions |
| 3: production pilot | Months 4-6 | Operationally supported, isolated customer deployments | Restore drill, access review and incident exercise complete; at least 2 customers repeat the workflow without founder-led modelling |
| 4: repeatable product | Months 7-12 | Standard onboarding, contracts, pricing and support | Multiple organizations buy substantially the same product; delivery hours per assessment decline without lowering review quality |
| 5: justified expansion | Months 13-24 | Additional regions or adjacent buyers supported by evidence | Retained customers, sustainable unit economics, transferable validation and a distribution channel that does not depend only on founders |

## 6. Detailed first 12 weeks

Roles below are responsibilities, not claims about current staffing. One person
can cover multiple roles, but the model author should not be the sole reviewer.

| Week | Engineering and evidence work | Customer work | Acceptance evidence / owner |
|---|---|---|---|
| 1 | Publish verified work; reconcile API, caches, settlement outputs and source revisions | Define one assessment job and buyer hypothesis | Regression results and change log / engineering |
| 2 | Repeat S1/S2 offline runs; inventory all assumptions and unsupported claims | Prepare an interview guide and a realistic sample deliverable | Reproducible demo and limitations register / model lead |
| 3 | Define customer data templates and coverage checks using existing scenario inputs | Conduct the first 5 problem interviews, avoiding feature-led demos | Actual workflow, decision, data, time and budget evidence / founder |
| 4 | Test baseline routing and closure handling independently on supplied examples | Complete 10 further qualified interviews | One repeatable problem and documented objections / founder and reviewer |
| 5 | Add the highest-value input validation and missing-data fixes revealed by partners | Agree data rights, review scope and pilot success measures | Signed or otherwise documented pilot scope / commercial lead |
| 6 | Run partner data in advisory shadow mode; report discrepancies instead of tuning them away | Compare output to each partner's current assessment method | Paired baseline results and discrepancy log / analyst |
| 7 | Deepen OD residual and sensitivity interpretation; preserve held-out cases | Test bounded paid-pilot offers | Willingness to pay for a deliverable, not praise for a demo / founder |
| 8 | Build or refine the reproducible assessment package and review checklist | Deliver the first reviewed assessment | Another analyst reruns it and identifies all material assumptions / reviewer |
| 9 | Implement deployment-specific identity, access and retention requirements | Complete procurement and deployment questionnaires honestly | Access matrix and data-flow review / operations |
| 10 | Run backup restoration, failure recovery and representative load tests | Test onboarding without live founder assistance | Measured restoration time and customer task completion / operations |
| 11 | Fix the leading sources of rework and analysis disagreement | Ask for a second assessment or repeat engagement | Repeat use and measured analyst time saved / product lead |
| 12 | Decide what to stop, standardize or continue | Review paid conversions, delivery effort and objections | Written gate decision: proceed, narrow, or pause / founders and reviewer |

The CASSINI event on 27-29 November is a demonstration and learning milestone.
It is not a substitute for the customer, validation or production gates.

## 7. Validation programme

### Three different questions

**Computational correctness:** does the implementation calculate its stated
model? Use independent graph recomputation, conservation checks, known edge
cases and repeatability tests.

**Empirical validity:** do its inputs and predictions match independent evidence?
Compare with observed closures, traffic, service availability and durations.
Keep assumptions separate from observations and document missing ground truth.

**Decision usefulness:** does the result improve a real assessment or decision?
Measure analyst effort, reviewer rework, clarity of uncertainty and whether a
customer repeats the workflow. A correct equation alone does not establish this.

### Proposed validation set

Begin with the existing Tsarevo and EMSR738 replays, retaining their limitations.
Recruit partner cases until there are at least six usable cases across two
regions, including both flood and fire. This is a target, not a claim that the
data currently exist.

Include closures with a usable detour, total disconnection, shared corridors,
closed facilities, missing population, zero supplied traffic, absent baseline
paths, no overlap and incomplete source coverage. Reserve cases for independent
hold-out review; do not tune and report performance on the same cases.

For every case, retain an evidence ledger: source, licence, observation time,
capture time, resolution, exclusions, reviewer and known conflicts. A published
map is not automatically ground truth for road passability or actual loss.

### Proposed quality gates

| Measure | Initial gate | Important qualification |
|---|---|---|
| Reproducibility | All release acceptance cases reproduce from versioned inputs | Matching input hashes alone does not establish identical software |
| Cross-output consistency | No contradictions among components, affected settlements and briefing in acceptance cases | Passing cases do not prove completeness of all inputs |
| Calculation checks | Exact graph reachability agreement; explicit numeric tolerances for rounded outputs | Validate against an independently implemented method |
| Monetary traceability | Every valued component has a stated basis, source and exclusion boundary | Do not fill absent evidence with a market-sounding default |
| Analyst usefulness | Target at least 50% less active preparation time on comparable pilot assessments | Measure paired tasks, reviewer rework and onboarding time |
| Uncertainty interpretation | Reviewers can identify what the range includes and omits | No confidence-interval claim without empirical justification |
| Release discipline | Known critical correctness failures block publication | Do not redefine a failing test to preserve a preferred result |

Do not aggregate these into a single scientific accuracy score.

## 8. Reliability, speed and EU deployment

Measure calculation latency separately from upstream publication delay and cold
start. A fast calculation cannot make delayed observation data real-time.

Proposed pilot targets on a documented reference machine: uncached supported
scenario P95 below 5 seconds and cached response P95 below 1 second at the agreed
pilot concurrency. Record graph size, scenario size, draw count, cache state,
memory and failure rate. These are targets, not current performance claims.

Use the current offline mode for resilience rehearsals. Exercise unavailable
feeds, unavailable databases, malformed data, cancelled requests, cold restarts
and failed LLM calls. Errors must remain visible; stale data must not appear
fresh.

Before accepting customer-sensitive data:

1. Identify every processor, subprocessor, region, backup location and transfer.
2. Select a durable deployment rather than relying on expiring free databases.
3. Introduce attributable operator identities and least-privilege access suitable
   for the deployment; a shared key is not individual accountability.
4. Decide on single-customer isolation first unless validated demand requires
   multi-tenancy. Do not imply the current app is already tenant-isolated SaaS.
5. Review raw-payload access, free-text fields and retention across every table.
6. Encrypt data in transit and at rest using documented platform controls; test
   restore and key-rotation procedures.
7. Keep external LLM processing off unless explicitly enabled for an approved
   provider, data class and contractual arrangement.
8. Obtain qualified legal and data-protection review of the actual service.

Frankfurt hosting alone is not proof of EU sovereignty or GDPR compliance.
The existing hash chain is not proof of operator identity or resistance to an
administrator rewriting storage.

Set a pilot availability objective only after measurement, initially considering
99.5% with stated support hours. Raise it, and consider contractual SLAs, only
after redundancy, alerting and recovery are demonstrated and funded.

## 9. Commercial model and pricing experiments

Sell a bounded analysis outcome first, then recurring use. Avoid free bespoke
engineering disguised as product validation.

| Offer hypothesis | Included scope | What must be learned |
|---|---|---|
| Paid assessment pilot | Agreed region, event/scenarios, data quality review, reproducible report and review session | Whether the customer pays for the result and provides necessary data |
| Analyst workspace subscription | Repeated assessments, saved assumptions, reproducibility and review workflow | Repeat frequency, seat/workspace value and support load |
| Enterprise deployment or API | Defined processing volume, deployment controls and integration support | Procurement burden, isolation requirements and delivery economics |

Set pilot prices through interviews and controlled quotes for comparable scope.
Record price, included work, buyer authority, procurement stage, objections and
conversion. Do not publish a market price or revenue forecast before observing
actual transactions.

Track hosting, external processing, data licences, onboarding, modelling support
and review time per account. A software subscription with recurring bespoke
analysis may have service-business economics. Separate the two honestly.

At renewal, test whether customers retain the product without discounts or
founder intervention. Annual contract value alone is not evidence of healthy
unit economics.

## 10. Distribution and defensibility

Begin with direct founder-led discovery and delivery to the selected segment.
Then test consultancies, infrastructure associations and data/integration
partners as channels. Track qualified opportunities and paid conversion, not
conference contacts or registrations.

The defensible asset should become the validated workflow: licensed regional
data preparation, transparent economic methods, reproducibility, review history
and integration into customers' recurring assessment process.

Public Copernicus and OSM data are not an exclusive moat. A generic LLM is not
one either. Customer data improve the product only where contracts permit it;
never pool confidential customer inputs or use them for training by default.

Expand into one adjacent region or buyer segment at a time. Require compatible
data rights, an independent reviewer and a repeatable assessment job. Do not
label a ported interface as a validated new market.

## 11. Team, runway and funding

Initially cover four responsibilities: product/customer discovery, software and
operations, transport/economic modelling, and independent review. Use fractional
specialists where necessary rather than hiring ahead of evidence.

Maintain a monthly operating budget with committed cash, cloud/data costs,
contractor fees and paid delivery time. Model conservative, expected and
expansion scenarios from actual costs and signed work. No budget or available
funding has been verified in this plan.

Use grants or competitions to fund clearly bounded evidence and infrastructure,
not as proof of customer demand. Raise outside capital against demonstrated
milestones: repeatable paid use, independent validation, acceptable delivery
economics and a credible distribution path.

Do not expand headcount or sales geography solely because the prototype is
impressive. If pilots cannot supply data or do not repeat, narrow the offering
before adding engineering.

## 12. Risks and explicit stop conditions

| Risk | Early signal | Response / stop condition |
|---|---|---|
| Buyer does not own a meaningful recurring decision | Interviews lead only to general interest | Narrow or change the assessment job before building more features |
| Missing traffic or service evidence dominates results | Rankings reverse across plausible assumptions | Sell transparent scenario exploration, not calibrated loss estimates |
| Double counting or invalid valuation | Reviewer cannot reconcile component boundaries | Block aggregate monetary claims until the method is resolved |
| Product remains consultancy-heavy | Every pilot needs different code and weeks of support | Standardize or price as a service; do not call it scalable SaaS |
| Public-sector sales exceed available runway | Procurement progresses without commitments | Use a bounded consultancy channel or adjust burn; do not count pipeline as revenue |
| Exposure is mistaken for actual harm | Users read footprint population as displacement | Fix labels and review workflow before expanding distribution |
| Data or operational controls are insufficient | No tested restoration or attributable access | Keep the deployment non-sensitive and advisory |
| Competitive differentiation is weak | Buyers can reproduce the value with current tools at low cost | Test a narrower advantage; stop unrelated feature expansion |

## 13. What not to build yet

No new hazard category, citizen social network, broad digital twin, autonomous
closure confirmation, generative monetary estimator, unsupported annual-risk
dashboard or global geography expansion merely to make the demo larger.

Do not reintroduce exact restoration optimization until its objective includes
the relevant losses and assumptions. Do not build a large integration catalogue
before two customers need the same integration.

Keep enhancements inside the existing scenario, comparison, evidence,
explanation and review workflow until customers demonstrate another need.

## 14. Operating cadence and release discipline

Weekly: review one customer problem, one discrepancy case, the highest-risk
assumption, delivery effort and the next measurable gate. Keep a short decision
record with what changed and why.

Monthly: review paid conversion, repeat assessments, analyst time saved,
reviewer rework, data coverage, incident history, infrastructure costs and
support time. Do not substitute downloads, model count or lines of code.

Quarterly: decide whether to deepen, expand, pause or stop a product hypothesis.
Retain rejected approaches and evidence so a new agent does not repeat them.

For every release, preserve both checkouts' work, fetch remote changes, review
the diff, run the relevant regressions and publish without force-overwriting
others. A Git push does not prove deployment or update Antigravity's checkout.
Verify those states separately. Keep the historical proposal unchanged and
record material deviations in the assessment and current model documentation.

This plan creates no automation, deployment, customer outreach or spending
commitment. Those actions require their own execution decisions.
