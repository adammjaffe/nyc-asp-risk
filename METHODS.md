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
   - **Ticket risk** `= p`: the chance an agent comes, which equals the chance a car left there during cleaning gets a ticket if an agent who comes tickets every illegally parked car. We don't assume a catch rate below 100%; nothing in public data measures one. The likely range uses the 10th–90th percentile of `r`.
6. **Patrol-rate recalibration** (replaces the patrol rate from step 5 when at least 1,000 walk-past block-days exist; see Patrols below). Each precinct gets a measured patrol rate `P`. Each block side blends `P` with its step-5 estimate by its evidence that agents come: `e` = ticketed days + walk-past days without a ticket, weight `e / (e + 2)`. A block side with no tickets and no walk-pasts keeps its low step-5 estimate. Risk `= patrol`. The "Limited data" precinct figure becomes `P`.
7. **Calibration.** The model is fitted on the first half of the period and compared with what happened in the second half. Block sides that look extreme in one period are less extreme in the next, so the top of the scale is pulled in using that out-of-time comparison (a monotone map in 20 bins). This is applied to the step-5 estimate before step 6.
8. **Limited data notice.** When a block side has 5 or fewer ticketed cleaning days (or the precinct prior carries ≥ 37.5% of the weight), the site shows a "Limited data" notice saying part of the estimate is borrowed from nearby blocks in the precinct, with the precinct's typical risk.

## Sweeper visits

For each block side: distinct days the DSNY broom was logged on the segment(s), on the block's scheduled weekdays, divided by the number of such weekdays in the window, excluding days the brooms didn't run citywide (holidays, snow). The feed only logs real volume from late September 2024, so the window starts at the first day with at least 20% of typical weekday volume. The share is a lower bound if the GPS feed misses some trips.

## When the sweeper passes

SweepNYC visit times (since Sep 26, 2024) are counted in 15-minute slots on the block's own street segment(s), on its scheduled cleaning weekdays, relative to the posted window start (visits more than 30 minutes before or 3 hours after are dropped as belonging to other routes). Block sides with fewer than 10 logged passes pool the histograms of up to 8 block sides within ~800 m that share the same window start and a cleaning weekday (at least 3 needed); the site labels these as estimated. Historical only: no real-time sweeper positions are used.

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
- **Walk-past check.** A block lying between two consecutive tickets by the same agent on the same street, at most one block and 5 minutes apart, during that block's cleaning window, was passed by an agent. On FY2027 data (Jul–Nov 2026, ~6,000 such block-days) only 16% of them got a ticket, while the zero-truncated Poisson `q` averaged 0.70 on the same blocks. Looser rules (up to 6 blocks, 10 minutes) give 20%.
- **What it implies.** On a cleaning day a block gets a ticket if an agent comes (chance `P`) and finds a car to ticket (chance `Q`): `r = P × Q`. On walk-past days the agent came, so the ticketed share there estimates `Q`, and `P = r / Q`. Across all 8 bins of `r`, the walk-past ticketed share is close to the block's usual daily ticket rate (e.g. 0.07 vs 0.07, 0.16 vs 0.16, 0.44 vs 0.52), so `P` is about 1 citywide (ratio 1.12, 90% interval 1.06–1.17, capped at 1). Agents come nearly every cleaning day on blocks they walk. Low-ticket blocks on routes are low because few cars break the rule, not because nobody checks.
- **In plain words, for one block side.** (1) Count cleaning days with a ticket, smoothed toward nearby blocks: say 8%. (2) The precinct's measured patrol rate: say 95% of cleaning days. (3) Count days with evidence an agent came: say 6 (5 ticketed, 1 walked past without a ticket). The weight on the precinct rate is 6 / (6 + 2) = 75%. (4) The old estimate from the block's own record, say 12%, gets the other 25%: 0.75 × 95% + 0.25 × 12% = 74% chance an agent comes. (5) That 74% is the ticket risk shown: the chance a car left there gets a ticket, if an agent who comes tickets it. Every result on the site shows these steps with that block's own numbers under "How this number was calculated".
- **Per precinct**, `P` = Σ usual rate / Σ walk-past tickets over that precinct's walk-past block-days, shrunk toward the city with 200 pseudo block-days and capped at 1. The range uses ±1.28 binomial standard errors on the ticket count.
- **Effect** (FY2027 test build): median risk went from 9% to 46%. By ticketed days: 0 days 2% → 2% (unchanged), 1 day 6% → 31%, 2–3 days 12% → 50%, 4–10 days 21% → 66%, over 10 days 37% → 79%. With the full 2.4-year history more blocks have evidence of visits, so more sit near their precinct's rate.
- **Limits.** Walk-pasts are found only between tickets, so they skew to busy routes. If agents let some illegally parked cars go, the walk-past share understates how many cars break the rule, and these risks are too high. Drivers who see an agent and move would make the walk-past share lower than `Q` and `P` too high. That is one reason `P` is capped at 1.

## Data latency

- Parking Violations Issued (block-level, used here) is refreshed monthly. The 2026-12-15 refresh ran through about 2026-11-25, so a ticket appears 3 to 7 weeks after it is written.
- Open Parking and Camera Violations (`nc67-uf89`) is refreshed daily and is near-complete about 4–5 days after issue, but it has only the precinct, not the street or house number.
- SweepNYC broom visits (`c23c-uwsm`) carry the time of the visit, but the published table is batched: on 2026-12-21 it ran only to 2026-10-31. DSNY's live SweepNYC map says it is not active, and no public GPS feed exists.
- No public real-time ticket or sweeper feed exists, so "ticket on your block" or "sweeper approaching" alerts can't be built from public data today.

## Best-spot finder (spot.html)

- **Candidates:** every block side with a street cleaning schedule whose map line is within the chosen walk of the destination (80 m per minute of walking).
- **Time free:** minutes until the next cleaning window that will actually be enforced, skipping DOT calendar holidays and suspensions (`rank.js`). A block side whose window is on now is excluded.
- **Ranking:** everything is in minutes of the driver's time. Score = days free × (minutes one day is worth) − 2 × one-way walking minutes. The default is 30 minutes per day: one more day without moving the car is worth a 15-minute walk each way (to the destination now, back to the car when you move it). Time to park is the same wherever you park, so it drops out. A slider sets the minutes per day (0 = closest spot wins, 120 = time free dominates). If the driver says when they'll next move, every block side free until then ranks first, closest first.
- **Drive:** the street centerline's `trafdir` gives one-way direction (`pipeline/streets.py`). On a one-way street a pass surveys both sides; on a two-way street only the side on the driver's right, since cars park with traffic. The drive visits the top 8 block sides in an order found by nearest-next then 2-opt and single moves, counting block sides passed on the way, and ends back at the destination. Search runs over (street segment, direction) so U-turns (600 m penalty) and left turns (25 m) are priced. Turn restrictions aren't in the City's data.
- **Not known:** which spaces are free right now (no public curb-occupancy data), and block sides without cleaning signs on file.

## Known limits

- The number assumes an agent who comes tickets every illegally parked car (no catch rate below 100%). If agents let some cars go, real odds are lower. The walk-past check can't separate how many cars break the rule from how many an agent lets go.
- Block sides with signs that aren't in DOT's dataset, or whose tickets lack house numbers, are missing or under-counted.
- Snow and emergency suspensions are announced on the day and aren't in DOT's calendar; the site links to DOT's status page.
- Estimates describe the past ~2.4 years. Routes and enforcement change.
