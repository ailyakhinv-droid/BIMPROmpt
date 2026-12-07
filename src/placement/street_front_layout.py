"""Модуль посадки застройки вдоль дорог и рёбер квартала (Street-Front / Edge-Following)."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.ops import unary_union

from src.models.building import Building
from src.models.section import SectionType
from src.placement.config import PlacementConfig
from src.placement.geometry import (
    MIN_MERIDIAN_INSOLATION_ANGLE_DEG,
    angle_to_horizontal,
    analyze_front_profile,
)
from src.placement.linear_layout import create_linears_on_line
from src.placement.mixed_layout import fill_remaining_space
from src.placement.normative_limits import is_section_compatible_with_height


def _get_road_geometry(engine: Any) -> Any | None:
    """Извлечь геометрию дорог из site.roads_result и внешних дорог OSM для приоритизации уличных фронтов."""
    site = getattr(engine, "site", None)
    if site is None:
        return None

    geoms = []
    roads_res = getattr(site, "roads_result", None)
    if roads_res is not None:
        for attr in ("road_polygons", "roads_union", "road_lines", "centerlines"):
            val = getattr(roads_res, attr, None)
            if val is None:
                continue
            if isinstance(val, (list, tuple)):
                geoms.extend([g for g in val if g is not None and not g.is_empty])
            elif hasattr(val, "is_empty") and not val.is_empty:
                geoms.append(val)

    ext_roads = getattr(site, "external_roads_metric", None)
    if ext_roads is not None and hasattr(ext_roads, "is_empty") and not ext_roads.is_empty:
        geoms.append(ext_roads)

    if not geoms:
        return None
    return unary_union(geoms)


def extract_block_edges(
    poly: Polygon,
    min_length: float = 25.0,
    road_geom: Any | None = None,
) -> list[dict[str, Any]]:
    """Извлечь рёбра полигона квартала с локальными углами и внутренними нормалями.

    Если передана геометрия дорог, рёбра сортируются по близости к дороге (уличный фронт
    в приоритете), иначе — по убыванию длины ребра.
    """
    if poly is None or poly.is_empty or not hasattr(poly, "exterior"):
        return []

    simplified = poly.simplify(1.0, preserve_topology=True)
    target_poly = simplified if isinstance(simplified, Polygon) and not simplified.is_empty else poly
    if isinstance(target_poly, MultiPolygon):
        target_poly = max(target_poly.geoms, key=lambda g: g.area)
    if not hasattr(target_poly, "exterior"):
        return []
    coords = list(target_poly.exterior.coords)
    if len(coords) < 3:
        return []

    edges: list[dict[str, Any]] = []
    for i in range(len(coords) - 1):
        p1, p2 = coords[i], coords[i + 1]
        dx = p2[0] - p1[0]
        dy = p2[1] - p1[1]
        length = math.hypot(dx, dy)
        if length < min_length:
            continue

        ux, uy = dx / length, dy / length
        nx, ny = -uy, ux
        mx, my = (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0
        if not poly.contains(Point(mx + nx * 1.0, my + ny * 1.0)):
            nx, ny = -nx, -ny
            if not poly.contains(Point(mx + nx * 1.0, my + ny * 1.0)):
                continue

        edge_angle = math.degrees(math.atan2(dy, dx)) % 180.0
        road_dist = Point(mx, my).distance(road_geom) if road_geom is not None else 0.0

        edges.append({
            "p1": (float(p1[0]), float(p1[1])),
            "p2": (float(p2[0]), float(p2[1])),
            "length": length,
            "angle": edge_angle,
            "normal": (nx, ny),
            "mid": (mx, my),
            "road_dist": road_dist,
        })

    if road_geom is not None:
        edges.sort(key=lambda e: (round(e["road_dist"] / 5.0), -e["length"]))
    else:
        edges.sort(key=lambda e: -e["length"])

    return edges


def _extract_linestrings(geom: Any) -> list[LineString]:
    """Собрать все LineString из результата пересечения геометрий."""
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom]
    if isinstance(geom, MultiLineString):
        return [g for g in geom.geoms if isinstance(g, LineString) and not g.is_empty]
    if hasattr(geom, "geoms"):
        res: list[LineString] = []
        for g in geom.geoms:
            res.extend(_extract_linestrings(g))
        return res
    return []


def _select_edge_sections(
    engine: Any,
    edge_angle: float,
    middle: SectionType,
    end: SectionType,
) -> tuple[SectionType, SectionType]:
    """Подобрать рядовую и торцевую секции для ребра с учётом инсоляции по СанПиН.

    При угле к горизонтали < 30° меридиональные секции (М) строго запрещены.
    На пологих диагоналях (< 45°) также предпочитаются широтные/универсальные секции,
    чтобы северо-западный фасад не терял инсоляцию.
    """
    ang_h = angle_to_horizontal(edge_angle)
    max_h_m = getattr(engine, "_max_building_height_m", None)
    if ang_h < max(MIN_MERIDIAN_INSOLATION_ANGLE_DEG, 45.0):
        m_pool = getattr(engine, "_middle_pool", [middle])
        lat_mids = [s for s in m_pool if not getattr(s, "is_meridian", False) and is_section_compatible_with_height(s, max_h_m)]
        if not lat_mids:
            lat_mids = [
                s for s in engine.library.get_middle_sections()
                if (getattr(s, "is_latitudinal", False) or getattr(s, "is_universal", False))
                and is_section_compatible_with_height(s, max_h_m)
            ]
        chosen_mid = lat_mids[0] if lat_mids else middle

        e_pool = getattr(engine, "_end_pool", [end])
        lat_ends = [s for s in e_pool if not getattr(s, "is_meridian", False) and is_section_compatible_with_height(s, max_h_m)]
        if not lat_ends:
            lat_ends = [
                s for s in engine.library.get_end_sections()
                if not getattr(s, "is_meridian", False) and is_section_compatible_with_height(s, max_h_m)
            ]
        chosen_end = lat_ends[0] if lat_ends else end
        return chosen_mid, chosen_end

    return middle, end


def _clamp_south_shading_height(
    candidate: Building,
    others: list[Building],
    engine: Any,
) -> None:
    """Понизить этажность южного корпуса, если он стоит слишком близко к северному соседу."""
    c_fp = candidate.footprint
    c_cent = c_fp.centroid
    max_allowed_h = candidate.height

    for other in others:
        o_fp = other.footprint
        o_cent = o_fp.centroid
        if c_cent.y >= o_cent.y:
            continue
        dy = o_cent.y - c_cent.y
        dx = abs(o_cent.x - c_cent.x)
        if dy <= dx * 0.4:
            continue

        dist = c_fp.distance(o_fp)
        if dist < max_allowed_h * 0.85:
            # Оставляем корпус на месте, но ограничиваем высоту, чтобы не затенять соседа
            max_allowed_h = min(max_allowed_h, max(18.0, dist * 1.15))

    if max_allowed_h < candidate.height - 0.5:
        for sec in candidate.sections:
            fh = getattr(sec, "floor_height", None) or 3.0
            gfh = getattr(sec, "ground_floor_height", None) or fh
            has_comm = getattr(sec.section_type, "has_commercial_ground", False)
            if has_comm:
                max_fl = 1 + int(max(0.0, max_allowed_h - gfh) // fh)
            else:
                max_fl = int(max_allowed_h // fh)
            clamped = engine._clamp_floors(sec.section_type, max(1, max_fl))
            sec.floors = min(sec.floors, clamped)


def _within_block_budget(engine: Any, buildings: list[Building], candidate: Building) -> bool:
    """Проверить, укладывается ли кандидат в пропорциональную квоту max_bcr подблока."""
    budget = getattr(engine, "_active_footprint_budget", None)
    if budget is None:
        return True
    cand_fp = candidate.total_building_area
    rem_total = getattr(engine, "_remaining_total_bcr_budget", None)
    if not buildings:
        return rem_total is None or cand_fp <= float(rem_total) * 1.005
    cur_fp = sum(b.total_building_area for b in buildings)
    return cur_fp + cand_fp <= float(budget) * 1.005


def _accept_candidate(
    engine: Any,
    candidate: Building,
    buildings: list[Building],
    prior_buildings: list[Building],
    placement_config: PlacementConfig,
) -> bool:
    """Проверить совместимость кандидата с границами, разрывами и бюджетом блока."""
    candidate.typology = "STREET_FRONT"
    if not _within_block_budget(engine, buildings, candidate):
        return False
    if not engine._fits_in_buildable(candidate):
        return False
    if any(
        candidate.footprint.intersects(pb.footprint) or candidate.footprint.distance(pb.footprint) < 10.0 - 1e-3
        for pb in prior_buildings
    ):
        return False
    if not engine._check_constraints(candidate, buildings, placement_config):
        return False
    _clamp_south_shading_height(candidate, prior_buildings + buildings, engine)
    return True


def _fallback_place_in_empty_block(
    engine: Any,
    poly: Polygon,
    buildings: list[Building],
    prior_buildings: list[Building],
    middle: SectionType,
    end: SectionType,
    floors: int,
    placement_config: PlacementConfig,
    core_angle: float,
) -> None:
    """Резервная посадка для квартала, оставшегося пустым после edge-following."""
    if engine._is_limit_reached(buildings, placement_config):
        return

    # 1. Пробуем линейную посадку с учётом ориентации и H_max
    for try_angle in (core_angle, (core_angle + 90.0) % 180.0):
        e_mid, e_end = _select_edge_sections(engine, try_angle, middle, end)
        cands = engine._generate_linear(poly, try_angle, e_mid, e_end, floors, placement_config)
        for b in cands:
            if _accept_candidate(engine, b, buildings, prior_buildings, placement_config):
                buildings.append(b)
                return

    # 2. Пробуем компактный 2-секционный корпус по оси через центроид/representative_point
    rep_pt = poly.representative_point()
    minx, miny, maxx, maxy = poly.bounds
    diag = math.hypot(maxx - minx, maxy - miny) + 20.0
    for try_angle in (core_angle, (core_angle + 90.0) % 180.0):
        e_mid, e_end = _select_edge_sections(engine, try_angle, middle, end)
        rad = math.radians(try_angle)
        dx, dy = math.cos(rad) * diag * 0.5, math.sin(rad) * diag * 0.5
        axis_line = LineString([(rep_pt.x - dx, rep_pt.y - dy), (rep_pt.x + dx, rep_pt.y + dy)])
        clipped = axis_line.intersection(poly.buffer(-(max(e_mid.depth, e_end.depth) / 2.0 + 0.5)))
        for seg in _extract_linestrings(clipped):
            if seg.length < e_end.width * 2.0:
                continue
            cands = create_linears_on_line(
                engine=engine,
                center_line=seg,
                middle=e_mid,
                end=e_end,
                floors=floors,
                angle=try_angle,
                placement_config=placement_config,
                line_index=0,
            )
            for b in cands:
                if _accept_candidate(engine, b, buildings, prior_buildings, placement_config):
                    buildings.append(b)
                    return

    # 3. Пробуем точечную башню/компактную секцию в ядре квартала
    max_h_m = getattr(engine, "_max_building_height_m", None)
    tower_cands = [
        s for s in (getattr(engine, "_tower_pool", None) or [])
        if is_section_compatible_with_height(s, max_h_m)
    ]
    if not tower_cands:
        tower_cands = [
            s for s in (getattr(engine, "_end_pool", None) or [end])
            if is_section_compatible_with_height(s, max_h_m)
        ]
    for t_sec in tower_cands:
        t_fl = engine._clamp_floors(t_sec, floors)
        if not is_section_compatible_with_height(t_sec, max_h_m):
            continue
        t_fl = max(t_sec.min_floors, t_fl)
        cands = engine._generate_tower_layout(poly, core_angle, t_sec, t_fl, placement_config)
        for b in cands:
            if _accept_candidate(engine, b, buildings, prior_buildings, placement_config):
                buildings.append(b)
                return


def _is_standalone_allowed_section(sec: SectionType) -> bool:
    """Проверить, разрешена ли секция как отдельностоящий 1-секционный корпус (только Б1 и М2)."""
    sid = (getattr(sec, "id", "") or "").lower()
    sname = (getattr(sec, "name", "") or "").lower()
    cat = (getattr(sec, "category", "") or "").upper()
    return "б1" in sname or "b1" in sid or cat == "TOWER" or "м2" in sname or "m2" in sid


def generate_street_front_layout(
    engine: Any,
    buildable: Polygon | MultiPolygon,
    middle: SectionType,
    end: SectionType,
    floors: int,
    placement_config: PlacementConfig,
    corner: SectionType | None = None,
    existing_buildings: list[Building] | None = None,
) -> list[Building]:
    """Сгенерировать застройку вдоль рёбер/дорог квартала с дозаполнением ядра."""
    if getattr(placement_config, "urban_courtyard", False):
        from src.placement.urban_courtyard_layout import generate_urban_courtyard_layout
        return generate_urban_courtyard_layout(
            engine=engine,
            buildable=buildable,
            middle=middle,
            end=end,
            floors=floors,
            placement_config=placement_config,
            corner=corner,
            existing_buildings=existing_buildings,
        )

    if buildable is None or buildable.is_empty:
        return []

    polys = (
        [p for p in buildable.geoms if isinstance(p, Polygon) and not p.is_empty and p.area >= 500.0]
        if isinstance(buildable, MultiPolygon)
        else [buildable]
    )

    buildings: list[Building] = []
    prior_buildings = list(existing_buildings) if existing_buildings else []
    road_geom = _get_road_geometry(engine)
    min_edge_len = max(25.0, end.width * 2.0 + 4.0)

    for poly in polys:
        if engine._is_limit_reached(buildings, placement_config):
            break

        poly_start_idx = len(buildings)
        edges = extract_block_edges(poly, min_length=min_edge_len, road_geom=road_geom)
        edges.sort(key=lambda e: e.get("length", 0.0), reverse=True)

        for edge_idx, edge in enumerate(edges):
            if engine._is_limit_reached(buildings, placement_config):
                break

            edge_angle = edge["angle"]
            e_mid, e_end = _select_edge_sections(engine, edge_angle, middle, end)

            half_depth = max(e_mid.depth, e_end.depth) / 2.0
            inner_zone = poly.buffer(-(half_depth + 0.5))
            if inner_zone.is_empty:
                continue

            nx, ny = edge["normal"]
            offset_dist = half_depth + 1.0
            p1, p2 = edge["p1"], edge["p2"]
            shifted_line = LineString([
                (p1[0] + nx * offset_dist, p1[1] + ny * offset_dist),
                (p2[0] + nx * offset_dist, p2[1] + ny * offset_dist),
            ])

            clipped = shifted_line.intersection(inner_zone)
            segments = _extract_linestrings(clipped)

            for seg in segments:
                if engine._is_limit_reached(buildings, placement_config):
                    break
                if seg.length < e_end.width * 2.0:
                    continue

                old_mid_pool = getattr(engine, "_middle_pool", None)
                old_has_pref = getattr(engine, "_has_preferred_sections", False)
                if angle_to_horizontal(edge_angle) < 45.0 and not getattr(e_mid, "is_meridian", False):
                    engine._middle_pool = [e_mid]
                    engine._has_preferred_sections = True
                try:
                    candidates = create_linears_on_line(
                        engine=engine,
                        center_line=seg,
                        middle=e_mid,
                        end=e_end,
                        floors=floors,
                        angle=edge_angle,
                        placement_config=placement_config,
                        line_index=edge_idx,
                    )
                finally:
                    if old_mid_pool is not None:
                        engine._middle_pool = old_mid_pool
                    engine._has_preferred_sections = old_has_pref

                for b in candidates:
                    if engine._is_limit_reached(buildings, placement_config):
                        break
                    if _accept_candidate(engine, b, buildings, prior_buildings, placement_config):
                        buildings.append(b)

        # Дозаполнение ядра квартала башнями/вставками на свободном пространстве
        front_prof = analyze_front_profile(poly)
        core_angle = (
            placement_config.placement_angle
            if placement_config.placement_angle is not None
            else front_prof["primary_edge_angle"]
        )
        if not engine._is_limit_reached(buildings, placement_config):
            before_core_count = len(buildings)
            fill_remaining_space(
                engine=engine,
                buildable=poly,
                buildings=buildings,
                angle=core_angle,
                middle=middle,
                end=end,
                floors=floors,
                placement_config=placement_config,
                corner=corner,
            )
            valid_core: list[Building] = []
            for idx_core in range(before_core_count, len(buildings)):
                cb = buildings[idx_core]
                cb.typology = "STREET_FRONT"
                if any(
                    cb.footprint.intersects(pb.footprint) or cb.footprint.distance(pb.footprint) < 10.0 - 1e-3
                    for pb in prior_buildings
                ):
                    continue
                _clamp_south_shading_height(cb, prior_buildings + buildings[:before_core_count] + valid_core, engine)
                valid_core.append(cb)
            buildings[before_core_count:] = valid_core

        # Резервная посадка, если квартал остался полностью пустым
        if len(buildings) == poly_start_idx and poly.area >= 500.0:
            _fallback_place_in_empty_block(
                engine=engine,
                poly=poly,
                buildings=buildings,
                prior_buildings=prior_buildings,
                middle=middle,
                end=end,
                floors=floors,
                placement_config=placement_config,
                core_angle=core_angle,
            )

        # Запрет отдельностоящих 1-секционных корпусов, кроме Б1 (TOWER) и М2
        buildings[poly_start_idx:] = [
            b for b in buildings[poly_start_idx:]
            if len(b.sections) != 1 or _is_standalone_allowed_section(b.sections[0].section_type)
        ]

    return buildings
