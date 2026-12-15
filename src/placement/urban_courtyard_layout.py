"""Модуль генерации компактной квартально-дворовой застройки (Urban Courtyard Layout)."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.ops import unary_union

from src.core.buildable_area import get_obb_dimensions
from src.models.building import Building, PlacedSection
from src.models.section import SectionType
from src.placement.config import PlacementConfig
from src.placement.geometry import MIN_MERIDIAN_INSOLATION_ANGLE_DEG, angle_to_horizontal
from src.placement.linear_layout import create_linears_on_line
from src.placement.normative_limits import is_section_compatible_with_height
from src.placement.street_front_layout import (
    _accept_candidate,
    _clamp_south_shading_height,
    _extract_linestrings,
)
from src.placement.u_shape_layout import (
    create_l_building,
    create_u_building,
    get_solar_courtyard_angle,
)


def subdivide_compact_blocks(
    poly: Polygon,
    corridor_width: float = 16.0,
    max_block_area: float = 18000.0,
    min_part_area: float = 4000.0,
    depth: int = 0,
) -> list[Polygon]:
    """Рекурсивно нарезать крупные участки (> 1.8 га) пешеходными бульварами на цельные дворы 0.6–1.8 га."""
    if poly is None or poly.is_empty or poly.area < 500.0:
        return []
    if poly.area <= max_block_area or depth >= 5:
        return [poly]

    obb_len, obb_w, obb_angle = get_obb_dimensions(poly)
    if obb_len < 95.0:
        return [poly]

    centroid = poly.centroid
    perp_rad = math.radians((obb_angle + 90.0) % 180.0)
    half_span = max(obb_len, obb_w) * 1.5 + 50.0
    dx = math.cos(perp_rad) * half_span
    dy = math.sin(perp_rad) * half_span

    split_line = LineString([
        (centroid.x - dx, centroid.y - dy),
        (centroid.x + dx, centroid.y + dy),
    ])
    corridor = split_line.buffer(corridor_width / 2.0, cap_style=2)
    diff = poly.difference(corridor)

    if diff.is_empty:
        return [poly]

    if isinstance(diff, Polygon):
        parts = [diff] if diff.area >= 500.0 else []
    elif isinstance(diff, MultiPolygon):
        parts = [g for g in diff.geoms if isinstance(g, Polygon) and not g.is_empty and g.area >= 500.0]
    elif hasattr(diff, "geoms"):
        parts = [g for g in diff.geoms if isinstance(g, Polygon) and not g.is_empty and g.area >= 500.0]
    else:
        parts = []

    if len(parts) < 2 or any(p.area < min_part_area for p in parts):
        return [poly]

    result: list[Polygon] = []
    for part in parts:
        result.extend(
            subdivide_compact_blocks(
                part,
                corridor_width=corridor_width,
                max_block_area=max_block_area,
                min_part_area=min_part_area,
                depth=depth + 1,
            )
        )
    return result


def _pick_base_sections(
    engine: Any,
    middle: SectionType,
    corner: SectionType,
    end: SectionType,
    base_mid_floors: int,
) -> tuple[SectionType, SectionType, SectionType]:
    """Подобрать базовые секции (рядовые, угловые, торцевые), совместимые со среднеэтажным периметром."""
    max_h_m = getattr(engine, "_max_building_height_m", None)

    def _compat(pool: list[SectionType], fallback: SectionType) -> SectionType:
        valid = [
            s for s in pool
            if is_section_compatible_with_height(s, max_h_m)
            and s.min_floors <= base_mid_floors <= s.max_floors
        ]
        if valid:
            return min(valid, key=lambda s: abs(s.default_floors - base_mid_floors))
        valid_h = [s for s in pool if is_section_compatible_with_height(s, max_h_m)]
        if valid_h:
            return min(valid_h, key=lambda s: s.min_floors)
        return fallback

    mid_pool = getattr(engine, "_middle_pool", None) or engine.library.get_middle_sections()
    cor_pool = getattr(engine, "_corner_pool", None) or engine.library.get_corner_sections()
    end_pool = getattr(engine, "_end_pool", None) or engine.library.get_end_sections()

    base_mid = _compat(list(mid_pool), middle)
    base_cor = _compat(list(cor_pool), corner)
    base_end = _compat(list(end_pool), end)
    return base_mid, base_cor, base_end


def _pick_dominant_section_type(
    engine: Any,
    dom_floors: int,
) -> SectionType | None:
    """Найти компактную акцентную секцию (например, Б1) для встроенной доминанты в периметре."""
    max_h_m = getattr(engine, "_max_building_height_m", None)
    candidates: list[SectionType] = []
    for pool_name in ("_tower_pool", "_end_pool", "_corner_pool"):
        pool = getattr(engine, pool_name, None) or []
        for s in pool:
            if s not in candidates:
                candidates.append(s)
    for s in engine.library.get_all():
        if s not in candidates:
            candidates.append(s)

    viable = [
        s for s in candidates
        if not getattr(s, "is_meridian", False)
        and s.max_floors >= dom_floors
        and is_section_compatible_with_height(s, max_h_m)
    ]
    if not viable:
        viable = [
            s for s in candidates
            if not getattr(s, "is_meridian", False)
            and s.max_floors > 9
            and is_section_compatible_with_height(s, max_h_m)
        ]
    if not viable:
        return None
    return min(viable, key=lambda s: (s.width * s.depth, abs(s.max_floors - dom_floors)))


def _try_upgrade_dominant_section(
    sections: list[PlacedSection],
    dom_idx: int,
    dom_type: SectionType,
    dom_floors: int,
    sub_poly: Polygon,
    engine: Any,
    mean_x: float,
    mean_y: float,
) -> PlacedSection | None:
    """Заменить угловую/северную секцию на акцентную без наложений и выхода за границы блока."""
    orig = sections[dom_idx]
    orig_fp = orig.footprint
    others = [s for idx, s in enumerate(sections) if idx != dom_idx]
    orig_neighbors = [o for o in others if orig_fp.distance(o.footprint) <= 0.15]
    fl = engine._clamp_floors(dom_type, dom_floors)

    out_dx = orig.x - mean_x
    out_dy = orig.y - mean_y
    out_len = math.hypot(out_dx, out_dy) or 1.0
    ux, uy = out_dx / out_len, out_dy / out_len

    for rot_offset in (0.0, 90.0):
        cand_angle = (orig.angle + rot_offset) % 360.0
        eff_w = dom_type.width if rot_offset == 0.0 else dom_type.depth
        eff_d = dom_type.depth if rot_offset == 0.0 else dom_type.width

        dw = max(0.0, (eff_w - orig.section_type.width) / 2.0)
        dd = max(0.0, (eff_d - orig.section_type.depth) / 2.0)

        rad = math.radians(orig.angle)
        ax_x, ax_y = math.cos(rad), math.sin(rad)
        perp_x, perp_y = -math.sin(rad), math.cos(rad)

        sx_sign = 1.0 if (ux * ax_x + uy * ax_y) >= 0 else -1.0
        sy_sign = 1.0 if (ux * perp_x + uy * perp_y) >= 0 else -1.0

        shift_candidates = [
            (sx_sign * ax_x * dw + sy_sign * perp_x * dd, sx_sign * ax_y * dw + sy_sign * perp_y * dd),
            (0.0, 0.0),
            (ux * max(dw, dd), uy * max(dw, dd)),
            (ax_x * dw, ax_y * dw),
            (-ax_x * dw, -ax_y * dw),
            (perp_x * dd, perp_y * dd),
            (-perp_x * dd, -perp_y * dd),
        ]

        for dx, dy in shift_candidates:
            cand = PlacedSection(
                section_type=dom_type,
                x=round(orig.x + dx, 4),
                y=round(orig.y + dy, 4),
                angle=cand_angle,
                floors=fl,
                is_flipped=orig.is_flipped,
                floor_height=orig.floor_height or getattr(dom_type, "floor_height", 3.0),
                ground_floor_height=orig.ground_floor_height or getattr(dom_type, "ground_floor_height", None),
            )
            cand_fp = cand.footprint
            outer_bounds = getattr(getattr(engine, "site", None), "buildable_area", None) or sub_poly
            if not outer_bounds.contains(cand_fp):
                continue
            if not sub_poly.buffer(2.5).contains(cand_fp):
                continue
            if any(cand_fp.buffer(-0.05).intersects(o.footprint) for o in others):
                continue
            if orig_neighbors and any(cand_fp.distance(nb.footprint) > 0.15 for nb in orig_neighbors):
                continue
            return cand

    return None


def _apply_stepped_courtyard_heights(
    building: Building,
    sub_poly: Polygon,
    engine: Any,
    placement_config: PlacementConfig,
    alt_corner: bool = False,
    allow_dominant_upgrade: bool = True,
) -> Building:
    """Назначить переменную этажность периметра и встроенную северную/угловую доминанту."""
    sections = list(building.sections)
    if not sections:
        return building

    max_f_h = getattr(engine, "_max_floors_from_h", None)
    tgt = placement_config.target_floors or 8

    base_low = getattr(placement_config, "courtyard_base_floors_min", None) or max(5, tgt - 2)
    base_mid = getattr(placement_config, "courtyard_base_floors_max", None) or min(9, max(base_low + 1, tgt))
    dom_floors = (
        (getattr(placement_config, "courtyard_dominant_floors", None) or max_f_h or tgt)
        if allow_dominant_upgrade
        else base_mid
    )
    if max_f_h is not None:
        base_low = min(base_low, max_f_h)
        base_mid = min(base_mid, max_f_h)
        dom_floors = min(dom_floors, max_f_h)

    ys = [s.y for s in sections]
    min_y, max_y = min(ys), max(ys)
    span_y = max(1.0, max_y - min_y)
    mean_x = sum(s.x for s in sections) / len(sections)
    mean_y = sum(ys) / len(sections)

    # Выбираем 1-ю доминанту: северная угловая (или альтернативный угол при alt_corner=True)
    corner_indices = [i for i, s in enumerate(sections) if s.section_type.category == "CORNER"]
    dom_candidates = corner_indices if corner_indices else list(range(len(sections)))
    sorted_cands = sorted(dom_candidates, key=lambda i: (sections[i].y, -abs(sections[i].x - mean_x)), reverse=True)
    dom_idx = sorted_cands[1] if (alt_corner and len(sorted_cands) >= 2) else sorted_cands[0]

    # Вторая ступень акцента (другой северный угол или северная секция)
    second_idx: int | None = None
    if len(sections) >= 5:
        rem = [i for i in dom_candidates if i != dom_idx]
        if not rem:
            rem = [i for i in range(len(sections)) if i != dom_idx]
        if rem:
            second_idx = max(rem, key=lambda i: sections[i].y)

    # Переменная этажность по всем секциям периметра
    for i, s in enumerate(sections):
        if i == dom_idx:
            s.floors = engine._clamp_floors(s.section_type, dom_floors)
            continue
        if second_idx is not None and i == second_idx:
            step_fl = min(dom_floors, max(base_mid, min(12, dom_floors - 3))) if dom_floors > base_mid else base_mid
            s.floors = engine._clamp_floors(s.section_type, step_fl)
            continue

        y_norm = (s.y - min_y) / span_y
        if y_norm <= 0.35:
            req_f = base_low
        elif y_norm < 0.75:
            req_f = round((base_low + base_mid) / 2.0)
        else:
            req_f = base_mid
        s.floors = engine._clamp_floors(s.section_type, req_f)

    # Если dom_floors > max_floors угловой секции, подменяем только на секцию совместимой глубины (без ступенек на углах)
    if dom_floors > sections[dom_idx].section_type.max_floors:
        dom_type = _pick_dominant_section_type(engine, dom_floors)
        upgraded = None
        if dom_type is not None and abs(dom_type.depth - sections[dom_idx].section_type.depth) <= 5.0:
            upgraded = _try_upgrade_dominant_section(
                sections, dom_idx, dom_type, dom_floors, sub_poly, engine, mean_x, mean_y
            )
            if upgraded is not None:
                sections[dom_idx] = upgraded
        if upgraded is None:
            # Резервный вариант доминанты: апгрейд северной линейной секции до М2 (10–25 эт., та же глубина 17 м)
            m2_secs = [
                s for s in engine.library.get_all()
                if ("м2" in s.name.lower() or "m2" in s.id.lower()) and s.min_floors <= dom_floors <= s.max_floors
            ]
            if m2_secs:
                m2_sec = m2_secs[0]
                lin_cands = [
                    i for i, sec in enumerate(sections)
                    if sec.section_type.category != "CORNER" and abs(sec.section_type.depth - m2_sec.depth) <= 1.0
                ]
                lin_cands.sort(key=lambda i: sections[i].y, reverse=True)
                for li in lin_cands:
                    up_m2 = _try_upgrade_dominant_section(
                        sections, li, m2_sec, dom_floors, sub_poly, engine, mean_x, mean_y
                    )
                    if up_m2 is not None:
                        sections[li] = up_m2
                        break

    return Building(sections=sections, typology="STREET_FRONT")


def _try_south_closing_bar(
    u_building: Building,
    u_angle: float,
    sub_poly: Polygon,
    engine: Any,
    buildings: list[Building],
    prior_buildings: list[Building],
    placement_config: PlacementConfig,
    base_low: int,
) -> None:
    """Если южный раскрытый фронт П-образного двора достаточно широк, добавить низкий (5-6 эт.) южный бар с проходами >= 12 м."""
    end_pool = [
        s for s in (getattr(engine, "_end_pool", None) or engine.library.get_end_sections())
        if not getattr(s, "is_meridian", False)
        and is_section_compatible_with_height(s, getattr(engine, "_max_building_height_m", None))
    ]
    if not end_pool:
        return
    bar_sec = min(end_pool, key=lambda s: s.width)
    bar_fl = engine._clamp_floors(bar_sec, min(6, max(5, base_low)))

    rad_open = math.radians((u_angle - 90.0) % 360.0)
    ox, oy = math.cos(rad_open), math.sin(rad_open)
    rad_bar = math.radians(u_angle % 180.0)
    bx, by = math.cos(rad_bar), math.sin(rad_bar)

    u_fp = u_building.footprint
    u_cent = u_fp.centroid
    minx, miny, maxx, maxy = sub_poly.bounds
    diag = math.hypot(maxx - minx, maxy - miny)

    for dist_from_cent in (diag * 0.30, diag * 0.36, diag * 0.24):
        cx = u_cent.x + ox * dist_from_cent
        cy = u_cent.y + oy * dist_from_cent
        line = LineString([(cx - bx * 40.0, cy - by * 40.0), (cx + bx * 40.0, cy + by * 40.0)])
        clipped = line.intersection(sub_poly.buffer(-(bar_sec.depth / 2.0 + 0.5)))
        for seg in _extract_linestrings(clipped):
            if seg.length < bar_sec.width * 2.0:
                continue
            cands = create_linears_on_line(
                engine=engine,
                center_line=seg,
                middle=bar_sec,
                end=bar_sec,
                floors=bar_fl,
                angle=u_angle % 180.0,
                placement_config=placement_config,
                line_index=0,
            )
            for cand in cands:
                if len(cand.sections) < 2:
                    continue
                if cand.footprint.distance(u_fp) < 12.0:
                    continue
                if _accept_candidate(engine, cand, buildings, prior_buildings, placement_config):
                    buildings.append(cand)
                    return


def _try_place_courtyard_tower(
    sub_poly: Polygon,
    obb_angle: float,
    engine: Any,
    buildings: list[Building],
    prior_buildings: list[Building],
    placement_config: PlacementConfig,
    dom_floors: int,
) -> Building | None:
    """Попробовать посадить отдельно стоящую высотную башню в свободном кармане субблока."""
    dom_type = _pick_dominant_section_type(engine, dom_floors)
    if dom_type is None:
        return None
    dom_fl = engine._clamp_floors(dom_type, dom_floors)
    margin = max(dom_type.width, dom_type.depth) / 2.0 + 1.0
    safe_zone = sub_poly.buffer(-margin)
    if safe_zone.is_empty:
        return None

    minx, miny, maxx, maxy = safe_zone.bounds
    pts: list[tuple[float, float]] = []
    for iy in range(4, -1, -1):
        py = miny + (maxy - miny) * (iy / 4.0) if maxy > miny else miny
        for ix in range(5):
            px = minx + (maxx - minx) * (ix / 4.0) if maxx > minx else minx
            if safe_zone.covers(LineString([(px, py), (px, py)])):
                pts.append((px, py))

    for px, py in pts:
        for ang in (obb_angle % 180.0, (obb_angle + 90.0) % 180.0):
            cand = Building(
                sections=[PlacedSection(section_type=dom_type, x=px, y=py, angle=ang, floors=dom_fl)],
                typology="TOWER",
            )
            if _accept_candidate(engine, cand, buildings, prior_buildings, placement_config):
                return cand
    return None


def generate_urban_courtyard_layout(
    engine: Any,
    buildable: Polygon | MultiPolygon,
    middle: SectionType,
    end: SectionType,
    floors: int,
    placement_config: PlacementConfig,
    corner: SectionType | None = None,
    existing_buildings: list[Building] | None = None,
) -> list[Building]:
    """Сгенерировать компактную квартально-дворовую застройку (урбан-блоки 0.45–0.80 га, П/Г-корпуса со встроенными доминантами)."""
    if buildable is None or buildable.is_empty:
        return []

    raw_polys = (
        [p for p in buildable.geoms if isinstance(p, Polygon) and not p.is_empty and p.area >= 500.0]
        if isinstance(buildable, MultiPolygon)
        else [buildable]
    )

    user_gap = float(getattr(placement_config, "min_building_gap_m", 0.0) or 0.0)
    corridor_w = max(20.0, user_gap)
    max_blk_area = 16000.0 if (placement_config.max_sections_per_building or 8) <= 6 else 18000.0

    sub_blocks: list[Polygon] = []
    for p in raw_polys:
        sub_blocks.extend(subdivide_compact_blocks(p, corridor_width=corridor_w, max_block_area=max_blk_area))

    if not sub_blocks:
        return []

    tgt = placement_config.target_floors or floors or 8
    base_low = getattr(placement_config, "courtyard_base_floors_min", None) or max(5, tgt - 2)
    base_mid = getattr(placement_config, "courtyard_base_floors_max", None) or min(9, max(base_low + 1, tgt))

    base_cor = corner or middle
    base_mid_sec, base_cor_sec, base_end_sec = _pick_base_sections(
        engine, middle, base_cor, end, base_mid
    )

    buildings: list[Building] = []
    prior_buildings = list(existing_buildings) if existing_buildings else []
    old_block_poly = getattr(engine, "_active_block_poly", None)

    u_shapes = [
        (4, 4, 4), (4, 3, 3), (3, 3, 3), (3, 2, 2),
        (2, 2, 2), (2, 1, 1), (1, 2, 2), (1, 1, 1),
        (1, 1, 0), (1, 0, 1),
    ]
    l_shapes = [
        (4, 4), (4, 3), (3, 3), (3, 2),
        (2, 2), (2, 1), (1, 2), (1, 1), (1, 0), (0, 1),
    ]

    style = getattr(placement_config, "courtyard_style", "U_DEFAULT")
    dom_target = getattr(placement_config, "courtyard_dominant_floors", None) or getattr(engine, "_max_floors_from_h", None) or base_mid

    try:
        for sub_idx, sub_poly in enumerate(sub_blocks):
            if engine._is_limit_reached(buildings, placement_config):
                break

            engine._active_block_poly = sub_poly
            obb = sub_poly.minimum_rotated_rectangle
            obb_cx, obb_cy = obb.centroid.x, obb.centroid.y
            rep_pt = sub_poly.representative_point()
            centers = [(obb_cx, obb_cy)]
            if math.hypot(rep_pt.x - obb_cx, rep_pt.y - obb_cy) > 3.0:
                centers.append((rep_pt.x, rep_pt.y))

            _, _, obb_angle = get_obb_dimensions(sub_poly)
            solar_angle = get_solar_courtyard_angle(placement_config, obb_angle)
            angle_cands = []
            for a in (solar_angle, (solar_angle + 90.0) % 360.0, (solar_angle + 270.0) % 360.0, (solar_angle + 180.0) % 360.0):
                a_norm = round(a % 360.0, 2)
                if a_norm not in angle_cands:
                    angle_cands.append(a_norm)

            alt_corner = (style == "L_ACCENT" and sub_idx % 2 == 1)
            prefer_l_first = (
                (style == "TOWER_FRONT" and (sub_idx % 2 == 0 and len(sub_blocks) > 1))
                or (style == "L_ACCENT" and (sub_idx % 2 == 1 or len(sub_blocks) == 1))
            )
            allow_up = True
            shape_order = ("L", "U") if prefer_l_first else ("U", "L")
            active_l_shapes = l_shapes

            placed_in_cell = False
            placed_building: Building | None = None

            for shape_kind in shape_order:
                if placed_in_cell:
                    break
                if shape_kind == "U":
                    for nb, nwl, nwr in u_shapes:
                        if placed_in_cell:
                            break
                        for ang in angle_cands:
                            if placed_in_cell:
                                break
                            for cx, cy in centers:
                                cand = create_u_building(
                                    engine=engine,
                                    cx=cx,
                                    cy=cy,
                                    angle=ang,
                                    middle=base_mid_sec,
                                    corner=base_cor_sec,
                                    end=base_end_sec,
                                    floors=base_mid,
                                    num_back=nb,
                                    num_wing_left=nwl,
                                    num_wing_right=nwr,
                                    cascade_floors=False,
                                    min_wing_floors=base_low,
                                )
                                if cand is None or len(cand.sections) < 2:
                                    continue
                                cand = _apply_stepped_courtyard_heights(
                                    cand, sub_poly, engine, placement_config,
                                    alt_corner=alt_corner, allow_dominant_upgrade=allow_up,
                                )
                                if _accept_candidate(engine, cand, buildings, prior_buildings, placement_config):
                                    buildings.append(cand)
                                    placed_building = cand
                                    placed_in_cell = True
                                    break
                else:
                    for nmx, nmy in active_l_shapes:
                        if placed_in_cell:
                            break
                        for ang in angle_cands:
                            if placed_in_cell:
                                break
                            for cx, cy in centers:
                                cand = create_l_building(
                                    engine=engine,
                                    cx=cx,
                                    cy=cy,
                                    angle=ang,
                                    middle=base_mid_sec,
                                    corner=base_cor_sec,
                                    end=base_end_sec,
                                    floors=base_mid,
                                    num_mid_x=nmx,
                                    num_mid_y=nmy,
                                    cascade_floors=False,
                                    min_wing_floors=base_low,
                                )
                                if cand is None or len(cand.sections) < 2:
                                    continue
                                cand = _apply_stepped_courtyard_heights(
                                    cand, sub_poly, engine, placement_config,
                                    alt_corner=alt_corner, allow_dominant_upgrade=allow_up,
                                )
                                if _accept_candidate(engine, cand, buildings, prior_buildings, placement_config):
                                    buildings.append(cand)
                                    placed_building = cand
                                    placed_in_cell = True
                                    break

            # Досадка 2-го корпуса в крупный субблок, если после 1-го дома осталась свободная зона >= 2200 м² (с учётом 18 м разрыва)
            if placed_building is not None and not engine._is_limit_reached(buildings, placement_config):
                gap_infill = max(18.0, float(getattr(placement_config, "fire_gap_parallel", 18.0) or 18.0))
                occ_polys = [b.footprint.buffer(gap_infill) for b in buildings if b.footprint.intersects(sub_poly)]
                if occ_polys:
                    free_geom = sub_poly.difference(unary_union(occ_polys))
                    free_parts = [
                        g for g in (getattr(free_geom, "geoms", [free_geom]))
                        if isinstance(g, Polygon) and not g.is_empty and g.area >= 2200.0
                    ]
                    if free_parts:
                        free_part = max(free_parts, key=lambda g: g.area)
                        _, _, fp_ang = get_obb_dimensions(free_part)
                        fp_rep = free_part.representative_point()
                        fp_cent = free_part.centroid
                        fp_centers = [(fp_cent.x, fp_cent.y)]
                        if math.hypot(fp_rep.x - fp_cent.x, fp_rep.y - fp_cent.y) > 2.5:
                            fp_centers.append((fp_rep.x, fp_rep.y))
                        infill_done = False
                        for nmx, nmy in [(2, 2), (2, 1), (1, 2), (1, 1)]:
                            if infill_done:
                                break
                            for ang in angle_cands:
                                if infill_done:
                                    break
                                for cx, cy in fp_centers:
                                    cand2 = create_l_building(
                                        engine=engine, cx=cx, cy=cy, angle=ang,
                                        middle=base_mid_sec, corner=base_cor_sec, end=base_end_sec,
                                        floors=base_mid, num_mid_x=nmx, num_mid_y=nmy,
                                        cascade_floors=False, min_wing_floors=base_low,
                                    )
                                    if cand2 is None or len(cand2.sections) < 2:
                                        continue
                                    cand2 = _apply_stepped_courtyard_heights(
                                        cand2, free_part, engine, placement_config,
                                        alt_corner=(not alt_corner), allow_dominant_upgrade=False,
                                    )
                                    if _accept_candidate(engine, cand2, buildings, prior_buildings, placement_config):
                                        buildings.append(cand2)
                                        infill_done = True
                                        break
                        if not infill_done:
                            half_d2 = max(base_mid_sec.depth, base_end_sec.depth) / 2.0 + 1.0
                            inner_fp = free_part.buffer(-half_d2)
                            if not inner_fp.is_empty:
                                for fb_ang in (fp_ang, (fp_ang + 90.0) % 360.0):
                                    if infill_done:
                                        break
                                    if angle_to_horizontal(fb_ang) >= MIN_MERIDIAN_INSOLATION_ANGLE_DEG and not getattr(base_mid_sec, "is_meridian", False):
                                        continue
                                    rad2 = math.radians(fb_ang)
                                    minx2, miny2, maxx2, maxy2 = free_part.bounds
                                    span2 = math.hypot(maxx2 - minx2, maxy2 - miny2)
                                    line2 = LineString([
                                        (fp_rep.x - math.cos(rad2) * span2, fp_rep.y - math.sin(rad2) * span2),
                                        (fp_rep.x + math.cos(rad2) * span2, fp_rep.y + math.sin(rad2) * span2),
                                    ])
                                    for seg2 in _extract_linestrings(line2.intersection(inner_fp)):
                                        if seg2.length < base_end_sec.width * 2.0:
                                            continue
                                        for c2 in create_linears_on_line(
                                            engine=engine, center_line=seg2, middle=base_mid_sec, end=base_end_sec,
                                            floors=base_mid, angle=fb_ang, placement_config=placement_config, line_index=0,
                                        ):
                                            if len(c2.sections) < 2:
                                                continue
                                            c2 = _apply_stepped_courtyard_heights(
                                                c2, free_part, engine, placement_config,
                                                alt_corner=(not alt_corner), allow_dominant_upgrade=False,
                                            )
                                            if _accept_candidate(engine, c2, buildings, prior_buildings, placement_config):
                                                buildings.append(c2)
                                                infill_done = True
                                                break
                                        if infill_done:
                                            break

            # 3. Резервная посадка для мелких/треугольных ячеек — только многосекционный линейный корпус (без мелких кубиков)
            if not placed_in_cell and sub_poly.area >= 500.0:
                half_d = max(base_mid_sec.depth, base_end_sec.depth) / 2.0 + 1.0
                inner_fb = sub_poly.buffer(-half_d)
                if not inner_fb.is_empty:
                    fb_angles = [obb_angle, (obb_angle + 90.0) % 360.0]
                    c_pt = sub_poly.representative_point()
                    for fb_ang in fb_angles:
                        if placed_in_cell:
                            break
                        if angle_to_horizontal(fb_ang) >= MIN_MERIDIAN_INSOLATION_ANGLE_DEG and not getattr(base_mid_sec, "is_meridian", False):
                            continue
                        rad_fb = math.radians(fb_ang)
                        minx, miny, maxx, maxy = sub_poly.bounds
                        span = math.hypot(maxx - minx, maxy - miny)
                        axis_line = LineString([
                            (c_pt.x - math.cos(rad_fb) * span, c_pt.y - math.sin(rad_fb) * span),
                            (c_pt.x + math.cos(rad_fb) * span, c_pt.y + math.sin(rad_fb) * span),
                        ])
                        for seg in _extract_linestrings(axis_line.intersection(inner_fb)):
                            if seg.length < base_end_sec.width * 2.0:
                                continue
                            cands = create_linears_on_line(
                                engine=engine,
                                center_line=seg,
                                middle=base_mid_sec,
                                end=base_end_sec,
                                floors=base_mid,
                                angle=fb_ang,
                                placement_config=placement_config,
                                line_index=0,
                            )
                            for fb_b in cands:
                                if len(fb_b.sections) < 3:
                                    continue
                                fb_b = _apply_stepped_courtyard_heights(fb_b, sub_poly, engine, placement_config)
                                if _accept_candidate(engine, fb_b, buildings, prior_buildings, placement_config):
                                    buildings.append(fb_b)
                                    placed_in_cell = True
                                    break
                            if placed_in_cell:
                                break

        # Точечное ограничение затенения: при необходимости снижаем только затеняющую доминанту/секцию, не роняя весь корпус в 5 этажей
        for b_idx, b in enumerate(buildings):
            others_all = prior_buildings + buildings[:b_idx] + buildings[b_idx + 1:]
            if not others_all:
                continue
            for sec in b.sections:
                if sec.floors <= base_mid:
                    continue
                sec_fp = sec.footprint
                sec_c = sec_fp.centroid
                for ob in others_all:
                    ob_fp = ob.footprint
                    ob_c = ob_fp.centroid
                    if ob_c.y > sec_c.y + 4.0 and abs(ob_c.x - sec_c.x) < 45.0:
                        dist_y = max(10.0, ob_fp.distance(sec_fp))
                        max_safe_fl = max(base_mid, int((dist_y * 0.72) / 3.0))
                        if sec.floors > max_safe_fl:
                            sec.floors = engine._clamp_floors(sec.section_type, max_safe_fl)
    finally:
        engine._active_block_poly = old_block_poly

    return buildings
