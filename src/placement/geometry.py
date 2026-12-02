"""Геометрические расчеты и пространственный анализ для подсистемы расстановки."""

from __future__ import annotations

import math
from typing import Any, Sequence

from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from src.core.buildable_area import get_obb_dimensions
from src.models.building import Building

MIN_MERIDIAN_INSOLATION_ANGLE_DEG: float = 30.0
RECOMMENDED_MERIDIAN_ANGLE_DEG: float = 30.0


def angle_to_horizontal(angle_deg: float) -> float:
    """Вычислить угол наклона оси к горизонтали (оси Восток-Запад) в градусах [0, 90]."""
    a = abs(angle_deg) % 180.0
    if a > 90.0:
        a = 180.0 - a
    return a


def analyze_front_profile(poly: Polygon | MultiPolygon) -> dict[str, Any]:
    """Определить профиль ориентации фронтов участка/квартала и инсоляционные диапазоны по СанПиН."""
    if isinstance(poly, MultiPolygon):
        coords_lists = [list(p.exterior.coords) for p in poly.geoms]
    elif hasattr(poly, "exterior"):
        coords_lists = [list(poly.exterior.coords)]
    else:
        coords_lists = []

    edges: list[dict[str, Any]] = []
    total_len = 0.0

    for coords in coords_lists:
        for i in range(len(coords) - 1):
            p1, p2 = coords[i], coords[i + 1]
            dx = p2[0] - p1[0]
            dy = p2[1] - p1[1]
            length = math.hypot(dx, dy)
            if length < 10.0:
                continue
            ang_deg = math.degrees(math.atan2(dy, dx)) % 180.0
            ah = angle_to_horizontal(ang_deg)
            cat = "LATITUDINAL" if ah <= MIN_MERIDIAN_INSOLATION_ANGLE_DEG else "MERIDIONAL"
            edges.append({
                "p1": p1,
                "p2": p2,
                "length": round(length, 1),
                "angle": round(ang_deg, 1),
                "angle_to_horizontal": round(ah, 1),
                "category": cat,
            })
            total_len += length

    lat_edges = [e for e in edges if e["category"] == "LATITUDINAL"]
    mer_edges = [e for e in edges if e["category"] == "MERIDIONAL"]

    dom_lat_angle = max(lat_edges, key=lambda e: e["length"])["angle"] if lat_edges else 0.0
    dom_mer_angle = max(mer_edges, key=lambda e: e["length"])["angle"] if mer_edges else 90.0
    longest_edge = max(edges, key=lambda e: e["length"]) if edges else None
    primary_edge_angle = longest_edge["angle"] if longest_edge else dom_mer_angle

    return {
        "edges_count": len(edges),
        "total_perimeter": round(total_len, 1),
        "dominant_lat_angle": dom_lat_angle,
        "dominant_mer_angle": dom_mer_angle,
        "primary_edge_angle": primary_edge_angle,
        "edges": edges,
    }


def compute_row_positions(
    buildable: Polygon,
    angle: float,
    row_spacing: float,
    section_depth: float = 17.0,
) -> list[LineString]:
    """Вычислить центральные линии рядов с гарантированным отступом от границы зоны застройки."""
    length, width, _ = get_obb_dimensions(buildable)
    centroid = buildable.centroid
    cx, cy = centroid.x, centroid.y

    perp_angle_rad = math.radians(angle + 90.0)
    row_angle_rad = math.radians(angle)

    half_d = section_depth / 2.0 + 1.0
    usable_width = width - 2.0 * half_d

    if usable_width <= 0:
        usable_width = max(10.0, width * 0.5)
        num_rows = 1
        start_offset = 0.0
        actual_spacing = 0.0
    else:
        num_rows = max(1, int(usable_width / row_spacing) + 1)
        actual_spacing = usable_width / (num_rows - 1) if num_rows > 1 else 0.0
        total_w = (num_rows - 1) * actual_spacing
        start_offset = -total_w / 2.0

    row_lines: list[LineString] = []

    clip_poly = buildable.buffer(-0.5)
    if clip_poly.is_empty:
        clip_poly = buildable

    for i in range(num_rows):
        offset = start_offset + (i * actual_spacing if num_rows > 1 else 0.0)
        row_cx = cx + offset * math.cos(perp_angle_rad)
        row_cy = cy + offset * math.sin(perp_angle_rad)

        half_len = length
        x1 = row_cx - half_len * math.cos(row_angle_rad)
        y1 = row_cy - half_len * math.sin(row_angle_rad)
        x2 = row_cx + half_len * math.cos(row_angle_rad)
        y2 = row_cy + half_len * math.sin(row_angle_rad)

        clipped = LineString([(x1, y1), (x2, y2)]).intersection(clip_poly)
        if clipped.is_empty:
            continue

        if isinstance(clipped, LineString):
            if clipped.length > 0:
                row_lines.append(clipped)
        elif isinstance(clipped, MultiLineString):
            for geom in clipped.geoms:
                if isinstance(geom, LineString) and geom.length > 0:
                    row_lines.append(geom)

    return row_lines


def get_building_edges_with_normals(building: Building) -> list[dict[str, Any]]:
    """Извлечь наружные ребра здания с внешними нормалями и типами ('FACADE' или 'END')."""
    is_tower = (
        getattr(building, "typology", None) == "TOWER"
        or (len(building.sections) == 1 and getattr(building.sections[0].section_type, "category", "") == "TOWER")
    )
    fp = building.footprint
    polys = list(fp.geoms) if isinstance(fp, MultiPolygon) else [fp]

    edges: list[dict[str, Any]] = []
    for poly in polys:
        if not hasattr(poly, "exterior") or poly.is_empty:
            continue
        coords = list(poly.exterior.coords)
        if not poly.exterior.is_ccw:
            coords = coords[::-1]

        for i in range(len(coords) - 1):
            pA, pB = coords[i], coords[i + 1]
            dx = pB[0] - pA[0]
            dy = pB[1] - pA[1]
            length = math.hypot(dx, dy)
            if length < 0.1:
                continue
            line = LineString([pA, pB])
            # В CCW контуре внешняя нормаль направлена вправо: (dy/length, -dx/length)
            nx = dy / length
            ny = -dx / length
            mid_pt = ((pA[0] + pB[0]) / 2.0, (pA[1] + pB[1]) / 2.0)

            if is_tower:
                edge_type = "FACADE"
            else:
                edge_angle = math.degrees(math.atan2(dy, dx)) % 180.0
                closest_sec = min(building.sections, key=lambda s: Point(s.x, s.y).distance(line))
                sec_angle = closest_sec.angle % 180.0
                diff = abs(edge_angle - sec_angle)
                if diff > 90.0:
                    diff = 180.0 - diff
                edge_type = "END" if diff >= 45.0 else "FACADE"

            edges.append({
                "line": line,
                "pA": pA,
                "pB": pB,
                "normal": (nx, ny),
                "mid": mid_pt,
                "length": length,
                "type": edge_type,
            })
    return edges
