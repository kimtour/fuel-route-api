import hashlib
import json
import os
import ssl
from functools import lru_cache

import certifi
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from django.contrib.staticfiles.views import serve as serve_static
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.urls import path, re_path
from django.views.decorators.http import require_http_methods

from places import place
from planner import (
    CAPACITY,
    M_PER_MILE,
    CoverageError,
    catalog,
    match,
    plan,
    departure_quote,
    fuel_accounting,
)


class ProviderError(Exception):
    pass


@lru_cache(maxsize=1)
def tls_context():
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=certifi.where())
    return context


def fetch(url):
    req = Request(
        url,
        headers={
            "User-Agent": os.environ.get("FUEL_USER_AGENT", "SpotterFuelAssessment/1.0")
        },
    )
    try:
        with urlopen(req, timeout=25, context=tls_context()) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 400:
            try:
                detail = json.load(exc)
            except ValueError:
                detail = {}
            if detail.get("code") in {"NoRoute", "NoSegment"}:
                raise CoverageError(
                    "No connected driving route for these waypoints."
                ) from exc
        raise ProviderError("Routing service rejected the request.") from exc
    except (URLError, TimeoutError, ValueError) as exc:
        raise ProviderError("Routing service unavailable.") from exc


def driving_route(endpoints):
    coords = ";".join(f"{x},{y}" for x, y in endpoints)
    base = os.environ.get("OSRM_BASE", "https://router.project-osrm.org").rstrip("/")
    url = f"{base}/route/v1/driving/{quote(coords, safe=',;.-')}?overview=full&geometries=geojson&annotations=distance"
    data = fetch(url)
    if data.get("code") != "Ok" or not data.get("routes"):
        raise CoverageError("No driving route returned for these endpoints.")
    if any(p.get("distance", 0) > 1000 for p in data.get("waypoints", [])):
        raise CoverageError("A waypoint could not be matched to a nearby road.")
    return data["routes"][0]


@require_http_methods(["GET", "POST"])
def route(request):
    try:
        params = request.GET
        if request.method == "POST":
            if request.content_type != "application/json":
                return JsonResponse({"error": "Send application/json."}, status=415)
            params = json.loads(request.body)
            if not isinstance(params, dict):
                raise ValueError("Expected a JSON object.")
        names = [params.get(k) for k in ("start", "finish")]
        if any(not isinstance(n, str) or not n.strip() or len(n) > 180 for n in names):
            raise ValueError(
                "Provide start and finish as City, ST or latitude,longitude strings."
            )
        endpoints = [place(n.strip()) for n in names]
        if endpoints[0] == endpoints[1]:
            raise ValueError("Choose different endpoints.")
        fuel = Decimal(str(params.get("initial_gallons", 50)))
        if not fuel.is_finite() or not 0 <= fuel <= CAPACITY:
            raise ValueError("initial_gallons must be between 0 and 50.")
        key = "road." + hashlib.sha256(json.dumps(endpoints).encode()).hexdigest()
        road = cache.get(key)
        if road is None:
            item = driving_route(endpoints)
            points = item["geometry"]["coordinates"]
            lengths = item["legs"][0]["annotation"]["distance"]
            if len(lengths) != len(points) - 1:
                raise ProviderError("Route geometry and distance annotations disagree.")
            road = (points, sum(lengths), match(points, lengths, catalog()))
            cache.set(key, road, 900)
        points, meters, candidates = road
        miles = Decimal(str(meters / M_PER_MILE))
        departure, quote_info = departure_quote(*endpoints[0])
        origin = (Decimal(0), departure)
        stops, cost = plan(miles, [origin, *candidates], fuel)
        waypoint_ids = [s["id"] for s in stops if s["id"] != departure.id]
        if waypoint_ids:
            by_id = {station.id: station for _, station in candidates}
            chosen = [by_id[sid] for sid in waypoint_ids]
            via_key = (
                key
                + "."
                + hashlib.sha256(str([s.id for s in chosen]).encode()).hexdigest()
            )
            via = cache.get(via_key)
            if via is None:
                via = driving_route(
                    [
                        endpoints[0],
                        *[(s.lon, s.lat) for s in chosen],
                        endpoints[1],
                    ]
                )
                cache.set(via_key, via, 900)
            legs = via["legs"]
            if len(legs) != len(chosen) + 1:
                raise ProviderError("Unexpected number of route legs.")
            actual = [origin]
            miles = Decimal(0)
            for leg, station in zip(legs, chosen):
                miles += Decimal(str(leg["distance"])) / Decimal(str(M_PER_MILE))
                actual.append((miles, station))
            miles += Decimal(str(legs[-1]["distance"])) / Decimal(str(M_PER_MILE))
            stops, cost = plan(miles, actual, fuel)
            points = via["geometry"]["coordinates"]
        return JsonResponse(
            {
                "departure_quote": quote_info,
                "fuel_stops": stops,
                "distance_miles": round(float(miles), 3),
                **fuel_accounting(miles, fuel, cost, departure.price),
                "initial_gallons": float(fuel),
                "route": {"type": "LineString", "coordinates": points},
                "map_url": "/map/?"
                + urlencode(
                    {
                        "start": names[0],
                        "finish": names[1],
                        "initial_gallons": float(fuel),
                    }
                ),
            }
        )
    except CoverageError as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    except (ValueError, InvalidOperation) as exc:
        return JsonResponse(
            {
                "error": str(exc)
                if isinstance(exc, ValueError)
                else "Invalid fuel quantity."
            },
            status=400,
        )
    except ProviderError as exc:
        return JsonResponse({"error": str(exc)}, status=503)


def map_view(request):
    return HttpResponse(Path(__file__).with_name("map.html").read_text())


urlpatterns = [
    path("api/route/", route),
    path("map/", map_view),
    path("api/route/map/", map_view),
]

urlpatterns.append(
    re_path(r"^static/(?P<path>leaflet/[\w./-]+)$", serve_static, {"insecure": True})
)
