# US fuel route API

A Django API that accepts two US cities, maps a driving route and chooses where to buy fuel using the assessment CSV. Place lookup and station matching happen locally.

## Run

Use Python 3.12 or newer. From the project directory:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python manage.py test
python manage.py runserver
```

Import `FuelRoute.postman_collection.json` into Postman and send the first request. The response includes a GeoJSON route and a relative `map_url`. Open that URL on the same host to see the route, endpoints and purchase markers. The API requires internet access on a cold route request. The HTML map loads OpenStreetMap tiles separately.

```bash
curl -sG http://127.0.0.1:8000/api/route/ \
  --data-urlencode 'start=Memphis, TN' \
  --data-urlencode 'finish=Albuquerque, NM' | jq 'del(.route)'
```

The same endpoint accepts GET query parameters or a JSON POST. Each endpoint may be a US city in `City, ST` form or a string in `latitude,longitude` order. Coordinates are checked locally against the bundled [Natural Earth 1:10m country boundaries](https://www.naturalearthdata.com/downloads/10m-cultural-vectors/10m-admin-0-countries/), a public-domain, generalized boundary dataset. Points very close to borders and coasts may be misclassified. The returned map URL preserves the request parameters, including the opening fuel.

```bash
curl -s http://127.0.0.1:8000/api/route/ -H 'Content-Type: application/json' \
  -d '{"start":"35.14953,-90.04898","finish":"Albuquerque, NM","initial_gallons":50}' | jq 'del(.route)'
```
The optional `initial_gallons` ranges from 0 to 50 and defaults to 50. A full tank drives 500 miles at 10 mpg. The API reports `total_spent_usd` for purchases made during the trip and `total_fuel_cost_usd` for those purchases plus the estimated value of opening fuel consumed. Only opening gallons actually used are valued. The replacement price is the nearest indexed station’s supplied quote by great-circle distance. The response identifies the source, distance and rate under `departure_quote`. With an empty or partial tank, the planner can buy fuel at mile zero at that same estimated price. This is an explicit assumption of fuel availability at departure. It does not represent a physical pump at the origin. Each purchase rounds to cents before summation.

HTTPS routing requests verify certificates and hostnames using Python's default trust store plus the installed certifi CA bundle. The application requires no certificate environment override on standard installations.

## Route and fuel selection

1. Resolve both city names against the bundled US GeoNames index. For duplicate names within one state, use the record with the largest population.
2. Request one full-resolution driving route from OSRM. Project station coordinates onto nearby segments using a spatial grid. Keep stations within 1 km of the route and use OSRM segment distances to order them.
3. At each station, buy enough to reach the first cheaper or equally priced station within range. If none exists, fill only to capacity or to the destination. Any extra fuel bought before a cheaper reachable stop can be bought there instead. If every reachable stop costs more, each gallon carried forward displaces a more expensive gallon. This minimizes unrounded fuel cost for the fixed sequence of candidate mileposts.
4. When the plan calls for a purchase, request one route through all selected physical stations. Recalculate fuel purchases using actual road leg distances and check tank range again. This accounts for ramps and access roads. Selection across alternative highways or other station combinations after detours is heuristic. A reroute that makes a leg infeasible returns a coverage error.

Cold requests use one routing call for trips without purchases and two for trips with purchases. An identical repeat within 15 minutes uses the per-process Django cache. Different opening fuel quantities reuse the base route and any matching waypoint route. Set `OSRM_BASE` to use a dedicated OSRM instance. The public demo is intended for light use. Its driving profile models ordinary roads, without truck height, weight or hazmat restrictions.

## Price and coordinate coverage

The supplied file contains 8,151 price records and 6,738 distinct OPIS IDs. Repeated prices for one ID are treated as alternative quotes, using the lowest listed quote. The attachment contains no coordinates. The bundled coordinate table covers 1,634 IDs. Other price records are excluded from stop selection. The response uses the supplied price snapshot, not live pump prices.

Most coordinates come from retailer location data distributed by All The Places. The join requires the retailer, numeric branch number, city and state to match. Multiple distinct coordinate matches are rejected. The export matched all six stations in the original I-40 seed. Each row in `data/locations.csv` identifies its source. To refresh, download the eight GeoJSON exports named in `scripts/match_stores.py` to one folder as `<spider>.json`, then run `python scripts/match_stores.py /path/to/exports` and restart the app.

* [All The Places exports, CC0](https://github.com/alltheplaces/alltheplaces/blob/master/API.md)
* [GeoNames US place names, CC BY 4.0](https://www.geonames.org/export/). The bundled index is a filtered, normalized derivative.
* [TxDOT Amarillo truck parking study](https://ftp.dot.state.tx.us/pub/txdot/move-texas-freight/studies/truck-parking/amarillo.pdf)
* [Carrier Atlas, Love’s 262](https://www.carrieratlas.com/truckstops/nm/tucumcari/loves-travel-stop-tucumcari-262)
* [OSRM route service](https://project-osrm.org/docs/v5.24.0/api/#route-service), [OpenStreetMap attribution](https://www.openstreetmap.org/copyright), [Leaflet](https://leafletjs.com/)

## Validation and performance

The Django tests cover the exact 500-mile boundary, unreachable gaps, foreign inputs, invalid fuel values, projection onto a segment, caching and detour pricing. A seeded comparison checks the purchase algorithm against exhaustive dynamic programming on 70 small cases. Run the tests without network access.



HTTP 400 indicates invalid input, 422 indicates an unavailable route or insufficient coverage, and 503 indicates a provider failure. A coverage error describes the indexed dataset, not real-world fuel availability.
