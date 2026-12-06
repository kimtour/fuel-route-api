"""Join local All The Places exports to OPIS IDs by retailer, branch, city and state."""

import csv
import json
import re
import sys
from pathlib import Path

brands = {
    "loves_us": "LOVE",
    "pilot_flying_j": "PILOT|FLYING J",
    "kwik_trip": "KWIK TRIP|KWIK STAR",
    "caseys_general_store_us": "CASEY",
    "travelcenters_of_america_us": "TA |PETRO",
    "maverik": "MAVERIK",
    "speedway_us": "SPEEDWAY",
    "quiktrip_us": "QUIKTRIP",
}
with open("data/prices.csv") as source:
    rows = list(csv.DictReader(source))
matches = {}
for brand, pattern in brands.items():
    stores = {}
    for feat in json.loads((Path(sys.argv[1]) / (brand + ".json")).read_text())[
        "features"
    ]:
        p = feat["properties"]
        ref = re.fullmatch(r"(\d+)(?:_fuel)?", str(p.get("ref")))
        if (
            not feat.get("geometry")
            or feat["geometry"]["type"] != "Point"
            or not ref
            or p.get("addr:country") not in ("US", "USA")
        ):
            continue
        key = (
            int(ref[1]),
            p.get("addr:city", "").strip().casefold(),
            p.get("addr:state"),
        )
        stores.setdefault(key, set()).add(tuple(feat["geometry"]["coordinates"][:2]))
    for r in rows:
        name = r["Truckstop Name"].upper()
        ref = re.search(r"#\s*(\d+)", name)
        if ref and re.match(pattern, name):
            points = stores.get(
                (int(ref[1]), r["City"].strip().casefold(), r["State"].strip()), set()
            )
            if len(points) == 1:
                lon, lat = next(iter(points))
                matches[r["OPIS Truckstop ID"]] = lat, lon, "All The Places/" + brand
with open("data/locations.csv") as f:
    for r in csv.DictReader(f):
        matches.setdefault(r["id"], (r["lat"], r["lon"], r["source"]))
with open("data/locations.csv", "w") as f:
    w = csv.writer(f)
    w.writerow(["id", "lat", "lon", "source"])
    w.writerows((k, *v) for k, v in sorted(matches.items(), key=lambda p: int(p[0])))
print(len(matches), "station IDs indexed")
