# NYC street cleaning ticket risk

A static website: type an address or share your location, and see the alternate side parking (street cleaning) schedule for that side of the block and the estimated chance of a ticket if you stay parked through the window. Built entirely from NYC Open Data. Runs at $0/month on GitHub Pages.

See [METHODS.md](METHODS.md) for how the numbers are made.

## Layout

```
pipeline/fetch.py     download raw data from NYC Open Data (Socrata API)
pipeline/build.py     block sides, sign schedules, ticket matching, site JSON
pipeline/routes.py    agents' routes rebuilt from their tickets -> chance an agent comes
pipeline/patrols.py   patrol statistics (agents per day, tickets per agent)
pipeline/validate.py  how stable the estimates are
pipeline/holidays.py  DOT's ASP holiday calendar -> pipeline/asp_suspensions.json (needs pdftotext)
pipeline/streets.py   driving graph (one-way directions, block sides) for the best-spot finder
site/                 the website (vanilla JS + Leaflet); site/data/ is generated
                      spot.html + rank.js + route.js: best-spot finder and survey drive
tests/                node tests/rank.test.js && node tests/route.test.js && node tests/stations.test.js
.github/workflows/    monthly rebuild and deploy to GitHub Pages
```

## Run locally

```bash
pip install -r requirements.txt
python pipeline/fetch.py --data data/raw      # ~10 min, ~400 MB
python pipeline/build.py --data data/raw      # ~4 min, writes site/data/
python pipeline/streets.py --data data/raw    # ~15 s, writes site/data/roads/
cd site && python -m http.server 8000         # open http://localhost:8000
```

Set `SOCRATA_APP_TOKEN` (free, from data.cityofnewyork.us) to avoid API throttling. New fiscal-year ticket datasets are found automatically by name in the Open Data catalog.

## Data refresh

`.github/workflows/build.yml` runs on the 3rd of each month (and on pushes to `main`): it downloads the latest data, rebuilds, and deploys to GitHub Pages.

Not affiliated with the City of New York. Estimates, not advice: always follow posted signs.
