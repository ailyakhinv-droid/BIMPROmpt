"""Модуль загрузки и кэширования окружающей застройки из OpenStreetMap (OSM) для 3D-визуализации."""

from __future__ import annotations

import json
import math
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import requests
from shapely.geometry import MultiPolygon, Polygon, shape

CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "osm_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

OVERPASS_MIRRORS: tuple[str, ...] = (
    "https://overpass.osm.ch/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
)


def _fetch_overpass_xml(
    overpass_query: str,
    headers: dict[str, str],
    timeout_s: int = 8,
    tag: str = "OSM Surroundings",
) -> bytes | None:
    """Выполнить Overpass-запрос с перебором зеркал и проверкой, что ответ — OSM XML."""
    for mirror_url in OVERPASS_MIRRORS:
        try:
            resp = requests.post(
                mirror_url,
                data={"data": overpass_query},
                headers=headers,
                timeout=timeout_s,
            )
            resp.raise_for_status()
            if b"<osm" not in resp.content[:512]:
                raise ValueError("Ответ сервера не является OSM XML")
            return resp.content
        except Exception as e_ov:
            print(f"[{tag}] Предупреждение: Overpass ({mirror_url}) недоступен ({e_ov}).")
    return None


def _filter_by_exclude_geom(
    features: list[dict[str, Any]],
    exclude_geom: Any | None,
) -> list[dict[str, Any]]:
    """Отфильтровать здания, пересекающиеся с геометрией участка."""
    if exclude_geom is None or getattr(exclude_geom, "is_empty", True):
        return features
    filtered: list[dict[str, Any]] = []
    for feat in features:
        try:
            poly = shape(feat["geometry"])
            if not poly.intersects(exclude_geom):
                filtered.append(feat)
        except Exception:
            filtered.append(feat)
    return filtered


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        s = str(val).lower().replace("m", "").replace("м", "").replace(",", ".").strip()
        # Если указан диапазон "2-3", берём большее
        if "-" in s:
            s = s.split("-")[-1].strip()
        return float(s)
    except (ValueError, TypeError):
        return None


def _parse_levels_and_height(tags: dict[str, str]) -> tuple[int, float]:
    """Извлечь этажность и высоту здания из тегов OSM со вспомогательными эвристиками."""
    raw_levels = tags.get("building:levels") or tags.get("levels")
    raw_height = tags.get("height")

    f_levels = _safe_float(raw_levels)
    f_height = _safe_float(raw_height)

    levels: int | None = max(1, round(f_levels)) if f_levels and f_levels > 0 else None
    height: float | None = f_height if f_height and f_height > 0 else None

    b_type = tags.get("building", "yes").lower()

    if levels is not None and height is None:
        height = round(levels * 3.0, 1)
    elif height is not None and levels is None:
        levels = max(1, round(height / 3.0))
    elif levels is None and height is None:
        # Эвристика по типологии здания в OSM
        if b_type in ("apartments", "residential"):
            levels = 5
            height = 15.0
        elif b_type in ("house", "detached", "semi", "cabin", "bungalow", "shed", "garage", "terrace"):
            levels = 2
            height = 6.0
        elif b_type in ("school", "kindergarten", "hospital", "university", "commercial", "retail", "office", "public"):
            levels = 3
            height = 10.0
        elif b_type in ("industrial", "warehouse", "hangar"):
            levels = 1
            height = 8.0
        elif b_type in ("church", "cathedral", "temple"):
            levels = 2
            height = 16.0
        else:
            levels = 2
            height = 6.0

    return levels, round(height, 1)


# Нежилые и вспомогательные постройки, не влияющие на инсоляцию и загромождающие сцену
EXCLUDED_OSM_TYPES = {
    "roof", "shed", "garage", "garages", "substation", "transformer",
    "kiosk", "cabin", "construction", "service", "greenhouse", "ruins",
    "demolished", "storage", "tank", "hangar", "barn", "carport", "parking",
    "container", "storage_tank", "booth", "toilets", "trash", "gatehouse"
}


def _assemble_rings(way_ids: list[str], ways_coords: dict[str, list[tuple[float, float]]]) -> list[list[tuple[float, float]]]:
    """Собрать замкнутые кольца из списка way ID (поддержка составных мультиполигонов)."""
    closed_rings: list[list[tuple[float, float]]] = []
    open_segments: list[list[tuple[float, float]]] = []

    for wid in way_ids:
        coords = ways_coords.get(wid)
        if not coords or len(coords) < 2:
            continue
        if len(coords) >= 4 and coords[0] == coords[-1]:
            closed_rings.append(list(coords))
        else:
            open_segments.append(list(coords))

    while open_segments:
        current = open_segments.pop(0)
        changed = True
        while changed and current[0] != current[-1]:
            changed = False
            for idx, seg in enumerate(open_segments):
                if current[-1] == seg[0]:
                    current.extend(seg[1:])
                    open_segments.pop(idx)
                    changed = True
                    break
                if current[-1] == seg[-1]:
                    current.extend(list(reversed(seg[:-1])))
                    open_segments.pop(idx)
                    changed = True
                    break
                if current[0] == seg[-1]:
                    current = seg[:-1] + current
                    open_segments.pop(idx)
                    changed = True
                    break
                if current[0] == seg[0]:
                    current = list(reversed(seg[1:])) + current
                    open_segments.pop(idx)
                    changed = True
                    break
        if len(current) >= 4 and current[0] == current[-1]:
            closed_rings.append(current)

    return closed_rings


def _build_building_feature(
    osm_id: str,
    tags: dict[str, str],
    geometry: dict[str, Any],
    shapely_geom: Polygon | MultiPolygon,
    center_lat: float,
    exclude_geom: Any | None = None,
) -> dict[str, Any] | None:
    """Проверить фильтры и сформировать GeoJSON Feature здания."""
    levels, height = _parse_levels_and_height(tags)
    b_type = tags.get("building", "yes").lower()

    if b_type in EXCLUDED_OSM_TYPES or height < 3.0:
        return None

    try:
        if exclude_geom is not None and not exclude_geom.is_empty:
            if shapely_geom.intersects(exclude_geom):
                return None
        lat_scale = math.cos(math.radians(center_lat)) * 111139.0 * 111139.0
        approx_area = shapely_geom.area * lat_scale
        if approx_area < 35.0:
            return None
    except Exception:
        pass

    name = tags.get("name") or tags.get("addr:housenumber") or ""
    street = tags.get("addr:street") or ""
    if street and name:
        full_name = f"{street}, {name}"
    elif name:
        full_name = f"д. {name}"
    else:
        full_name = tags.get("description") or f"Здание ({b_type})"

    return {
        "type": "Feature",
        "geometry": geometry,
        "properties": {
            "id": osm_id,
            "name": full_name,
            "building_type": b_type,
            "levels": levels,
            "floors": levels,
            "height": height,
            "height_m": height,
            "min_height": 0.0,
            "is_surrounding": True,
        },
    }


def _parse_osm_xml(
    xml_bytes: bytes,
    center_lat: float,
    exclude_geom: Any | None = None,
) -> list[dict[str, Any]]:
    """Разобрать OSM XML (<way> и <relation> multipolygon) в список GeoJSON Feature."""
    root = ET.fromstring(xml_bytes)

    nodes: dict[str, tuple[float, float]] = {}
    for node in root.findall("node"):
        nid = node.attrib.get("id")
        lat = node.attrib.get("lat")
        lon = node.attrib.get("lon")
        if nid and lat and lon:
            nodes[nid] = (float(lon), float(lat))

    ways_coords: dict[str, list[tuple[float, float]]] = {}
    features: list[dict[str, Any]] = []

    for way in root.findall("way"):
        wid = way.attrib.get("id", "")
        nd_refs = [nd.attrib.get("ref") for nd in way.findall("nd") if "ref" in nd.attrib]
        coords = [nodes[ref] for ref in nd_refs if ref in nodes]
        if wid and coords:
            ways_coords[wid] = coords

        tags = {tag.attrib["k"]: tag.attrib["v"] for tag in way.findall("tag") if "k" in tag.attrib and "v" in tag.attrib}
        if "building" not in tags:
            continue

        if len(nd_refs) < 4 or nd_refs[0] != nd_refs[-1]:
            continue
        if len(coords) < 4 or coords[0] != coords[-1]:
            continue

        feat = _build_building_feature(
            osm_id=f"osm_{wid}",
            tags=tags,
            geometry={"type": "Polygon", "coordinates": [coords]},
            shapely_geom=Polygon(coords),
            center_lat=center_lat,
            exclude_geom=exclude_geom,
        )
        if feat is not None:
            features.append(feat)

    # Парсинг <relation> (multipolygon с тегом building)
    for rel in root.findall("relation"):
        tags = {tag.attrib["k"]: tag.attrib["v"] for tag in rel.findall("tag") if "k" in tag.attrib and "v" in tag.attrib}
        if "building" not in tags:
            continue
        rel_type = tags.get("type", "multipolygon").lower()
        if rel_type != "multipolygon":
            continue

        outer_way_ids = [
            m.attrib.get("ref", "")
            for m in rel.findall("member")
            if m.attrib.get("type") == "way" and m.attrib.get("role", "outer") in ("outer", "")
        ]
        inner_way_ids = [
            m.attrib.get("ref", "")
            for m in rel.findall("member")
            if m.attrib.get("type") == "way" and m.attrib.get("role") == "inner"
        ]

        outer_rings = _assemble_rings(outer_way_ids, ways_coords)
        if not outer_rings:
            continue
        inner_rings = _assemble_rings(inner_way_ids, ways_coords) if inner_way_ids else []

        if len(outer_rings) == 1:
            geom_dict: dict[str, Any] = {
                "type": "Polygon",
                "coordinates": [outer_rings[0], *inner_rings],
            }
            shp_geom: Polygon | MultiPolygon = Polygon(outer_rings[0], holes=inner_rings or None)
        else:
            geom_dict = {
                "type": "MultiPolygon",
                "coordinates": [[ring] for ring in outer_rings],
            }
            shp_geom = MultiPolygon([Polygon(ring) for ring in outer_rings])

        feat = _build_building_feature(
            osm_id=f"osm_rel_{rel.attrib.get('id', '')}",
            tags=tags,
            geometry=geom_dict,
            shapely_geom=shp_geom,
            center_lat=center_lat,
            exclude_geom=exclude_geom,
        )
        if feat is not None:
            features.append(feat)

    return features


def get_surrounding_buildings(
    center_lat: float,
    center_lon: float,
    radius_m: float = 220.0,
    exclude_geom: Any | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Получить GeoJSON FeatureCollection окружающей застройки вокруг координат участка.

    Args:
        center_lat: Широта центра участка (WGS84).
        center_lon: Долгота центра участка (WGS84).
        radius_m: Радиус охвата в метрах от центра (по умолчанию 220м — достаточно для инсоляции).
        exclude_geom: Геометрия участка в WGS84 (Shapely Polygon), здания внутри которого исключаются.
        use_cache: Использовать ли локальный кэш на диске.

    Returns:
        GeoJSON FeatureCollection со зданиями (полигоны с properties: name, levels, height, building_type).
    """
    if abs(center_lat) < 1.0 and abs(center_lon) < 1.0:
        return {"type": "FeatureCollection", "features": []}

    cache_file = CACHE_DIR / f"osm_surroundings_{center_lat:.4f}_{center_lon:.4f}_{int(radius_m)}.geojson"

    # 1. Чтение из кэша
    if use_cache and cache_file.exists():
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("type") == "FeatureCollection":
                    cached_features = data.get("features", [])
                    return {
                        "type": "FeatureCollection",
                        "features": _filter_by_exclude_geom(cached_features, exclude_geom),
                    }
        except Exception:
            pass

    # 2. Запрос к OSM API (для малых радиусов) и перебор зеркал Overpass API
    headers = {"User-Agent": "Antigravity3DViewer/1.0 (urban_planning_ai)"}
    xml_bytes: bytes | None = None

    if radius_m < 180.0:
        dlat = radius_m / 111139.0
        dlon = radius_m / (111139.0 * math.cos(math.radians(center_lat)))
        min_lon = center_lon - dlon
        min_lat = center_lat - dlat
        max_lon = center_lon + dlon
        max_lat = center_lat + dlat
        url = f"https://api.openstreetmap.org/api/0.6/map?bbox={min_lon:.5f},{min_lat:.5f},{max_lon:.5f},{max_lat:.5f}"
        try:
            resp = requests.get(url, headers=headers, timeout=6)
            resp.raise_for_status()
            xml_bytes = resp.content
        except Exception as e_osm:
            print(f"[OSM Surroundings] Предупреждение: OSM API 0.6 недоступен ({e_osm}), переходим к Overpass API...")

    if xml_bytes is None:
        overpass_query = (
            f'[out:xml][timeout:8];'
            f'(way["building"](around:{int(radius_m)},{center_lat},{center_lon});'
            f'relation["building"](around:{int(radius_m)},{center_lat},{center_lon}););'
            f'(._;>;);out body;'
        )
        xml_bytes = _fetch_overpass_xml(overpass_query, headers=headers, timeout_s=8, tag="OSM Surroundings")

    if xml_bytes is None and radius_m > 380.0:
        fallback_r = 380
        fallback_q = (
            f'[out:xml][timeout:6];'
            f'(way["building"](around:{fallback_r},{center_lat},{center_lon});'
            f'relation["building"](around:{fallback_r},{center_lat},{center_lon}););'
            f'(._;>;);out body;'
        )
        try:
            resp_fb = requests.post(
                OVERPASS_MIRRORS[1],
                data={"data": fallback_q},
                headers=headers,
                timeout=6,
            )
            resp_fb.raise_for_status()
            if b"<osm" in resp_fb.content[:512]:
                xml_bytes = resp_fb.content
        except Exception as e_fb:
            print(f"[OSM Surroundings] Предупреждение: fallback R={fallback_r} недоступен ({e_fb}).")

    if xml_bytes is None:
        return {"type": "FeatureCollection", "features": []}

    try:
        # Парсим и кэшируем полный список зданий без exclude_geom, чтобы кэш не зависел от участка
        features = _parse_osm_xml(xml_bytes, center_lat=center_lat, exclude_geom=None)
    except Exception as e_parse:
        print(f"[OSM Surroundings] Ошибка парсинга OSM XML: {e_parse}")
        return {"type": "FeatureCollection", "features": []}

    fc = {
        "type": "FeatureCollection",
        "features": features,
    }

    # 3. Сохранение в кэш только при непустом успешном результате
    if features:
        try:
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(fc, f, ensure_ascii=False)
        except Exception:
            pass

    if exclude_geom is not None and not exclude_geom.is_empty:
        return {
            "type": "FeatureCollection",
            "features": _filter_by_exclude_geom(features, exclude_geom),
        }
    return fc


def _parse_osm_roads_xml(xml_bytes: bytes) -> list[dict[str, Any]]:
    """Разобрать OSM XML дорог (<way highway=...>) в список GeoJSON LineString Feature."""
    root = ET.fromstring(xml_bytes)

    nodes: dict[str, tuple[float, float]] = {}
    for node in root.findall("node"):
        nid = node.attrib.get("id")
        lat = node.attrib.get("lat")
        lon = node.attrib.get("lon")
        if nid and lat and lon:
            nodes[nid] = (float(lon), float(lat))

    features: list[dict[str, Any]] = []
    for way in root.findall("way"):
        tags = {tag.attrib["k"]: tag.attrib["v"] for tag in way.findall("tag") if "k" in tag.attrib and "v" in tag.attrib}
        if "highway" not in tags:
            continue

        nd_refs = [nd.attrib.get("ref") for nd in way.findall("nd") if "ref" in nd.attrib]
        coords = [nodes[ref] for ref in nd_refs if ref in nodes]
        if len(coords) < 2:
            continue

        features.append({
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": coords,
            },
            "properties": {
                "id": f"osm_road_{way.attrib.get('id', '')}",
                "highway": tags.get("highway", ""),
                "name": tags.get("name", ""),
            },
        })

    return features


def get_surrounding_roads(
    center_lat: float,
    center_lon: float,
    radius_m: float = 300.0,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Получить GeoJSON FeatureCollection магистральных дорог OSM вокруг координат участка."""
    if abs(center_lat) < 1.0 and abs(center_lon) < 1.0:
        return {"type": "FeatureCollection", "features": []}

    cache_file = CACHE_DIR / f"osm_roads_{center_lat:.4f}_{center_lon:.4f}_{int(radius_m)}.geojson"

    if use_cache and cache_file.exists():
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("type") == "FeatureCollection":
                    return data
        except Exception:
            pass

    overpass_query = (
        f'[out:xml][timeout:8];'
        f'(way["highway"~"motorway|trunk|primary|secondary|tertiary"](around:{int(radius_m)},{center_lat},{center_lon}););'
        f'(._;>;);out body;'
    )
    headers = {"User-Agent": "Antigravity3DViewer/1.0 (urban_planning_ai)"}

    xml_bytes = _fetch_overpass_xml(overpass_query, headers=headers, timeout_s=8, tag="OSM Roads")
    if xml_bytes is None:
        return {"type": "FeatureCollection", "features": []}

    try:
        features = _parse_osm_roads_xml(xml_bytes)
    except Exception as e:
        print(f"[OSM Roads] Предупреждение: Не удалось разобрать дороги OSM для [{center_lat:.4f}, {center_lon:.4f}]: {e}")
        return {"type": "FeatureCollection", "features": []}

    fc = {
        "type": "FeatureCollection",
        "features": features,
    }

    if features:
        try:
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(fc, f, ensure_ascii=False)
        except Exception:
            pass

    return fc
