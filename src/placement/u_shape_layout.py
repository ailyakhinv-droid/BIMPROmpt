"""Модуль генерации П-образных и Г-образных корпусов со дворами (U-Shape & L-Shape layout)."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import Polygon

from src.core.buildable_area import get_obb_dimensions
from src.models.building import Building, PlacedSection
from src.models.section import SectionType
from src.placement.config import PlacementConfig
from src.placement.geometry import MIN_MERIDIAN_INSOLATION_ANGLE_DEG, angle_to_horizontal


def transform_sections(
    local_sections: list[PlacedSection],
    pos_x: float,
    pos_y: float,
    angle_deg: float,
    current_floor_height: float = 3.0,
    current_ground_floor_height: float | None = None,
) -> list[PlacedSection]:
    """Преобразовать локальные секции в глобальные координаты участка."""
    transformed: list[PlacedSection] = []
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    for s in local_sections:
        gx = pos_x + s.x * cos_a - s.y * sin_a
        gy = pos_y + s.x * sin_a + s.y * cos_a
        g_angle = (angle_deg + s.angle) % 360.0
        transformed.append(
            PlacedSection(
                section_type=s.section_type,
                x=round(gx, 4),
                y=round(gy, 4),
                angle=round(g_angle, 2),
                floors=s.floors,
                is_flipped=s.is_flipped,
                floor_height=s.floor_height or getattr(s.section_type, "floor_height", current_floor_height),
                ground_floor_height=s.ground_floor_height or getattr(s.section_type, "ground_floor_height", current_ground_floor_height),
            )
        )

    return transformed


def get_solar_courtyard_angle(
    placement_config: PlacementConfig,
    primary_angle: float,
) -> float:
    """Определить угол ориентации дворов по сторонам света с привязкой к сетке участка и улицам."""
    orientation = (placement_config.courtyard_orientation or "STREET").upper()

    if orientation in ("STREET", "AUTO", "ROADS", "STREET_ALIGNED", "SYMBIOZ"):
        c_a = primary_angle % 360
        c_b = (primary_angle + 180.0) % 360

        open_a = (c_a - 90.0) % 360
        open_b = (c_b - 90.0) % 360

        def solar_penalty(open_dir: float) -> float:
            dist_north = min(abs(open_dir - 180.0) % 360, 360 - (abs(open_dir - 180.0) % 360))
            dist_south = min(abs(open_dir - 0.0) % 360, 360 - (abs(open_dir - 0.0) % 360))
            return dist_south - dist_north * 0.5

        return c_a if solar_penalty(open_a) <= solar_penalty(open_b) else c_b

    target_angles = {
        "SOUTH": 0.0,
        "EAST": 90.0,
        "NORTH": 180.0,
        "WEST": 270.0,
    }
    target = target_angles.get(orientation, 0.0)

    candidates = [
        primary_angle % 360,
        (primary_angle + 90.0) % 360,
        (primary_angle + 180.0) % 360,
        (primary_angle + 270.0) % 360,
    ]

    def ang_diff(a1: float, a2: float) -> float:
        d = abs(a1 - a2) % 360
        return min(d, 360 - d)

    return min(candidates, key=lambda c: ang_diff(c, target))


def build_u_shape_local(
    engine: Any,
    middle: SectionType,
    corner: SectionType,
    end: SectionType,
    floors: int,
    num_back: int,
    num_wing_left: int,
    num_wing_right: int,
    cascade_floors: bool = True,
    min_wing_floors: int = 8,
    building_angle: float = 0.0,
) -> list[PlacedSection]:
    """П-образный корпус со двором, центрированный в (0, 0), без наложений секций."""
    sections: list[PlacedSection] = []
    end_candidates = getattr(engine, "_end_pool", None) if getattr(engine, "_has_preferred_sections", False) else engine.library.get_end_sections()
    mid_candidates = getattr(engine, "_middle_pool", None) if getattr(engine, "_has_preferred_sections", False) else engine.library.get_middle_sections()

    # Угловые секции
    sec_cor_l = corner
    sec_cor_r = corner
    fl_cor_l = engine._clamp_floors(sec_cor_l, floors)
    fl_cor_r = engine._clamp_floors(sec_cor_r, floors)
    wc_l, dc_l = sec_cor_l.width, sec_cor_l.depth
    wc_r, dc_r = sec_cor_r.width, sec_cor_r.depth

    back_is_near_horizontal = angle_to_horizontal(building_angle) <= MIN_MERIDIAN_INSOLATION_ANGLE_DEG
    if back_is_near_horizontal:
        latitudinal_mid = [s for s in (mid_candidates + end_candidates) if not getattr(s, "is_meridian", False)]
        if not latitudinal_mid:
            latitudinal_mid = [
                s for s in engine.library.get_all()
                if (getattr(s, "is_latitudinal", False) or getattr(s, "is_universal", False) or not getattr(s, "is_meridian", False))
                and s.can_act_as("MIDDLE")
            ]
        candidates_back = latitudinal_mid if latitudinal_mid else end_candidates
    else:
        candidates_back = mid_candidates

    effective_num_back = num_back
    if effective_num_back == 1 and candidates_back and all(s.width <= 26.0 for s in candidates_back):
        p_cfg = getattr(engine, "placement_config", None)
        max_sec = getattr(p_cfg, "max_sections_per_building", 8) or 8
        total_sec_if_2 = 2 + 2 + num_wing_left + 1 + num_wing_right + 1
        if total_sec_if_2 <= max_sec:
            effective_num_back = 2

    back_secs = []
    for i in range(effective_num_back):
        sec_i = engine._find_best_section(candidates_back, floors, role="MIDDLE", facade_angle=building_angle) or (candidates_back[0] if candidates_back else middle)
        fl_i = engine._clamp_floors(sec_i, floors)
        back_secs.append((sec_i, fl_i))

    xc1 = wc_l / 2.0
    yc1 = -dc_l / 2.0
    sections.append(PlacedSection(sec_cor_l, xc1, yc1, 0.0, fl_cor_l, is_flipped=False))

    x_curr = wc_l
    for sec_b, fl_b in back_secs:
        xm = x_curr + sec_b.width / 2.0
        ym = -sec_b.depth / 2.0
        sections.append(PlacedSection(sec_b, xm, ym, 0.0, fl_b))
        x_curr += sec_b.width

    x_back_end = x_curr

    xc2 = x_back_end + wc_r / 2.0
    yc2 = -dc_r / 2.0
    sections.append(PlacedSection(sec_cor_r, xc2, yc2, 0.0, fl_cor_r, is_flipped=True))

    x_right_outer = x_back_end + wc_r

    # Левое крыло
    y_curr_l = -dc_l
    wing_start_l = floors
    drop_l = max(0, wing_start_l - min_wing_floors) if wing_start_l > min_wing_floors else 0
    for j in range(num_wing_left):
        if cascade_floors:
            step_ratio = j / max(1, num_wing_left) if num_wing_left > 1 else 0.0
            fl_j = round(wing_start_l - step_ratio * (drop_l * 0.5))
            fl_j = max(min_wing_floors, min(wing_start_l, fl_j))
            sec_j = engine._find_best_section(mid_candidates, fl_j, role="MIDDLE", facade_angle=building_angle + 90.0) or middle
        else:
            sec_j = engine._find_best_section(mid_candidates, floors, role="MIDDLE", facade_angle=building_angle + 90.0) or middle
            fl_j = floors
        fl_j = engine._clamp_floors(sec_j, fl_j)

        xj = sec_j.depth / 2.0
        yj = y_curr_l - sec_j.width / 2.0
        sections.append(PlacedSection(sec_j, xj, yj, 90.0, fl_j))
        y_curr_l -= sec_j.width

    # Торец левого крыла
    if cascade_floors:
        fl_end_l = max(1, wing_start_l - drop_l)
        sec_end_l = engine._find_best_section(end_candidates, fl_end_l, role="END", facade_angle=building_angle + 90.0) or end
    else:
        sec_end_l = end
        fl_end_l = floors
    fl_end_l = engine._clamp_floors(sec_end_l, fl_end_l)
    xe_l = sec_end_l.depth / 2.0
    ye_l = y_curr_l - sec_end_l.width / 2.0
    sections.append(PlacedSection(sec_end_l, xe_l, ye_l, 90.0, fl_end_l))

    # Правое крыло
    y_curr_r = -dc_r
    wing_start_r = floors
    drop_r = max(0, wing_start_r - min_wing_floors) if wing_start_r > min_wing_floors else 0
    for k in range(num_wing_right):
        if cascade_floors:
            step_ratio = k / max(1, num_wing_right) if num_wing_right > 1 else 0.0
            fl_k = round(wing_start_r - step_ratio * (drop_r * 0.5))
            fl_k = max(min_wing_floors, min(wing_start_r, fl_k))
            sec_k = engine._find_best_section(mid_candidates, fl_k, role="MIDDLE", facade_angle=building_angle + 90.0) or middle
        else:
            sec_k = engine._find_best_section(mid_candidates, floors, role="MIDDLE", facade_angle=building_angle + 90.0) or middle
            fl_k = floors
        fl_k = engine._clamp_floors(sec_k, fl_k)

        xk = x_right_outer - sec_k.depth / 2.0
        yk = y_curr_r - sec_k.width / 2.0
        sections.append(PlacedSection(sec_k, xk, yk, 90.0, fl_k))
        y_curr_r -= sec_k.width

    # Торец правого крыла
    if cascade_floors:
        fl_end_r = max(1, wing_start_r - drop_r)
        sec_end_r = engine._find_best_section(end_candidates, fl_end_r, role="END", facade_angle=building_angle + 90.0) or end
    else:
        sec_end_r = end
        fl_end_r = floors
    fl_end_r = engine._clamp_floors(sec_end_r, fl_end_r)
    xe_r = x_right_outer - sec_end_r.depth / 2.0
    ye_r = y_curr_r - sec_end_r.width / 2.0
    sections.append(PlacedSection(sec_end_r, xe_r, ye_r, 90.0, fl_end_r))

    # Центрирование в (0, 0)
    fps = [s.footprint for s in sections]
    cx = (min(f.bounds[0] for f in fps) + max(f.bounds[2] for f in fps)) / 2.0
    cy = (min(f.bounds[1] for f in fps) + max(f.bounds[3] for f in fps)) / 2.0

    return [
        PlacedSection(s.section_type, round(s.x - cx, 4), round(s.y - cy, 4), s.angle, s.floors, is_flipped=s.is_flipped)
        for s in sections
    ]


def build_l_shape_local(
    engine: Any,
    middle: SectionType,
    corner: SectionType,
    end: SectionType,
    floors: int,
    num_mid_x: int,
    num_mid_y: int,
    cascade_floors: bool = True,
    min_wing_floors: int = 8,
    building_angle: float = 0.0,
) -> list[PlacedSection]:
    """Г-образный корпус, центрированный в (0, 0), без наложений секций."""
    sections: list[PlacedSection] = []
    end_candidates = getattr(engine, "_end_pool", None) if getattr(engine, "_has_preferred_sections", False) else engine.library.get_end_sections()
    mid_candidates = getattr(engine, "_middle_pool", None) if getattr(engine, "_has_preferred_sections", False) else engine.library.get_middle_sections()

    fl_cor = engine._clamp_floors(corner, floors)
    wc, dc = corner.width, corner.depth

    xc = -wc / 2.0
    yc = -dc / 2.0
    sections.append(PlacedSection(corner, xc, yc, 0.0, fl_cor, is_flipped=True))

    wing_x_near_horizontal = angle_to_horizontal(building_angle) <= MIN_MERIDIAN_INSOLATION_ANGLE_DEG
    if wing_x_near_horizontal:
        latitudinal_mid = [s for s in (mid_candidates + end_candidates) if not getattr(s, "is_meridian", False)]
        if not latitudinal_mid:
            latitudinal_mid = [
                s for s in engine.library.get_all()
                if (getattr(s, "is_latitudinal", False) or getattr(s, "is_universal", False) or not getattr(s, "is_meridian", False))
                and s.can_act_as("MIDDLE")
            ]
        candidates_x = latitudinal_mid if latitudinal_mid else end_candidates
    else:
        candidates_x = mid_candidates

    x_curr = -wc
    for i in range(num_mid_x):
        sec_x = engine._find_best_section(candidates_x, floors, role="MIDDLE", facade_angle=building_angle) or (candidates_x[0] if candidates_x else middle)
        fl_xi = engine._clamp_floors(sec_x, floors)
        wm_x, dm_x = sec_x.width, sec_x.depth
        xm = x_curr - wm_x / 2.0
        ym = -dm_x / 2.0
        sections.append(PlacedSection(sec_x, xm, ym, 0.0, fl_xi))
        x_curr -= wm_x

    fl_end_x = floors
    sec_end_x = (engine._find_best_section(end_candidates, fl_end_x, role="END", facade_angle=building_angle) if cascade_floors else end) or end
    if wing_x_near_horizontal and getattr(sec_end_x, "is_meridian", False):
        lat_ends = [s for s in engine.library.get_end_sections() if not getattr(s, "is_meridian", False)]
        if lat_ends:
            sec_end_x = lat_ends[0]
    fl_end_x = engine._clamp_floors(sec_end_x, fl_end_x)
    xe = x_curr - sec_end_x.width / 2.0
    ye = -sec_end_x.depth / 2.0
    sections.append(PlacedSection(sec_end_x, xe, ye, 0.0, fl_end_x))

    # Вертикальное крыло
    K_y = num_mid_y + 1
    y_curr = -dc
    wing_start_y = floors
    drop_ly = max(0, wing_start_y - min_wing_floors) if wing_start_y > min_wing_floors else 0
    for j in range(num_mid_y):
        if cascade_floors:
            step_ratio = (j + 1) / K_y
            fl_j = round(wing_start_y - step_ratio * drop_ly)
            fl_j = max(1, min(wing_start_y, fl_j))
            sec_j = engine._find_best_section(mid_candidates, fl_j, role="MIDDLE", facade_angle=building_angle + 90.0) or middle
        else:
            sec_j = engine._find_best_section(mid_candidates, floors, role="MIDDLE", facade_angle=building_angle + 90.0) or middle
            fl_j = floors
        fl_j = engine._clamp_floors(sec_j, fl_j)

        xv = -sec_j.depth / 2.0
        yv = y_curr - sec_j.width / 2.0
        sections.append(PlacedSection(sec_j, xv, yv, 90.0, fl_j))
        y_curr -= sec_j.width

    if cascade_floors:
        fl_end_y = max(1, wing_start_y - drop_ly)
        sec_end_y = engine._find_best_section(end_candidates, fl_end_y, role="END", facade_angle=building_angle + 90.0) or end
    else:
        sec_end_y = end
        fl_end_y = floors
    fl_end_y = engine._clamp_floors(sec_end_y, fl_end_y)
    xev = -sec_end_y.depth / 2.0
    yev = y_curr - sec_end_y.width / 2.0
    sections.append(PlacedSection(sec_end_y, xev, yev, 90.0, fl_end_y))

    # Центрирование
    fps = [s.footprint for s in sections]
    cx = (min(f.bounds[0] for f in fps) + max(f.bounds[2] for f in fps)) / 2.0
    cy = (min(f.bounds[1] for f in fps) + max(f.bounds[3] for f in fps)) / 2.0

    return [
        PlacedSection(s.section_type, round(s.x - cx, 4), round(s.y - cy, 4), s.angle, s.floors, is_flipped=s.is_flipped)
        for s in sections
    ]


def create_u_building(
    engine: Any,
    cx: float,
    cy: float,
    angle: float,
    middle: SectionType,
    corner: SectionType,
    end: SectionType,
    floors: int,
    num_back: int,
    num_wing_left: int = 2,
    num_wing_right: int = 2,
    cascade_floors: bool = True,
    min_wing_floors: int = 8,
) -> Building | None:
    """Создать П-образное здание в точке (cx, cy)."""
    try:
        local_secs = build_u_shape_local(
            engine,
            middle, corner, end, floors, num_back,
            num_wing_left, num_wing_right,
            cascade_floors=cascade_floors,
            min_wing_floors=min_wing_floors,
            building_angle=angle,
        )
        cur_fh = getattr(engine, "_current_floor_height", 3.0)
        cur_gfh = getattr(engine, "_current_ground_floor_height", None)
        placed_secs = transform_sections(local_secs, cx, cy, angle, cur_fh, cur_gfh)
        return Building(sections=placed_secs, typology="U_SHAPE")
    except Exception:
        return None


def create_l_building(
    engine: Any,
    cx: float,
    cy: float,
    angle: float,
    middle: SectionType,
    corner: SectionType,
    end: SectionType,
    floors: int,
    num_mid_x: int,
    num_mid_y: int,
    cascade_floors: bool = True,
    min_wing_floors: int = 8,
) -> Building | None:
    """Создать Г-образное здание в точке (cx, cy)."""
    try:
        local_secs = build_l_shape_local(
            engine,
            middle, corner, end, floors, num_mid_x, num_mid_y,
            cascade_floors=cascade_floors,
            min_wing_floors=min_wing_floors,
            building_angle=angle,
        )
        cur_fh = getattr(engine, "_current_floor_height", 3.0)
        cur_gfh = getattr(engine, "_current_ground_floor_height", None)
        placed_secs = transform_sections(local_secs, cx, cy, angle, cur_fh, cur_gfh)
        return Building(sections=placed_secs, typology="L_SHAPE")
    except Exception:
        return None


def generate_u_shape_layout(
    engine: Any,
    buildable: Polygon,
    angle: float,
    middle: SectionType,
    corner: SectionType,
    end: SectionType,
    floors: int,
    placement_config: PlacementConfig,
) -> list[Building]:
    """Генерация с приоритетом П-образных скоб."""
    if placement_config.max_sections_per_building < 5:
        return generate_l_shape_layout(
            engine, buildable, angle, middle, corner, end, floors, placement_config
        )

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

    u_w = corner.width * 2 + num_back * middle.width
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

    u_h = middle.depth + num_wing * middle.width + end.width
    u_step_y = u_h + fire_gap
    rows = max(1, int((width + fire_gap) / u_step_y))
    if rows > 1 and (rows * u_h + (rows - 1) * fire_gap) > (width - 10.0):
        rows = max(1, rows - 1)

    span_y = (rows - 1) * u_step_y
    start_oy = -span_y / 2.0

    for row in range(rows):
        if engine._is_limit_reached(buildings, placement_config):
            break
        oy = start_oy + row * u_step_y
        for col in range(cols):
            if engine._is_limit_reached(buildings, placement_config):
                break
            ox = start_ox + col * u_step_x
            px = centroid.x + ox * ux[0] + oy * uy[0]
            py = centroid.y + ox * ux[1] + oy * uy[1]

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

            for n_wl, n_wr in cand_wings:
                cand = engine._try_place_with_nudge(
                    lambda tx, ty, wl=n_wl, wr=n_wr: create_u_building(
                        engine,
                        tx, ty, court_angle, middle, corner, end, floors,
                        num_back, wl, wr,
                        cascade_floors=placement_config.cascade_floors,
                        min_wing_floors=placement_config.min_wing_floors,
                    ),
                    px, py, ux, uy, buildings, placement_config
                )
                if cand:
                    buildings.append(cand)
                    break

    if not buildings:
        cand = engine._try_place_with_nudge(
            lambda tx, ty: create_u_building(
                engine,
                tx, ty, court_angle, middle, corner, end, floors,
                num_back=1, num_wing_left=1, num_wing_right=1,
                cascade_floors=placement_config.cascade_floors,
                min_wing_floors=placement_config.min_wing_floors,
            ),
            centroid.x, centroid.y, ux, uy, buildings, placement_config
        )
        if cand:
            buildings.append(cand)

    if not engine._is_limit_reached(buildings, placement_config):
        from src.placement.mixed_layout import fill_remaining_space
        fill_remaining_space(
            engine, buildable, buildings, angle, middle, end, floors, placement_config, corner=corner
        )

    return engine._enforce_normative_limits(buildings, placement_config)


def generate_l_shape_layout(
    engine: Any,
    buildable: Polygon,
    angle: float,
    middle: SectionType,
    corner: SectionType,
    end: SectionType,
    floors: int,
    placement_config: PlacementConfig,
) -> list[Building]:
    """Генерация с приоритетом Г-образных корпусов."""
    if placement_config.max_sections_per_building < 3:
        from src.placement.linear_layout import generate_linear
        return generate_linear(
            engine, buildable, angle, middle, end, floors, placement_config
        )

    length, width, _ = get_obb_dimensions(buildable)
    centroid = buildable.centroid
    buildings: list[Building] = []

    court_angle = get_solar_courtyard_angle(placement_config, angle)
    fire_gap = engine._get_fire_gap(floors, is_parallel=True)

    max_sec = placement_config.max_sections_per_building
    min_sec = placement_config.min_sections_per_building

    num_x = 1 if middle.width > 35.0 else 2
    num_y = 1 if width < 120.0 else 2

    l_w = corner.width + num_x * middle.width + end.width
    cfg_dict = getattr(engine, "config", {})
    passage_gap = float(cfg_dict.get("passage_gap_min", 18.0))
    l_step_x = l_w + max(fire_gap, passage_gap)
    cols = max(1, int(length / l_step_x))

    span_x = (cols - 1) * l_step_x
    start_ox = -span_x / 2.0

    rad_p = math.radians(angle)
    ux = (math.cos(rad_p), math.sin(rad_p))

    for col in range(cols):
        if engine._is_limit_reached(buildings, placement_config):
            break
        ox = start_ox + col * l_step_x
        px = centroid.x + ox * ux[0]
        py = centroid.y + ox * ux[1]

        if placement_config.asymmetric_wings:
            cand_l = [(num_x, 2), (num_x, 1), (num_x, 0), (1, 1), (1, 0), (0, 0)]
        else:
            cand_l = [(num_x, num_y), (num_x, 0), (1, 1), (1, 0), (0, 0)]

        cand_l = [
            (nx, ny) for nx, ny in cand_l
            if min_sec <= (3 + nx + ny) <= max_sec
        ]

        for nx, ny in cand_l:
            cand = create_l_building(
                engine,
                px, py, court_angle, middle, corner, end, floors,
                num_mid_x=nx, num_mid_y=ny,
                cascade_floors=placement_config.cascade_floors,
                min_wing_floors=placement_config.min_wing_floors,
            )
            if cand and engine._fits_in_buildable(cand) and engine._check_constraints(cand, buildings, placement_config):
                buildings.append(cand)
                break

    if not engine._is_limit_reached(buildings, placement_config):
        from src.placement.mixed_layout import fill_remaining_space
        fill_remaining_space(
            engine, buildable, buildings, angle, middle, end, floors, placement_config, corner=corner
        )
    return engine._enforce_normative_limits(buildings, placement_config)
