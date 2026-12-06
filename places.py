import csv
import gzip
import json
import math
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def cities():
    with gzip.open(Path(__file__).parent / "data/cities.csv.gz", "rt") as f:
        return {
            (city.casefold(), state): (float(lon), float(lat))
            for city, state, lon, lat in csv.reader(f)
        }


def place(name):
    city, sep, state = name.rpartition(",")
    if sep:
        try:
            lat, lon = float(city), float(state)
        except ValueError:
            pass
        else:
            if math.isfinite(lat) and math.isfinite(lon) and inside_us(lon, lat):
                return lon, lat
            raise ValueError("Coordinates must be inside the United States.")
    key = city.strip().casefold(), state.strip().upper()
    if not sep or key not in cities():
        raise ValueError("Use a US city and two-letter state, for example Tulsa, OK.")
    return cities()[key]


@lru_cache(maxsize=1)
def polygons():
    with gzip.open(Path(__file__).parent / "data/us-boundary.json.gz", "rt") as f:
        result = []
        for rings in json.load(f):
            xs, ys = zip(*rings[0])
            result.append((min(xs), max(xs), min(ys), max(ys), rings))
        return result


def contains(ring, x, y):
    inside = False
    for (a, b), (c, d) in zip(ring, ring[1:]):
        if (b > y) != (d > y) and x < a + (y - b) * (c - a) / (d - b):
            inside = not inside
    return inside


def inside_us(lon, lat):
    for west, east, south, north, rings in polygons():
        if west <= lon <= east and south <= lat <= north:
            if contains(rings[0], lon, lat) and not any(
                contains(h, lon, lat) for h in rings[1:]
            ):
                return True
    return False
