# -*- coding: utf-8 -*-
import json
import math
import os
from typing import Any, Dict, List, Optional, Tuple

from geodb_client import GeoDBClient
from hq_cities import hq_cities

CACHE_FILE = "presence_cache.json"

def _norm(s: str) -> str:
    return s.strip().lower().replace("ё", "е")

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0088
    from math import radians, sin, cos, atan2, sqrt
    phi1 = radians(lat1); phi2 = radians(lat2)
    dphi = radians(lat2 - lat1); dlambda = radians(lon2 - lon1)
    a = sin(dphi/2)**2 + cos(phi1)*cos(phi2)*sin(dlambda/2)**2
    c = 2 * atan2(sqrt(a), sqrt(1-a))
    return R * c

def load_presence_cache() -> Optional[Dict[str, Dict[str, Any]]]:
    if not os.path.exists(CACHE_FILE):
        return None
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and data else None
    except Exception:
        return None

def save_presence_cache(cache: Dict[str, Dict[str, Any]]) -> None:
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)

def resolve_presence_cities(client: GeoDBClient) -> Dict[str, Dict[str, Any]]:
    cache: Dict[str, Dict[str, Any]] = {}
    for name in hq_cities:
        matches = client.find_cities_ru(name, limit=10)
        chosen = None
        for m in matches:
            if GeoDBClient.normalize_equals(m.get("name", ""), name):
                chosen = m; break
        if not chosen and matches:
            chosen = matches[0]

        if chosen:
            lat = chosen.get("latitude"); lon = chosen.get("longitude")
            region = chosen.get("region")
            region_name = region.get("name") if isinstance(region, dict) else (region or "")
            cache[_norm(name)] = {
                "input_name": name,
                "placeId": chosen["id"],
                "name": chosen.get("name") or name,
                "region": region_name,
                "latitude": lat,
                "longitude": lon,
            }
        else:
            cache[_norm(name)] = {"input_name": name, "error": f"Не удалось найти «{name}»"}
    save_presence_cache(cache)
    return cache

def ensure_presence_cache(client: GeoDBClient) -> Dict[str, Dict[str, Any]]:
    return load_presence_cache() or resolve_presence_cities(client)

def choose_city_from_candidates(client: GeoDBClient, candidates: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    result = []
    for c in candidates:
        label = GeoDBClient.label_for_place_summary(c, None)
        if label.endswith("Неизвестный город") or "—" not in label:
            details = client.get_place(c["id"])
            label = GeoDBClient.label_for_place_summary(c, details)
        result.append((label, c["id"]))
    seen, unique = set(), []
    for label, pid in result:
        if label not in seen:
            unique.append((label, pid)); seen.add(label)
    return unique

def nearest_hq_for_place(client: GeoDBClient, source_place: Dict[str, Any], presence_cache: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    src_lat = source_place.get("latitude"); src_lon = source_place.get("longitude")
    if src_lat is None or src_lon is None:
        details = client.get_place(source_place["id"])
        src_lat = details.get("latitude"); src_lon = details.get("longitude")

    candidates = []
    for v in presence_cache.values():
        if "latitude" in v and "longitude" in v and "placeId" in v and "name" in v:
            d = haversine_km(src_lat, src_lon, v["latitude"], v["longitude"])
            candidates.append({
                "hq_name": v["name"],
                "hq_region": v.get("region") or "",
                "hq_place_id": v["placeId"],
                "haversine_km": d,
            })
    candidates.sort(key=lambda x: x["haversine_km"])

    top = candidates[:3] if len(candidates) >= 3 else candidates
    best = None
    for c in top:
        precise = client.get_distance_km(source_place["id"], c["hq_place_id"])
        distance_km = precise if precise is not None else c["haversine_km"]
        item = {
            "hq_name": c["hq_name"],
            "hq_region": c["hq_region"],
            "distance_km": float(distance_km),
            "method": "api" if precise is not None else "haversine",
        }
        if (best is None) or (item["distance_km"] < best["distance_km"]):
            best = item

    return best or {"error": "Не удалось вычислить расстояние"}
