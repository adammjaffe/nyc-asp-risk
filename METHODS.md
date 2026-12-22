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
3. **Tickets to block sides.** Borough comes from the violation precinct (county codes in the ticket data are unreliable). Street code + borough gives the centerline `b5sc`; the house number (Queens hyphenated numbers handled) and its parity pick the block side. **If the ticket says the car was "opposite" that house number** (`violation_in_front_of_or_opposite` = `O`, 23% of tickets), it goes to the block side across the street. About 85% of code-21 tickets match. Tickets are then kept only if they fall on one of that block side's scheduled days, within 30 minutes of its window: 96% do on block sides with more than 10 ticketed days (see [Checking the signs against the tickets](#checking-the-signs-against-the-tickets)).
4. **Suspension days.** Days with fewer than 15% of the usual citywide code-21 ticket count for that weekday (its median over the whole period) are treated as suspended (holidays, snow). This recovers the official calendar well, including religious holidays.
5. **How often an agent comes**, per block side: see the next section. That share is the ticket risk shown, assuming an agent who comes tickets every car breaking the rule. No public data measures how many cars agents let go; if they let some go, the real chance is lower.

## Block sides without a usable sign

Code: `pipeline/schedules.py`. Step 2 above places a sign by its coordinates. That leaves 3,378 more block sides whose rule can be worked out another way.

**Signs without coordinates (871 block sides).** About 5% of cleaning signs have no coordinates, but still name the street, both cross streets and the side. Where those point to a block side, the sign is used as usual. On signs that do have coordinates, this gives the same days and start time as the site in 97% of cases.

**Tickets (2,507 block sides), labeled "Based on tickets, check the sign".** Agents type the sign's days and hours on each street cleaning ticket. A block side gets a schedule when:

1. it has 6 or more days with a street cleaning ticket;
2. more than 80% of its tickets carry the same hours, for a window of 3 hours or less, and were written inside it (which also settles AM or PM);
3. at least 80% of the tickets that list days show the same pattern, such as "two days, three apart", and placing it in the week covers at least 80% of the ticketed days.

*Check against signs.* Run on 37,870 block sides that do have a sign, this gives exactly the sign's days and hours on 99.2%.

*Could these be tickets for another rule, such as No Standing?* Unlikely. Only violation code 21, "No Parking (street clean)", is used; No Standing (14) and No Parking (20) have their own codes. DSNY's sweeper log also has the broom on the street segment at the inferred days and hours (10 or more passes) for 72% of these block sides, against 97% of those with signs. For half of the rest, the log has almost no passes on that segment at any time.

## How often an agent comes

Code: `pipeline/routes.py`. The risk shown on the site is the share of a block side's cleaning windows in which a patrol agent visited.

The figures in this section are for the first 55,843 block sides, before the additions above. Adding those changes the citywide figures by less than one point.

### The question

**How many times did a patrol agent visit this block side during its cleaning windows?**

| Term | Exact meaning here |
|---|---|
| Block side | One side of one street between two intersections. 55,843 have street cleaning signs. |
| Window | One scheduled cleaning slot on one block side on one date, such as Tuesday 9:00 to 10:30, from 30 minutes before to 30 minutes after the posted hours. Suspended days are left out. |
| Visit | An agent was on the block during the window, whether or not they wrote a ticket. |
| Known visit | A window with at least one street cleaning ticket on that block side. |
| No-ticket visit | A visit with no street cleaning ticket written on that block side. |
| Visit rate, `V` | Windows with a visit ÷ all windows. This is the number on the site. |

### Step 1: start with the minimum

An agent visited every time they wrote a ticket on the block side. That is the minimum number of visits, and citywide it covers 13.1% of windows. The rest are no-ticket visits, probably because no car was breaking the rule. They leave no record on the block, so they have to be estimated.

### Step 2: work out each agent's route from the tickets they did write

1. **Separate the agents.** NYPD tickets carry an agent id. Sanitation (DSNY) tickets don't, but their ticket numbers (without the last digit, a check digit) run in sequence on each officer's device, so an unbroken sequence (no jump over 60, no step back in time) is treated as one officer.
2. **Put each agent's tickets in order** by ticket number, which also settles tickets written in the same minute. This uses their tickets for every violation, such as meters and hydrants, because each one shows where the agent was. That added 10.2 million tickets to the 4.5 million for street cleaning.
3. **Fill in the gaps.** Between two ticketed blocks, the agent is assumed to have taken the shortest walk along the street grid. Every block on that walk whose own window was open counts as a visit.
4. **Only fill plausible gaps:** at most 10 minutes, at most 2,000 feet, and no faster than a brisk walk (300 feet a minute). Longer gaps stay blank.

![Map of one agent's 31 minutes in Carroll Gardens: nine ticketed blocks, joined by the shortest walk between them](docs/route-example.svg)

*Real run, Carroll Gardens, Brooklyn, Sept 17, 2026. Rebuilt from Parking Violations Issued FY2027; street layout simplified.*

When a route goes past a block side during its window and no ticket was written there, that is a no-ticket visit found. Not all can be found, because routes have gaps that can't be filled: before the first ticket, after the last, and between distant ones.

### Step 3: test the routes on visits we know happened

For each known visit, ignore the tickets on that block side, rebuild the route from the agent's other tickets, and see whether it still goes past the block.

| Symbol | What is counted | Citywide, per 1,000 windows |
|---|---|---|
| `N` | Cleaning windows | 1,000 |
| `K` | Known visits: windows with a ticket on this block side | 131.0 |
| `F` | Known visits that the routes find in this test | 27.6 |
| `U` | No-ticket visits that the routes find | 46.8 |

**Equation 1.** The share of known visits the routes find:

```math
D = \frac{F}{K}
```

Citywide, `D` = 27.6 ÷ 131.0 = 21%. The routes find about 1 visit in 5.

### Step 4: scale up

If the routes find 1 known visit in 5, they are assumed to find 1 no-ticket visit in 5 too.

**Equation 2.** All no-ticket visits, found or not:

```math
\text{no-ticket visits} = \frac{U}{D}
```

**Equation 3.** The visit rate is known visits plus no-ticket visits, as a share of windows:

```math
V = \frac{K + U / D}{N}
```

Citywide, that is 131 known visits plus 46.8 ÷ 21.0% = 223 no-ticket visits, or 354 visits per 1,000 windows: **35%**. This treats the city as one big block. Working it out block by block, as the site does, gives an average of 35%.

### A single block side: estimating from similar block sides

One block side has only a few visits found by the routes, too few to say what share of its visits end in a ticket. So **that share is partly an estimate based on similar block sides**. The known visits (`K`) are always the block side's own.

**What "similar" means.** Two block sides are similar when they got tickets in about the same share of their cleaning windows (`K ÷ N`). Every block side in the city with 6 or more known visits is sorted into one of eight groups by that share, and block sides in the same group are similar. Street, distance, cleaning days and hours play no part. The police precinct is not part of the definition either; it is a separate correction applied afterwards. Block sides with 5 or fewer known visits are grouped differently (see below).

| Share of windows with a ticket | Block sides | Share of found visits that had a ticket |
|---|---|---|
| Up to 3% | 1,081 | 8% |
| 3% to 6% | 4,976 | 18% |
| 6% to 10% | 7,600 | 26% |
| 10% to 15% | 7,475 | 33% |
| 15% to 20% | 5,416 | 40% |
| 20% to 30% | 6,583 | 49% |
| 30% to 45% | 4,557 | 60% |
| Over 45% | 3,234 | 79% |

**The precinct factor.** The groups are citywide, but in some precincts a visit leads to a ticket more often than in others. The factor corrects for that. Suppose that, going by the groups, 40 of every 100 found visits in a precinct should have had a ticket, but 48 did. Visits there lead to tickets 48 ÷ 40 = 1.2 times as often, so every group share in that precinct is multiplied by 1.2. A 40% becomes 48%.

```math
\text{precinct factor} = \frac{\text{found visits that had a ticket} + 50}{\text{number the groups predict} + 50}
```

**The 50** stops a precinct with very little data from swinging far. With 4 tickets against 2 predicted, the plain ratio would be 2.0. With 50 added to both, it is 54 ÷ 52 = 1.04. Most precincts have thousands of ticketed found visits (the middle one has about 3,700), so the 50 barely touches them. Values from 0 to 200 give the same results on weeks left out of the calculation. Across precincts the factor runs from 0.74 to 1.82, and 90% fall between 0.77 and 1.57.

**Example: the 26th Precinct** had a ticket on 1,181 found visits, against 1,184 predicted. The factor is (1,181 + 50) ÷ (1,184 + 50) = 1.00.

The group share times the precinct factor is called `q₀`, kept between 2% and 100%.

**Equation 4.** The block side's share, `q`, blends its own numbers with `q₀`, giving `q₀` the weight of 10 found visits:

```math
q = \frac{F + 10\,q_0}{F + U + 10}
```

**Equation 5.** The visit rate is then the ticketed share of windows divided by `q`. Without the blend, this gives the same answer as equation 3.

```math
V = \frac{K / N}{q}
```

The 10 are not added to the number of visits. They only set how far `q` leans on similar block sides. With no found visits of its own, a block side uses `q₀` alone. With 10, it is half its own and half `q₀`. With 90, it is 90% its own.

**How the 10 was chosen.** The data was split into alternating weeks. `q` was calculated for each block side from one half, with a weight of 3, 5, 10, 15, 20, 30 or 50, and scored on how well it predicted which visits found in the other half had a ticket; then the halves were swapped. A weight of 10 scored best, with 5 and 15 close behind. A smaller weight trusts a handful of visits too much, and a larger one erases real differences between block sides. This tests how well `q` is predicted, not whether the visit count is right, which no public record can show.

### Worked example: St. Nicholas Terrace 21–39, Manhattan

1. **Minimum:** of `N` = 195 windows, `K` = 42 had a ticket. That is **21.5% of all windows**, and it means there were at least 42 visits.
2. **Its own visits:** the routes found `F` = 22 of the known visits and `U` = 34 no-ticket visits. So **39% of found visits** (22 of 56) ended in a ticket.
3. **Similar block sides:** they are chosen by the 21.5% from step 1, not the 39% from step 2. That puts this block side in the 20% to 30% group, where 48.9% of found visits had a ticket. Its precinct factor is 1.00, so `q₀` = 48.9%.
4. **Equation 4:** blend the block side's own 39% with the 48.9% from similar block sides: `q` = (22 + 4.9) ÷ (56 + 10) = 40.7%.
5. **Equation 5:** `V` = 21.5% ÷ 40.7% = 52.9%, shown on the site as **53%**. Without the blend it would be 55%.

### Block sides with 5 or fewer known visits

These 14,921 block sides (27%) have too few tickets to test the routes on, and 5,835 of them have none. They are estimated from similar block sides nearby, and the site labels them "Limited data".

1. **Similar** here means the routes find a visit about as often: (`F` + `U`) ÷ `N`. Equation 3 is applied to the added-up counts of all such block sides in each group.
2. **Nearby:** that figure is adjusted up or down for how such block sides in the same precinct compare with the city: (found visits with a ticket that the city-wide figure predicts + 20) ÷ (actual number + 20). The adjustment ranges from 0.7 to 1.7 times, and it improved predictions for weeks held back.

| Share of windows in which routes find a visit | Block sides | Visit rate before the precinct adjustment |
|---|---|---|
| Up to 2% | 8,930 | 7% |
| 2% to 5% | 2,436 | 13% |
| 5% to 10% | 1,702 | 21% |
| 10% to 17% | 1,079 | 33% |
| 17% to 30% | 605 | 45% |
| Over 30% | 169 | 64% |

### Limits and range

`V` is never below the share of windows in which a ticket of any kind or a route puts an agent on the block side, and never above 100%. The range shown on the site is a 10th to 90th percentile range from the sampling error of the counts; for block sides with few tickets it spans the estimates of the groups on either side.

### Results (July 2024 to November 2026)

Across all 55,843 block sides the median visit rate is 32%, and half fall between 16% and 49%. The average is 35%. Heavily ticketed block sides get more visits, and more of those visits end in a ticket.

| Share of windows with a ticket (`K ÷ N`) | Block sides | Share of visits ending in a ticket | Visit rate |
|---|---|---|---|
| Limited data: 5 or fewer known visits | 14,921 | Not estimated | Mostly 5% to 35% |
| Up to 3% | 1,081 | 8% | 28% |
| 3% to 10% | 12,576 | 23% | 27% |
| 10% to 20% | 12,891 | 36% | 39% |
| 20% to 45% | 11,140 | 53% | 54% |
| Over 45% | 3,234 | 79% | 79% |

Precinct medians run from 6% (100th, Queens) and 9% (101st) to 81% (6th, Greenwich Village) and 75% (19th, Upper East Side).

**What the other tickets changed.** With street cleaning tickets alone, the routes find 16% of known visits; with all violations, 20%. The average visit rate moves only from 30% to 32%. (Measured before opposite-side tickets were moved to the right side.)

**How steady it is** (`pipeline/validate.py`). Changing the gap limit to 5, 15 or 20 minutes keeps the citywide average between 34% and 37%. Splitting the data into alternating weeks, precinct figures differ by about 1 point and single block sides by about 6. That tests steadiness, not accuracy: no public record of no-ticket visits exists to check against.

### Assumptions

| Assumption | If it's wrong, the visit rate is |
|---|---|
| Agents take the shortest walk between two tickets | Too high: blocks they never passed are credited |
| Walking along a block means checking it for violations | Too high, if some agents are just passing through |
| Routes find no-ticket visits as often as they find known visits | Too low if no-ticket visits are harder to find, too high if they are easier |
| Blocks with similar ticket rates in a precinct behave alike | Off in either direction for unusual blocks |
| An unbroken run of ticket numbers is one Sanitation officer | Off in either direction |

The routes use every agent's tickets, including agents who weren't assigned to street cleaning that day; leaving those out changes the citywide figure by about one point. A visit is also not a certain ticket: the visit rate equals your chance of a ticket only if a visiting agent tickets every car breaking the rule. On 490 block sides the formula reaches 100%, usually because routes go past often but rarely when there was a ticket; treat those as "high", not as certain.

## Checking the signs against the tickets

Can the rule on the sign be worked out from tickets alone? Each ticket gives a day and a time. For every block side, a mixture model picks the set of days and the window (on the hour or half hour, 30 minutes to 4 hours long) that best explains its tickets. How tickets spread over a window, how common each rule is, and how often a ticket is off are learned from the tickets too; no sign is used.

On the 34,901 block sides with signs and more than 10 ticketed days:

| Compared with the sign | Opposite-side tickets on the wrong side (before) | Fixed |
|---|---|---|
| Days match | 31% | 94% |
| Start time matches | 95% | 97% |
| Days and start time match | 29% | 92% |

- **What it found.** Before the fix, a quarter of tickets on streets whose two sides have different days matched only the sign across the street. Of tickets where only one side's sign fits, "in front of" tickets match their own side 98% of the time and "opposite" tickets match the other side 96% of the time.
- **End times can't be read from tickets.** Few tickets are written late in a window, so a 60-, 90- and 120-minute window look alike; the full rule matches exactly on 53%.
- **What is left.** On 466 block sides (1.3%) fewer than half the tickets fit the posted rule used here, and 39% of those have signs that disagree with each other (2% of all block sides do): the site keeps only the most common rule.
- **Missing signs.** 2,421 block sides with no usable sign in DOT's data have a clear, consistent rule in their tickets, which also matches the hours the agent typed on the ticket. The site now includes such block sides: see [Block sides without a usable sign](#block-sides-without-a-usable-sign).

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
- Near police station houses the estimate may be too low for an ordinary car. Block sides whose middle is within 250 ft of one average 17%, and 25% at 250 to 500 ft, against about 36% from 500 to 4,000 ft. The drop also shows within precincts, and is much smaller near firehouses. Tickets can't show whether agents skip these blocks or come and pass over police-connected cars. The site shows a notice within 500 ft (`site/stations.js`).
- Block sides with signs that aren't in DOT's dataset, or whose tickets lack house numbers, are missing or under-counted.
- Snow and emergency suspensions are announced on the day and aren't in DOT's calendar; the site links to DOT's status page.
- Estimates describe the past ~2.4 years. Routes and enforcement change.
