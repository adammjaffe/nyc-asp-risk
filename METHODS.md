# Method

How the site turns public NYC data into a street cleaning schedule and a ticket risk for each side of each block.

## Data

| Source | NYC Open Data id | Used for |
|---|---|---|
| Street Centerline (CSCL) | `inkn-q76z` | Block sides (`l_blockfaceid` / `r_blockfaceid`), house number ranges, street codes, geometry |
| Parking Regulation Locations and Signs | `nfid-uabd` | Current signs with the sanitation broom symbol: days and hours of each cleaning window |
| Parking Violations Issued, FY2025–FY2027 | `m5vz-tzqv`, `9mwx-gamw`, `pvqr-7yc4` | Violation code 21 (street cleaning) tickets, and NYPD and DSNY tickets for every other violation, which show where an agent was |
| SweepNYC Street Cleaning | `c23c-uwsm` | Mechanical broom visits per street segment: share of scheduled cleaning days the broom came (shown, not used in the ticket risk) |
| NYC GeoSearch | (API) | Turning a typed address into a point, in the browser |
| DOT ASP suspension calendar (PDF, this year and next) | nyc.gov | Upcoming holiday suspensions; also added to the inferred suspension days |

Adjudication outcomes (`nc67-uf89`) are **not** used: a ticket that was later dismissed still shows an agent was on the block that day, which is what the model needs.

## Steps

1. **Block sides.** Each centerline segment has a left and right block face id. A block face can span several segments; we keep the union of house ranges and the longest segment's geometry.
2. **Schedules from signs.** Each broom sign is snapped to the nearest centerline segment within 60 ft whose street name matches the sign's `on_street`. The sign's recorded side of street (N/S/E/W) decides the left or right block face. Sign text is parsed into days and a time window. A block side takes its most common rule; if fewer than 80% of its signs agree, the site says the signs don't all agree.
3. **Tickets to block sides.** Borough comes from the violation precinct (county codes in the ticket data are unreliable). Street code + borough gives the centerline `b5sc`; the house number (Queens hyphenated numbers handled) and its parity pick the block side. About 85% of code-21 tickets match. Tickets are then kept only if they fall on one of that block side's scheduled days, within 30 minutes of its window.
4. **Suspension days.** Days with fewer than 15% of the usual citywide code-21 ticket count for that weekday are treated as suspended (holidays, snow). This recovers the official calendar well, including religious holidays.
5. **How often an agent comes**, per block side: see the next section. That share is the ticket risk shown, assuming an agent who comes tickets every car breaking the rule. No public data measures how many cars agents let go; if they let some go, the real chance is lower.

## How often an agent comes

Code: `pipeline/routes.py`.

**The question: in how many cleaning windows did a patrol agent visit this block side?**

A *window* is one scheduled, non-suspended cleaning day on one block side, from 30 minutes before the posted start to 30 minutes after the posted end. A *visit* is a window in which an NYPD or DSNY agent was on the block. A *no-ticket visit* is a visit in which no street cleaning ticket was written on that block side, probably because no car was breaking the rule.

1. **Start with the minimum.** Every window with a ticket had a visit. Call these the known visits, `K`, out of `N` windows.
2. **Rebuild agents' routes.** One agent's tickets in one day, for every violation code, are put in the order they were written. NYPD tickets carry the agent's id. DSNY tickets don't, but ticket numbers (without the last digit, a check digit) run in sequence on each handheld, so an unbroken sequence (no jump over 60, no step back in time) is one agent. Between two consecutive stops at most 10 minutes and 2,000 feet apart, at no more than 300 feet a minute, the agent is taken to have used the shortest street path.
3. **Count the no-ticket visits the routes find.** `U` is the number of windows in which a route goes past the block side and no ticket was written there.
4. **Test the routes on known visits.** For each known visit, ignore the tickets on that block side and rebuild the route from the agent's other tickets. `F` is the number of known visits where the route still goes past. The share found is

   `D = F / K` (equation 1)

5. **Scale up.** If routes find a share `D` of known visits, assume they find the same share of no-ticket visits:

   `no-ticket visits = U / D` (equation 2)

   `V = (K + U / D) / N` (equation 3)

   `V` is the visit rate: the number on the site.

**Steadying a single block side.** `F` and `U` are small on one block side, so 10 route-found windows from similar block sides are added to them. A share `q₀` of the 10 is ticketed: `F' = F + 10·q₀` and `U' = U + 10·(1 − q₀)` (equation 4). `q₀` is `F / (F + U)` pooled over block sides ticketed about as often (bands of `K / N` with edges at 3, 6, 10, 15, 20, 30 and 45%), times a precinct factor (actual ÷ expected `F` in the precinct, each plus 50). The weight 10 predicted `F` in alternate weeks best among 3 to 50. The code computes the same thing as `V = (K / N) ÷ (F' / (F' + U'))`.

**Block sides with few tickets.** With `K ≤ 5`, equation 3 is applied to the summed counts of all such block sides whose routes find a visit about as often (bands of `(F + U) / N` with edges at 2, 5, 10, 17 and 30%), then multiplied by a precinct factor, so the estimate reflects similar block sides nearby. The factor improved predictions for held-out weeks. The site shows a "Limited data" notice.

**Limits on the result.** `V` is never below the share of windows in which a ticket of any kind or a route puts an agent on the block side, and never above 100%.

**Range.** A 10th to 90th percentile range from the sampling error of the counts. For block sides with few tickets, the estimates of the groups on either side.

**Assumptions.**

- Between two close stops, the agent took the shortest path, and being on a street means being able to ticket on it.
- Routes find a no-ticket visit as often as they find a visit with a ticket. If routes are easier to rebuild around ticketed visits, `V` is too low; if harder, too high.
- The tickets used to rebuild routes include agents who weren't assigned to street cleaning that day. Leaving out agents with no street cleaning ticket that day changes the citywide figure by about one point.

**Results** (Jul 2024 to Nov 2026). Block sides had a street cleaning ticket in 10.7% of windows, and a ticket or a route puts an agent there in 16.4%. Routes find 20% of known visits (`D`), and 31% of the visits they find had a ticket. The estimated visit rate averages 32% of windows; the median block side is at 30%, and 36% of block sides use the limited-data estimate.

**Checks** (`pipeline/validate.py`). There is no record of no-ticket visits to test against, so these measure stability, not accuracy. Estimating every block side twice, from odd and from even weeks, gives a correlation of 0.87 and a median difference of 5 points; precinct medians differ by 1 point. Changing the 10-minute rule to 5, 15 or 20 minutes moves the citywide average between 32% and 35%.

**What this replaced.** Until December 21, 2026 the site used a check on blocks an agent had just walked past, and showed a median of 70%. That check picked blocks where the agent wrote nothing in passing, then read tickets from other times that day as the chance a visit finds a car. That made visits look far more common than the data supports.

## Sweeper visits

For each block side: distinct days the DSNY broom was logged on the segment(s), on the block's scheduled weekdays, divided by the number of such weekdays in the window, excluding days the brooms didn't run citywide (holidays, snow). The feed only logs real volume from late September 2024, so the window starts at the first day with at least 20% of typical weekday volume. The share is a lower bound if the GPS feed misses some trips.

## When the sweeper passes

SweepNYC visit times (since Sep 26, 2024) are counted in 15-minute slots on the block's own street segment(s), on its scheduled cleaning weekdays, relative to the posted window start (visits more than 30 minutes before or 3 hours after are dropped as belonging to other routes). Block sides with fewer than 10 logged passes pool the histograms of up to 8 block sides within ~800 m that share the same window start and a cleaning weekday (at least 3 needed); the site labels these as estimated. Historical only: no real-time sweeper positions are used.

## Fines and expected cost

The fine is the most common amount for "NO PARKING-STREET CLEANING" in Open Parking and Camera Violations (`nc67-uf89`) this year ($65 citywide); late penalties of $10–$60 come from the same data. Expected yearly cost on a block side = ticket risk × cleaning windows per year × fine.

## Patrols (pipeline/patrols.py, site/data/patrols.json)

No NYC dataset logs where parking enforcement patrols go (checked the Open Data catalog for patrol, traffic enforcement and agent datasets; NYPD Calls for Service and OATH summons data don't cover it). The ticket tables come closest: NYPD traffic agents (about two thirds of street-cleaning tickets) carry a stable agent id, and DSNY enforcement (the other third) carries its district command.

- A run ends after 45 minutes without a ticket. Output: agents and DSNY units out per cleaning day, tickets per agent-day, run length, and per precinct the agents per day, DSNY share and typical first and last ticket times.
- These are statistics about agents, not used in the ticket risk.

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

- The number assumes an agent who comes tickets every car breaking the rule. If agents let some cars go, real odds are lower.
- Block sides with signs that aren't in DOT's dataset, or whose tickets lack house numbers, are missing or under-counted.
- Snow and emergency suspensions are announced on the day and aren't in DOT's calendar; the site links to DOT's status page.
- Estimates describe the past ~2.4 years. Routes and enforcement change.
