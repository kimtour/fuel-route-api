"""Minimum purchase cost along a fixed route, with continuous fuel quantities."""

import csv
import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).parent / "data"
M_PER_MILE = 1609.344
CAPACITY = Decimal(50)
MPG = Decimal(10)


class CoverageError(ValueError):
    pass


@dataclass(frozen=True)
class Station:
    id: str
    name: str
    price: Decimal
    lon: float
    lat: float


@lru_cache(maxsize=1)
def catalog():
    with (DATA / "prices.csv").open(encoding="utf-8-sig") as f:
        prices = {}
        for row in csv.DictReader(f):
            key = row["OPIS Truckstop ID"].strip()
            price = Decimal(row["Retail Price"])
            if key not in prices or price < prices[key][1]:
                prices[key] = row["Truckstop Name"].strip(), price
    with (DATA / "locations.csv").open() as f:
        return [
            Station(r["id"], *prices[r["id"]], float(r["lon"]), float(r["lat"]))
            for r in csv.DictReader(f)
        ]


def match(points, lengths, stations):
    """Project POIs onto route segments. OSRM annotations supply road distance."""
    grid = {}
    for s in stations:
        grid.setdefault((math.floor(s.lon * 10), math.floor(s.lat * 10)), []).append(s)
    nearest = {}
    meters = 0
    for (x, y), (u, v), length in zip(points, points[1:], lengths, strict=False):
        scale = max(1, 111320 * math.cos(math.radians((y + v) / 2)))
        dx, dy = (u - x) * scale, (v - y) * 111320
        for i in range(
            math.floor((min(x, u) - 1000 / scale) * 10),
            math.floor((max(x, u) + 1000 / scale) * 10) + 1,
        ):
            for j in range(
                math.floor((min(y, v) - 0.01) * 10),
                math.floor((max(y, v) + 0.01) * 10) + 1,
            ):
                for s in grid.get((i, j), ()):
                    sx, sy = (s.lon - x) * scale, (s.lat - y) * 111320
                    t = max(0, min(1, (sx * dx + sy * dy) / (dx * dx + dy * dy or 1)))
                    offset = math.hypot(sx - t * dx, sy - t * dy)
                    if offset <= 1000 and (
                        s.id not in nearest or offset < nearest[s.id][0]
                    ):
                        nearest[s.id] = (
                            offset,
                            Decimal(str((meters + t * length) / M_PER_MILE)),
                            s,
                        )
        meters += length
    return sorted(
        ((mile, s) for _, mile, s in nearest.values()), key=lambda p: (p[0], p[1].price)
    )


def money(amount):
    return amount.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)


def plan(distance, candidates, fuel):
    stops = []
    spent = Decimal(0)
    previous = Decimal(0)
    nodes = [*candidates, (distance, None)]
    # Monotone stack gives the first equally priced or cheaper stop ahead.
    next_deal = [len(nodes) - 1] * len(nodes)
    stack = []
    for i in range(len(candidates) - 1, -1, -1):
        while stack and nodes[stack[-1]][1].price > nodes[i][1].price:
            stack.pop()
        if stack:
            next_deal[i] = stack[-1]
        stack.append(i)
    for index, (mile, station) in enumerate(nodes):
        fuel -= (mile - previous) / MPG
        if fuel < Decimal("-0.00000001"):
            raise CoverageError(
                "Insufficient reachable stations in the indexed price data."
            )
        fuel = max(fuel, Decimal(0))
        previous = mile
        if station is None:
            break
        ahead = nodes[next_deal[index]][0]
        target = min(CAPACITY, (ahead - mile) / MPG)
        buy = max(Decimal(0), target - fuel)
        if buy:
            charge = money(buy * station.price)
            spent += charge
            stops.append(
                {
                    "id": station.id,
                    "name": station.name,
                    "coordinates": [station.lon, station.lat],
                    "route_mile": round(float(mile), 3),
                    "usd_per_gallon": str(station.price),
                    "gallons": round(float(buy), 6),
                    "cost_usd": str(charge),
                }
            )
            fuel += buy
    return stops, str(money(spent))


@lru_cache(maxsize=512)
def departure_quote(lon, lat):
    """Use the nearest indexed quote to value fuel at the origin."""

    def separation(station):
        a = math.sin(math.radians(station.lat - lat) / 2) ** 2
        a += (
            math.cos(math.radians(lat))
            * math.cos(math.radians(station.lat))
            * math.sin(math.radians(station.lon - lon) / 2) ** 2
        )
        return 2 * 3958.8 * math.asin(math.sqrt(min(1, a)))

    source = min(catalog(), key=separation)
    origin = Station(
        "departure-estimate", "Departure fuel estimate", source.price, lon, lat
    )
    return origin, {
        "source_id": source.id,
        "source_station": source.name,
        "distance_miles": round(separation(source), 3),
        "usd_per_gallon": str(source.price),
    }


def fuel_accounting(miles, initial, spent, price):
    consumed = miles / MPG
    opening_used = min(initial, consumed)
    opening_value = money(opening_used * price)
    return {
        "gallons_consumed": round(float(consumed), 4),
        "opening_fuel_used_gallons": round(float(opening_used), 6),
        "opening_fuel_value_usd": str(opening_value),
        "total_spent_usd": spent,
        "total_fuel_cost_usd": str(money(Decimal(spent) + opening_value)),
    }
