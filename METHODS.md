# Method

How the site turns public NYC data into a street cleaning schedule and a ticket risk for each side of each block.

## Data

| Source | NYC Open Data id | Used for |
|---|---|---|
| Street Centerline (CSCL) | `inkn-q76z` | Block sides (`l_blockfaceid` / `r_blockfaceid`), house number ranges, street codes, geometry |
| Parking Regulation Locations and Signs | `nfid-uabd` | Current signs with the sanitation broom symbol: days and hours of each cleaning window |
| Parking Violations Issued, FY2025–FY2027 | `m5vz-tzqv`, `9mwx-gamw`, `pvqr-7yc4` | Violation code 21 (street cleaning) tickets |
| SweepNYC Street Cleaning | `c23c-uwsm` | Mechanical broom visits per street segment: share of scheduled cleaning days the broom came (shown, not yet used in the model) |
| NYC GeoSearch | (API) | Turning a typed address into a point, in the browser |
| DOT ASP suspension calendar (PDF, this year and next) | nyc.gov | Upcoming holiday suspensions; also added to the inferred suspension days |

Adjudication outcomes (`nc67-uf89`) are **not** used: a ticket that was later dismissed still shows an agent was on the block that day, which is what the model needs.

## Steps

1. **Block sides.** Each centerline segment has a left and right block face id. A block face can span several segments; we keep the union of house ranges and the longest segment's geometry.
2. **Schedules from signs.** Each broom sign is snapped to the nearest centerline segment within 60 ft whose street name matches the sign's `on_street`. The sign's recorded side of street (N/S/E/W) decides the left or right block face. Sign text is parsed into days and a time window. A block side takes its most common rule; if fewer than 80% of its signs agree, the site says the signs don't all agree.
3. **Tickets to block sides.** Borough comes from the violation precinct (county codes in the ticket data are unreliable). Street code + borough gives the centerline `b5sc`; the house number (Queens hyphenated numbers handled) and its parity pick the block side. About 85% of code-21 tickets match. Tickets are then kept only if they fall on one of that block side's scheduled days, within 30 minutes of its window.
4. **Suspension days.** Days with fewer than 15% of the usual citywide code-21 ticket count for that weekday are treated as suspended (holidays, snow). This recovers the official calendar well, including religious holidays.
5. **Model**, per block side, over non-suspended scheduled days:
   - `k` = cleaning days with at least one ticket, out of `n` scheduled days.
   - **Enforcement rate** `r`: beta-binomial, with a prior fitted (method of moments) to block sides in the same police precinct. Posterior mean `(k + α) / (n + α + β)`.
   - **Detection correction** `q`: a day with an agent but no illegally parked car leaves no ticket. Tickets per ticketed day follow a zero-truncated Poisson; solving its mean for λ gives `q = 1 − e^−λ`, the chance at least one car is parked illegally when an agent comes. The tickets-per-day mean is shrunk toward the precinct's mean with weight 3 days. `q` is floored at 0.3.
   - **Patrol rate** `p = r / q` (capped at 1).
   - **Ticket risk** `= p × 0.85`, the assumed chance that an agent who comes tickets a particular illegally parked car. The likely range uses the 10th–90th percentile of `r` and a catch rate of 75%–95%.
6. **Calibration.** The model is fitted on the first half of the period and compared with what happened in the second half. Block sides that look extreme in one period are less extreme in the next, so the top of the scale is pulled in using that out-of-time comparison (a monotone map in 20 bins).
7. **Limited data notice.** When a block side has 5 or fewer ticketed cleaning days (or the precinct prior carries ≥ 37.5% of the weight), the site shows a "Limited data" notice saying part of the estimate is borrowed from nearby blocks in the precinct, with the precinct's typical risk.

## Sweeper visits

For each block side: distinct days the DSNY broom was logged on the segment(s), on the block's scheduled weekdays, divided by the number of such weekdays in the window, excluding days the brooms didn't run citywide (holidays, snow). The feed only logs real volume from late September 2024, so the window starts at the first day with at least 20% of typical weekday volume. The share is a lower bound if the GPS feed misses some trips.

## Fines and expected cost

The fine is the most common amount for "NO PARKING-STREET CLEANING" in Open Parking and Camera Violations (`nc67-uf89`) this year ($65 citywide); late penalties of $10–$60 come from the same data. Expected yearly cost on a block side = ticket risk × cleaning windows per year × fine.

## Validation (fit on Jul 2024–Sep 2025, test on Sep 2025–Nov 2026)

| Predictor of each block side's share of ticketed cleaning days | Rank correlation | Mean abs. error |
|---|---|---|
| Block's own raw rate | 0.870 | 0.046 |
| Shrunk rate (model) | 0.863 | 0.044 |
| Raw rate, limited-data blocks | 0.683 | 0.019 |
| Shrunk rate, limited-data blocks | 0.640 | 0.021 |

Before calibration, the top decile predicted 45% and saw 35%; calibration (step 6) corrects this. Shrinkage lowers overall error slightly but does not improve ranking on limited-data blocks, where zero tickets over 100+ cleaning days is itself informative. That is why those blocks carry a notice rather than a confident number.

## Patrols (pipeline/patrols.py, site/data/patrols.json)

No NYC dataset logs where parking enforcement patrols go (checked the Open Data catalog for patrol, traffic enforcement and agent datasets; NYPD Calls for Service and OATH summons data don't cover it). The ticket tables come closest: NYPD traffic agents (about two thirds of street-cleaning tickets) carry a stable agent id, and DSNY enforcement (the other third) carries its district command. Ordering an agent's tickets by time rebuilds the route.

- A run ends after 45 minutes without a ticket. Output: agents and DSNY units out per cleaning day, tickets per agent-day, run length, and per precinct the agents per day, DSNY share and typical first and last ticket times.
- **Walk-past check.** A block lying between two consecutive tickets by the same agent on the same street, at most one block and 5 minutes apart, during that block's cleaning window, was passed by an agent. On FY2027 data (Jul–Nov 2026, ~6,000 such block-days) only **16%** of those block-days got a ticket, while the model's q (chance a patrolled block has at least one car to ticket) averages **0.70** on the same blocks. Looser rules (up to 6 blocks, 10 minutes) give 20%. So either far fewer patrolled blocks have an illegally parked car than the zero-truncated Poisson implies, or agents skip cars they pass (catch rate below 85%); ticket data can't tell those apart. Either way, agents pass by more often than tickets show. This is reported, not yet used in the risk estimate.

## Data latency

- Parking Violations Issued (block-level, used here) is refreshed monthly. The 2026-12-15 refresh ran through about 2026-11-25, so a ticket appears 3 to 7 weeks after it is written.
- Open Parking and Camera Violations (`nc67-uf89`) is refreshed daily and is near-complete about 4–5 days after issue, but it has only the precinct, not the street or house number.
- SweepNYC broom visits (`c23c-uwsm`) carry the time of the visit, but the published table is batched: on 2026-12-21 it ran only to 2026-10-31. DSNY's live SweepNYC map says it is not active, and no public GPS feed exists.
- No public real-time ticket or sweeper feed exists, so "ticket on your block" or "sweeper approaching" alerts can't be built from public data today.

## Known limits

- The 85% catch rate is an assumption; ticket data alone can't separate it from how many cars are parked illegally.
- Block sides with signs that aren't in DOT's dataset, or whose tickets lack house numbers, are missing or under-counted.
- Snow and emergency suspensions are announced on the day and aren't in DOT's calendar; the site links to DOT's status page.
- Estimates describe the past ~2.4 years. Routes and enforcement change.
