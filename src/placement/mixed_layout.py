"""Модуль генерации естественной квартальной и смешанной застройки (Mixed / AUTO layout)."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import unary_union

from src.core.buildable_area import get_obb_dimensions
from src.models.building import Building
from src.models.section import SectionType
from src.placement.config import PlacementConfig
from src.placement.linear_layout import create_linears_on_line
from src.placement.tower_layout import create_single_tower
from src.placement.u_shape_layout import (
    create_l_building,
    create_u_building,
    get_solar_courtyard_angle,
)


def fill_remaining_space(
    engine: Any,
    buildable: Polygon,
    buildings: list[Building],
    angle: float,
    middle: SectionType,
    end: SectionType,
    floors: int,
    placement_config: PlacementConfig,
    corner: SectionType | None = None,
) -> None:
    """Дозаполнить свободные части участка (фланги, уличный фронт) соразмерными корпусами («П + Г», «П + башни»)."""
    if engine._is_limit_reached(buildings, placement_config):
        return
    fire_gap = engine._get_fire_gap(floors)
    half_d = middle.depth / 2.0
    inner_buildable = buildable.buffer(-half_d)
    if inner_buildable.is_empty:
        return

    min_area = end.width * 2 * middle.depth
    min_clearance = max(fire_gap * 1.2 + 0.5, 18.5)

    if buildings:
        exclusion_polys = []
        for b in buildings:
            if b.typology == "U_SHAPE":
                # Внутренний двор П-образного дома защищаем от сквозной застройки,
                # а внешние отступы считаем строго от контура стен (footprint)
                exclusion_polys.append(unary_union([b.footprint.buffer(min_clearance), b.footprint.convex_hull]))
            else:
                exclusion_polys.append(b.footprint.buffer(min_clearance))
        occupied = unary_union(exclusion_polys)
        angles_to_try = [angle + 90.0, angle]
    else:
        occupied = Polygon()
        angles_to_try = [angle, angle + 90.0]

    remaining = inner_buildable.difference(occupied)

    rad_p = math.radians(angle)
    rad_n = math.radians(angle + 90.0)
    ux = (math.cos(rad_p), math.sin(rad_p))
    uy = (math.cos(rad_n), math.sin(rad_n))

    # 1. Посадка компактного Г-образного блока на просторные фланги
    corner_sec = corner or (
        getattr(engine, "_corner_pool", [None])[0]
        if getattr(engine, "_has_preferred_sections", False) and getattr(engine, "_corner_pool", None)
        else (engine.library.get_corner_sections()[0] if engine.library.get_corner_sections() else None)
    )
    if corner_sec is not None and not engine._is_limit_reached(buildings, placement_config):
        parts = remaining.geoms if isinstance(remaining, MultiPolygon) else [remaining]
        for part in parts:
            if engine._is_limit_reached(buildings, placement_config):
                break
            if not hasattr(part, "exterior") or part.is_empty or part.area < 1100.0:
                continue
            p_len, p_w, _ = get_obb_dimensions(part)
            if p_len < 32.0 or p_w < 22.0:
                continue

            c_pt = part.representative_point()
            court_angle = get_solar_courtyard_angle(placement_config, angle)
            is_sub_block = (
                getattr(engine, "_active_block_poly", None) is not None
                or getattr(getattr(engine, "site", None), "is_sub_block", False)
                or buildable.area <= 14000.0
            )
            # Для урбан-блоков пробуем как соосную ориентацию, так и развернутую на 180° для замыкания двора
            cand_angles = [court_angle, court_angle + 180.0, court_angle + 90.0, court_angle - 90.0] if is_sub_block else [court_angle]
            cand_l_shapes = [(1, 1), (1, 0), (0, 1), (0, 0)]
            l_placed = False
            for try_a in cand_angles:
                for nx, ny in cand_l_shapes:
                    cand_l = engine._try_place_with_nudge(
                        lambda tx, ty, mx=nx, my=ny, ca=try_a: create_l_building(
                            engine,
                            tx, ty, ca, middle, corner_sec, end, floors,
                            num_mid_x=mx, num_mid_y=my,
                            cascade_floors=placement_config.cascade_floors,
                            min_wing_floors=placement_config.min_wing_floors,
                        ),
                        c_pt.x, c_pt.y, ux, uy, buildings, placement_config
                    )
                    if cand_l:
                        buildings.append(cand_l)
                        occupied = unary_union([occupied, cand_l.footprint.buffer(min_clearance)])
                        remaining = inner_buildable.difference(occupied)
                        l_placed = True
                        break
                if l_placed:
                    break

    # 2. Посадка высотных башен-акцентов на просторных свободных флангах
    towers_allowed = getattr(placement_config, "allow_towers_in_mixed", True)
    if placement_config.preferred_section_ids:
        has_explicit_tower_in_pref = any(
            sid in [s.id for s in engine.library.get_tower_sections()]
            for sid in placement_config.preferred_section_ids
        )
        if not has_explicit_tower_in_pref:
            towers_allowed = False
        pref_tower_secs = [
            s for s in (getattr(engine, "_tower_pool", None) or engine.library.get_tower_sections())
            if s.id in placement_config.preferred_section_ids
        ]
        tower_secs = pref_tower_secs
    else:
        tower_secs = getattr(engine, "_tower_pool", None) or engine.library.get_tower_sections()

    if (
        towers_allowed
        and getattr(placement_config, "typology", "AUTO") in ("AUTO", "MIXED", "STREET_FRONT")
        and not engine._is_limit_reached(buildings, placement_config)
        and tower_secs
    ):
        cur_fp = sum(b.footprint.area for b in buildings)
        cur_bcr = (cur_fp / buildable.area * 100.0) if buildable.area > 0 else 0.0
        if cur_bcr < 18.0 and buildable.area >= 4500.0:
            max_extra_towers = max(3, int(buildable.area // 1800))
        else:
            max_extra_towers = max(2, int(buildable.area // 4500))
        towers_added = 0
        while towers_added < max_extra_towers and not engine._is_limit_reached(buildings, placement_config):
            t_parts = remaining.geoms if isinstance(remaining, MultiPolygon) else [remaining]
            placed_in_iteration = False
            for p in t_parts:
                if engine._is_limit_reached(buildings, placement_config):
                    break
                if not hasattr(p, "exterior") or p.is_empty:
                    continue
                for tower_sec in tower_secs:
                    t_min_a = tower_sec.width * tower_sec.depth * 1.05
                    if p.is_empty or p.area < t_min_a:
                        continue

                    pts_to_test = [p.representative_point(), p.centroid]
                    half_w = max(tower_sec.width, tower_sec.depth) / 2.0
                    safe_p = p.buffer(-half_w)
                    if not safe_p.is_empty:
                        pts_to_test.append(safe_p.representative_point())
                        pts_to_test.append(safe_p.centroid)
                        p_minx, p_miny, p_maxx, p_maxy = safe_p.bounds
                        step_grid = max(28.0, tower_sec.width + 12.0)
                        gx = p_minx + step_grid * 0.5
                        while gx < p_maxx:
                            gy = p_miny + step_grid * 0.5
                            while gy < p_maxy:
                                g_pt = Point(gx, gy)
                                if safe_p.contains(g_pt):
                                    pts_to_test.append(g_pt)
                                gy += step_grid
                            gx += step_grid

                    p_len_t, p_w_t, p_ang_t = get_obb_dimensions(p)
                    if p_len_t >= (tower_sec.width + min_clearance):
                        rad_a = math.radians(p_ang_t)
                        u_dx, u_dy = math.cos(rad_a), math.sin(rad_a)
                        c_x, c_y = p.centroid.x, p.centroid.y
                        d_span = p_len_t * 0.25
                        pts_to_test.extend([
                            Point(c_x + d_span * u_dx, c_y + d_span * u_dy),
                            Point(c_x - d_span * u_dx, c_y - d_span * u_dy),
                        ])

                    target_t_f = max(floors, getattr(tower_sec, "default_floors", 24))
                    t_floors = engine._clamp_floors(tower_sec, target_t_f)
                    for pt in pts_to_test:
                        if not p.contains(pt):
                            continue
                        cand_tower = engine._create_single_tower(pt.x, pt.y, angle, tower_sec, t_floors)
                        if engine._fits_in_buildable(cand_tower) and engine._check_constraints(
                            cand_tower, buildings, placement_config
                        ):
                            buildings.append(cand_tower)
                            occupied = unary_union([occupied, cand_tower.footprint.buffer(min_clearance)])
                            remaining = inner_buildable.difference(occupied)
                            placed_in_iteration = True
                            towers_added += 1
                            break
                    if placed_in_iteration:
                        break
                if placed_in_iteration:
                    break
            if not placed_in_iteration:
                break

    # 3. Дозаполнение оставшихся полос и узких участков линейными корпусами
    for cand_ang in angles_to_try:
        parts = remaining.geoms if isinstance(remaining, MultiPolygon) else [remaining]
        for part in parts:
            if not hasattr(part, "exterior") or part.is_empty or part.area < min_area:
                continue

            rad = math.radians(cand_ang)
            u_x, u_y = math.cos(rad), math.sin(rad)
            p_x, p_y = -math.sin(rad), math.cos(rad)

            coords = list(part.exterior.coords)
            proj = [x * p_x + y * p_y for x, y in coords]
            t_min, t_max = min(proj), max(proj)
            span = t_max - t_min

            step = middle.depth + max(fire_gap, 15.0)
            t_vals = []
            cur_t = t_min
            while cur_t <= t_max:
                t_vals.append(cur_t)
                cur_t += step
            if not t_vals or (t_max - t_vals[-1]) > step * 0.5:
                t_vals.append(t_max)

            ray_len = max(span, 300.0)

            for t in t_vals:
                lx = t * p_x
                ly = t * p_y

                p1 = (lx - ray_len * u_x, ly - ray_len * u_y)
                p2 = (lx + ray_len * u_x, ly + ray_len * u_y)
                raw_line = LineString([p1, p2]).intersection(part)

                if raw_line.is_empty:
                    continue

                if isinstance(raw_line, LineString):
                    segs = [raw_line]
                elif hasattr(raw_line, "geoms"):
                    segs = [g for g in raw_line.geoms if isinstance(g, LineString)]
                else:
                    segs = []
                for seg in segs:
                    if seg.length < end.width * 2:
                        continue

                    fl = (
                        max(placement_config.min_wing_floors, floors - 3)
                        if (round(cand_ang % 180) != round(angle % 180))
                        else floors
                    )
                    cands = create_linears_on_line(
                        engine, seg, middle, end, fl, cand_ang, placement_config
                    )
                    for cand in cands:
                        if engine._is_limit_reached(buildings, placement_config):
                            break
                        if engine._fits_in_buildable(cand) and engine._check_constraints(
                            cand, buildings, placement_config
                        ):
                            buildings.append(cand)
                            occupied = unary_union([occupied, cand.footprint.buffer(min_clearance)])
                            remaining = inner_buildable.difference(occupied)


def generate_mixed_layout(
    engine: Any,
    buildable: Polygon,
    angle: float,
    middle: SectionType,
    corner: SectionType,
    end: SectionType,
    floors: int,
    placement_config: PlacementConfig,
) -> list[Building]:
    """Генерация естественной квартальной застройки с дворами.

    Размещает ряд солнечных П-образных дворов в южной / центральной части,
    а в северной части формирует линейный уличный фронт.
    """
    length, width, _ = get_obb_dimensions(buildable)
    centroid = buildable.centroid
    buildings: list[Building] = []

    court_angle = get_solar_courtyard_angle(placement_config, angle)
    fire_gap = engine._get_fire_gap(floors, is_parallel=True)

    num_back = 1 if middle.width > 35.0 or placement_config.max_sections_per_building < 7 else 2
    cfg_dict = getattr(engine, "config", {})
    passage_gap = float(cfg_dict.get("passage_gap_min", 18.0))
    side_gap = max(fire_gap, passage_gap)

    if num_back == 2:
        u_w_1 = corner.width * 2 + middle.width
        u_w_2 = corner.width * 2 + 2 * middle.width
        if (2 * u_w_1 + side_gap <= length) and (2 * u_w_2 + side_gap > length):
            num_back = 1

    num_wing = 1 if (middle.width > 35.0 or width < 140.0) else 2

    max_sec = placement_config.max_sections_per_building
    min_sec = placement_config.min_sections_per_building
    can_place_u = max_sec >= 5

    u_w = corner.width * 2 + num_back * middle.width
    u_h = middle.depth + num_wing * middle.width + end.width
    u_step_x = u_w + side_gap

    cols = max(1, int((length + side_gap) / u_step_x))
    if cols > 1 and (cols * u_w + (cols - 1) * side_gap) > (length - 10.0):
        cols = max(1, cols - 1)

    span_x = (cols - 1) * u_step_x
    start_ox = -span_x / 2.0

    rad_p = math.radians(angle)
    rad_n = math.radians(angle + 90.0)
    ux = (math.cos(rad_p), math.sin(rad_p))
    uy = (math.cos(rad_n), math.sin(rad_n))

    is_sub_block = (
        getattr(engine, "_active_block_poly", None) is not None
        or getattr(getattr(engine, "site", None), "is_sub_block", False)
        or buildable.area <= 14000.0
    )
    if width >= 110.0:
        target_oy = -width / 2.0 + u_h / 2.0 + 8.0
    elif width >= 55.0 and is_sub_block:
        eff_h = min(u_h, 45.0)
        target_oy = -width / 2.0 + eff_h / 2.0 + 4.0
    else:
        target_oy = 0.0

    for col in range(cols):
        if engine._is_limit_reached(buildings, placement_config):
            break
        ox = start_ox + col * u_step_x
        px = centroid.x + ox * ux[0] + target_oy * uy[0]
        py = centroid.y + ox * ux[1] + target_oy * uy[1]

        if can_place_u:
            if placement_config.asymmetric_wings:
                if middle.width > 35.0:
                    cand_wings = [(1, 1), (1, 0), (0, 1), (0, 0)]
                elif col % 2 == 0:
                    cand_wings = [(2, 1), (1, 2), (1, 1), (1, 0), (0, 1), (0, 0)]
                else:
                    cand_wings = [(1, 2), (2, 1), (1, 1), (0, 1), (1, 0), (0, 0)]
            else:
                cand_wings = [(num_wing, num_wing), (1, 1), (0, 0)]
            cand_wings = [
                (wl, wr) for wl, wr in cand_wings
                if min_sec <= (4 + num_back + wl + wr) <= max_sec
            ]
        else:
            cand_wings = []

        cand_l_shapes = [(num_back, 1), (num_back, 0), (1, 1), (1, 0), (0, 0)]
        cand_l_shapes = [
            (nx, ny) for nx, ny in cand_l_shapes
            if min_sec <= (3 + nx + ny) <= max_sec
        ]

        placed = False
        for n_wl, n_wr in cand_wings:
            cand_u = engine._try_place_with_nudge(
                lambda tx, ty, wl=n_wl, wr=n_wr: create_u_building(
                    engine,
                    tx, ty, court_angle, middle, corner, end, floors,
                    num_back, wl, wr,
                    cascade_floors=placement_config.cascade_floors,
                    min_wing_floors=placement_config.min_wing_floors,
                ),
                px, py, ux, uy, buildings, placement_config
            )
            if cand_u:
                buildings.append(cand_u)
                placed = True
                break

        if placed:
            continue

        for nx, ny in cand_l_shapes:
            cand_l = engine._try_place_with_nudge(
                lambda tx, ty, mx=nx, my=ny: create_l_building(
                    engine,
                    tx, ty, court_angle, middle, corner, end, floors,
                    num_mid_x=mx, num_mid_y=my,
                    cascade_floors=placement_config.cascade_floors,
                    min_wing_floors=placement_config.min_wing_floors,
                ),
                px, py, ux, uy, buildings, placement_config
            )
            if cand_l:
                buildings.append(cand_l)
                break

    if not engine._is_limit_reached(buildings, placement_config):
        fill_remaining_space(
            engine, buildable, buildings, angle, middle, end, floors, placement_config, corner=corner
        )

    return engine._enforce_normative_limits(buildings, placement_config)
