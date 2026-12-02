"""Модуль генерации параллельной рядовой (линейной) застройки."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import LineString, Polygon

from src.models.building import Building, PlacedSection
from src.models.section import SectionType
from src.placement.config import PlacementConfig
from src.placement.geometry import MIN_MERIDIAN_INSOLATION_ANGLE_DEG, angle_to_horizontal
from src.placement.normative_limits import is_section_compatible_with_height


def build_linear_local(
    engine: Any,
    middle: SectionType,
    end: SectionType,
    floors: int,
    num_middle: int | list[SectionType],
    cascade_floors: bool = False,
    min_wing_floors: int = 8,
    facade_angle: float | None = None,
) -> list[PlacedSection]:
    """Линейный корпус, центрированный в (0, 0) по оси X, без наложений."""
    sections: list[PlacedSection] = []

    if isinstance(num_middle, list):
        target_mid_sections = list(num_middle)
        num_mid = len(target_mid_sections)
    else:
        num_mid = max(0, int(num_middle))
        target_mid_sections = [middle] * num_mid

    num_total = num_mid + 2

    # Расчет этажности по позициям
    floor_list = []
    for idx in range(num_total):
        if cascade_floors:
            # Силуэт: центр на целевой высоте, концы каскадно понижаются до min_wing_floors (8 эт.)
            drop = max(0, floors - min_wing_floors) if (floors - min_wing_floors) >= 2 else min(2, max(0, floors - 1))
            dist = abs(idx - (num_total - 1) / 2.0) / max(1.0, (num_total - 1) / 2.0)
            fl = round(floors - dist * drop)
            floor_list.append(max(1, min(floors, fl)))
        else:
            floor_list.append(floors)

    max_h_m = getattr(engine, "_max_building_height_m", None)
    end_candidates = (
        getattr(engine, "_end_pool", None)
        if getattr(engine, "_has_preferred_sections", False)
        else [s for s in engine.library.get_end_sections() if is_section_compatible_with_height(s, max_h_m)]
    )
    mid_candidates = (
        getattr(engine, "_middle_pool", None)
        if getattr(engine, "_has_preferred_sections", False)
        else [s for s in engine.library.get_middle_sections() if is_section_compatible_with_height(s, max_h_m)]
    )

    # Строгий запрет меридиональных секций на широтных (горизонтальных) фасадах (СанПиН 1.2.3685-21)
    if facade_angle is not None and angle_to_horizontal(facade_angle) < MIN_MERIDIAN_INSOLATION_ANGLE_DEG:
        lat_mids = [s for s in mid_candidates if not getattr(s, "is_meridian", False)]
        if not lat_mids:
            lat_mids = [
                s for s in engine.library.get_all()
                if (getattr(s, "is_latitudinal", False) or getattr(s, "is_universal", False))
                and s.can_act_as("MIDDLE")
                and is_section_compatible_with_height(s, max_h_m)
            ]
        if lat_mids:
            mid_candidates = lat_mids
        lat_ends = [s for s in end_candidates if not getattr(s, "is_meridian", False)]
        if not lat_ends:
            lat_ends = [
                s for s in engine.library.get_end_sections()
                if not getattr(s, "is_meridian", False) and is_section_compatible_with_height(s, max_h_m)
            ]
        if lat_ends:
            end_candidates = lat_ends
        if getattr(end, "is_meridian", False) and end_candidates:
            end = end_candidates[0]

    # 1. Первая торцевая секция
    fl_end1 = floor_list[0]
    sec_end1 = (
        engine._find_best_section(end_candidates, fl_end1, role="END", facade_angle=facade_angle)
        if cascade_floors else end
    ) or end
    fl_end1 = engine._clamp_floors(sec_end1, fl_end1)

    # 2. Рядовые секции
    mid_secs = []
    for i in range(num_mid):
        fl_m = floor_list[i + 1]
        base_m = target_mid_sections[i]
        if facade_angle is not None and angle_to_horizontal(facade_angle) < MIN_MERIDIAN_INSOLATION_ANGLE_DEG and getattr(base_m, "is_meridian", False):
            base_m = mid_candidates[0] if mid_candidates else base_m
        sec_m = (
            engine._find_best_section(mid_candidates, fl_m, role="MIDDLE", facade_angle=facade_angle)
            if cascade_floors else base_m
        ) or base_m
        fl_m = engine._clamp_floors(sec_m, fl_m)
        mid_secs.append((sec_m, fl_m))

    # 3. Вторая торцевая секция
    fl_end2 = floor_list[-1]
    sec_end2 = (
        engine._find_best_section(end_candidates, fl_end2, role="END", facade_angle=facade_angle)
        if cascade_floors else end
    ) or end
    fl_end2 = engine._clamp_floors(sec_end2, fl_end2)

    # Выстраиваем цепочку вдоль оси X
    x_curr = 0.0
    sections.append(PlacedSection(sec_end1, x_curr + sec_end1.width / 2.0, 0.0, 0.0, fl_end1))
    x_curr += sec_end1.width

    for sec_m, fl_m in mid_secs:
        sections.append(PlacedSection(sec_m, x_curr + sec_m.width / 2.0, 0.0, 0.0, fl_m))
        x_curr += sec_m.width

    sections.append(PlacedSection(sec_end2, x_curr + sec_end2.width / 2.0, 0.0, 0.0, fl_end2))
    x_curr += sec_end2.width

    # Центрирование
    shift_x = x_curr / 2.0
    return [
        PlacedSection(s.section_type, s.x - shift_x, s.y, s.angle, s.floors, is_flipped=s.is_flipped)
        for s in sections
    ]


def find_middle_packing(
    engine: Any,
    avail_width: float,
    candidate_sections: list[SectionType],
    max_middle_secs: int,
    target_floors: int | None = None,
    preferred_lead: SectionType | None = None,
    facade_angle: float | None = None,
) -> list[SectionType]:
    """Подобрать оптимальный набор рядовых секций по 3D GFA и ориентации фасада."""
    if avail_width <= 0 or max_middle_secs <= 0 or not candidate_sections:
        return []

    # Потолок этажности
    ceiling_f = getattr(engine, "_max_floors_from_h", None)
    if target_floors is not None:
        ceiling_f = min(ceiling_f, target_floors) if ceiling_f is not None else target_floors

    # Фильтруем секции, подходящие по ширине, роли и минимальной этажности
    valid = [s for s in candidate_sections if s.width <= avail_width and s.can_act_as("MIDDLE")]
    if ceiling_f is not None:
        viable = [s for s in valid if s.min_floors <= ceiling_f]
        if viable:
            valid = viable
    if not valid:
        return []

    is_near_horizontal = False
    if facade_angle is not None:
        is_near_horizontal = angle_to_horizontal(facade_angle) < MIN_MERIDIAN_INSOLATION_ANGLE_DEG

    # На горизонтальных (широтных) линиях меридиональные секции запрещены по СанПиН
    if is_near_horizontal:
        lat_valid = [s for s in valid if (getattr(s, "is_latitudinal", False) or getattr(s, "is_universal", False))]
        if lat_valid:
            valid = lat_valid

    def candidate_lead_score(s: SectionType) -> tuple:
        if is_near_horizontal:
            orient_p = 0 if (s.is_latitudinal or s.is_universal) else 2
        else:
            orient_p = 0 if s.is_meridian else 1
        role_p = 0 if s.category.upper() == "MIDDLE" else 1
        eff_f = min(s.max_floors, target_floors) if target_floors else s.default_floors
        fl_loss = (target_floors - eff_f) if (target_floors and s.max_floors < target_floors) else 0
        gfa_density = (s.floor_area * eff_f) / max(1.0, s.width)
        return (orient_p, role_p, fl_loss, -gfa_density)

    sorted_candidates = sorted(valid, key=candidate_lead_score)

    primaries = list(sorted_candidates)
    if preferred_lead and preferred_lead in valid:
        primaries = [preferred_lead] + [s for s in primaries if s != preferred_lead]

    best_pack: list[SectionType] = []
    best_gfa = 0.0
    best_w = 0.0
    best_fl_diff = float("inf")
    best_has_lead = False

    for primary in primaries:
        pack: list[SectionType] = []
        cur_w = 0.0
        while len(pack) < max_middle_secs and (cur_w + primary.width) <= avail_width:
            pack.append(primary)
            cur_w += primary.width

        for alt in sorted_candidates:
            while len(pack) < max_middle_secs and (cur_w + alt.width) <= avail_width:
                pack.append(alt)
                cur_w += alt.width

        if not pack:
            continue

        pack_gfa = sum(
            s.floor_area * (min(s.max_floors, target_floors) if target_floors else s.default_floors)
            for s in pack
        )
        has_lead = bool(preferred_lead and preferred_lead in pack)
        fl_diff = (
            sum(abs(s.default_floors - target_floors) for s in pack) / len(pack)
            if target_floors is not None else 0.0
        )

        is_better = False
        if not best_pack:
            is_better = True
        elif pack_gfa > (best_gfa * 1.05):
            is_better = True
        elif abs(pack_gfa - best_gfa) <= (best_gfa * 0.05):
            pack_orient_ok = sum(1 for s in pack if (s.is_latitudinal or s.is_universal) if is_near_horizontal) if is_near_horizontal else sum(1 for s in pack if s.is_meridian)
            best_orient_ok = sum(1 for s in best_pack if (s.is_latitudinal or s.is_universal) if is_near_horizontal) if is_near_horizontal else sum(1 for s in best_pack if s.is_meridian)
            if pack_orient_ok > best_orient_ok:
                is_better = True
            elif pack_orient_ok == best_orient_ok:
                if has_lead and not best_has_lead:
                    is_better = True
                elif has_lead == best_has_lead:
                    if fl_diff < (best_fl_diff - 1.0):
                        is_better = True
                    elif abs(fl_diff - best_fl_diff) <= 1.0 and cur_w > best_w:
                        is_better = True

        if is_better:
            best_pack = pack
            best_gfa = pack_gfa
            best_w = cur_w
            best_fl_diff = fl_diff
            best_has_lead = has_lead

    return best_pack


def create_single_linear(
    engine: Any,
    center_line: LineString,
    middle: SectionType,
    end: SectionType,
    floors: int,
    angle: float,
    placement_config: PlacementConfig,
    preferred_lead: SectionType | None = None,
) -> Building | None:
    """Создать один соразмерный линейный корпус на отрезке линии."""
    line_len = center_line.length
    min_len = end.width * 2
    if line_len < min_len:
        return None

    cfg_dict = getattr(engine, "config", {})
    norm_max_len = float(cfg_dict.get("building_max_length", 100.0))
    if getattr(placement_config, "dom_rf_preset", None):
        from src.standards.dom_rf import get_dom_rf_model
        dom_cfg = get_dom_rf_model(placement_config.dom_rf_preset)
        norm_max_len = min(norm_max_len, dom_cfg.max_facade_length_m)
    elif getattr(placement_config, "enforce_facade_limits", False):
        norm_max_len = min(norm_max_len, 80.0)

    effective_line_len = min(line_len, norm_max_len)
    if effective_line_len < min_len:
        return None

    avail = effective_line_len - end.width * 2
    max_mid = max(0, placement_config.max_sections_per_building - 2)

    max_h_m = getattr(engine, "_max_building_height_m", None)
    pref_pool = getattr(engine, "_middle_pool", [middle])
    if angle_to_horizontal(angle) < MIN_MERIDIAN_INSOLATION_ANGLE_DEG:
        lat_pool = [s for s in (pref_pool + getattr(engine, "_end_pool", [])) if not getattr(s, "is_meridian", False)]
        if not lat_pool:
            lat_pool = [
                s for s in engine.library.get_all()
                if (getattr(s, "is_latitudinal", False) or getattr(s, "is_universal", False))
                and s.can_act_as("MIDDLE")
                and is_section_compatible_with_height(s, max_h_m)
            ]
        if lat_pool:
            pref_pool = lat_pool
            middle = lat_pool[0]
        if getattr(end, "is_meridian", False):
            lat_ends = [s for s in getattr(engine, "_end_pool", []) if not getattr(s, "is_meridian", False)]
            if not lat_ends:
                lat_ends = [
                    s for s in engine.library.get_end_sections()
                    if not getattr(s, "is_meridian", False) and is_section_compatible_with_height(s, max_h_m)
                ]
            if lat_ends:
                end = lat_ends[0]
    elif not getattr(engine, "_has_preferred_sections", False):
        merid_pool = [s for s in pref_pool if s.is_meridian]
        if merid_pool:
            pref_pool = merid_pool
            middle = merid_pool[0]

    lead_sec = preferred_lead
    if lead_sec is None:
        lead_sec = (
            pref_pool[getattr(engine, "_placed_building_count", 0) % len(pref_pool)]
            if pref_pool
            else middle
        )

    cand_middles = list(pref_pool)
    if not getattr(engine, "_has_preferred_sections", False):
        is_horiz = angle_to_horizontal(angle) < MIN_MERIDIAN_INSOLATION_ANGLE_DEG
        for s in engine.library.get_middle_sections():
            if not is_section_compatible_with_height(s, max_h_m):
                continue
            if is_horiz and s.is_meridian:
                continue
            if s not in cand_middles and (floors is None or s.min_floors <= floors):
                cand_middles.append(s)

    chosen_middles = find_middle_packing(
        engine, avail, cand_middles, max_mid, target_floors=floors, preferred_lead=lead_sec, facade_angle=angle
    )

    total_secs = len(chosen_middles) + 2
    if total_secs < placement_config.min_sections_per_building:
        return None

    midpoint = center_line.interpolate(line_len / 2.0)
    local_secs = build_linear_local(
        engine,
        middle, end, floors, chosen_middles,
        cascade_floors=placement_config.cascade_floors,
        min_wing_floors=placement_config.min_wing_floors,
        facade_angle=angle,
    )

    c0, c1 = center_line.coords[0], center_line.coords[-1]
    dx_l = (c1[0] - c0[0]) / max(1e-6, line_len)
    dy_l = (c1[1] - c0[1]) / max(1e-6, line_len)
    shifts = [0.0, 2.0, -2.0, 4.0, -4.0, 6.0, -6.0]

    for s in shifts:
        mx = midpoint.x + s * dx_l
        my = midpoint.y + s * dy_l
        placed_secs = engine._transform_sections(local_secs, mx, my, angle)
        building = Building(sections=placed_secs, typology="LINEAR")
        if engine._fits_in_buildable(building):
            engine._placed_building_count = getattr(engine, "_placed_building_count", 0) + 1
            return building

    while len(chosen_middles) > 0:
        chosen_middles.pop()
        if (len(chosen_middles) + 2) < placement_config.min_sections_per_building:
            return None
        local_secs = build_linear_local(
            engine,
            middle, end, floors, chosen_middles,
            cascade_floors=placement_config.cascade_floors,
            min_wing_floors=placement_config.min_wing_floors,
            facade_angle=angle,
        )
        for s in shifts:
            mx = midpoint.x + s * dx_l
            my = midpoint.y + s * dy_l
            placed_secs = engine._transform_sections(local_secs, mx, my, angle)
            building = Building(sections=placed_secs, typology="LINEAR")
            if engine._fits_in_buildable(building):
                engine._placed_building_count = getattr(engine, "_placed_building_count", 0) + 1
                return building
    return None


def create_linears_on_line(
    engine: Any,
    center_line: LineString,
    middle: SectionType,
    end: SectionType,
    floors: int,
    angle: float,
    placement_config: PlacementConfig,
    line_index: int = 0,
) -> list[Building]:
    """Создать цепочку соразмерных линейных зданий (<= 90 м) с разрывами для проездов."""
    line_len = center_line.length
    min_len = end.width * 2
    if line_len < min_len:
        return []

    max_secs = placement_config.max_sections_per_building
    max_sec_len = max(end.width * 2, (max_secs - 2) * middle.width + end.width * 2)
    cfg_dict = getattr(engine, "config", {})
    norm_max_len = float(cfg_dict.get("building_max_length", 100.0))
    passage_gap = float(cfg_dict.get("passage_gap_min", 18.0))

    if getattr(placement_config, "dom_rf_preset", None):
        from src.standards.dom_rf import get_dom_rf_model
        dom_cfg = get_dom_rf_model(placement_config.dom_rf_preset)
        norm_max_len = min(norm_max_len, dom_cfg.max_facade_length_m)
        passage_gap = max(passage_gap, dom_cfg.pedestrian_gap_width_m)
    elif getattr(placement_config, "enforce_facade_limits", False):
        norm_max_len = min(norm_max_len, 80.0)
        passage_gap = max(passage_gap, 12.0)

    max_bldg_len = min(norm_max_len, max_sec_len)

    pref_pool = getattr(engine, "_middle_pool", [middle])
    if angle_to_horizontal(angle) < MIN_MERIDIAN_INSOLATION_ANGLE_DEG:
        lat_pool = [s for s in (pref_pool + getattr(engine, "_end_pool", [])) if not getattr(s, "is_meridian", False)]
        if lat_pool:
            pref_pool = lat_pool
            middle = lat_pool[0]
    pool_len = len(pref_pool) if pref_pool else 1

    if line_len <= max_bldg_len:
        lead_idx = line_index % pool_len
        lead_sec = pref_pool[lead_idx] if pref_pool else middle
        b = create_single_linear(
            engine, center_line, middle, end, floors, angle, placement_config, preferred_lead=lead_sec
        )
        return [b] if b is not None else []

    buildings: list[Building] = []
    d_curr = 0.0
    bldg_in_line = 0

    while d_curr < (line_len - min_len):
        if engine._is_bcr_reached(buildings, placement_config):
            break
        rem_len = line_len - d_curr
        cur_max = min(max_bldg_len, rem_len)
        if cur_max < min_len:
            break

        p_start = center_line.interpolate(d_curr)
        p_end = center_line.interpolate(d_curr + cur_max)
        seg = LineString([p_start, p_end])

        lead_idx = (line_index + bldg_in_line) % pool_len
        lead_sec = pref_pool[lead_idx] if pref_pool else middle

        b = create_single_linear(
            engine, seg, middle, end, floors, angle, placement_config, preferred_lead=lead_sec
        )
        if b is None:
            d_curr += passage_gap
            continue

        fp = b.footprint
        if hasattr(fp, "exterior"):
            b_coords = list(fp.exterior.coords)
        elif hasattr(fp, "geoms") and fp.geoms:
            b_coords = [c for g in fp.geoms if hasattr(g, "exterior") for c in g.exterior.coords]
        else:
            b_coords = []
        rad_ang = math.radians(angle)
        dir_vec = (math.cos(rad_ang), math.sin(rad_ang))
        projs = [c[0] * dir_vec[0] + c[1] * dir_vec[1] for c in b_coords]
        actual_len = max(min_len, max(projs) - min(projs))

        buildings.append(b)
        bldg_in_line += 1
        d_curr += actual_len + passage_gap

    return buildings


def generate_linear(
    engine: Any,
    buildable: Polygon,
    angle: float,
    middle: SectionType,
    end: SectionType,
    floors: int,
    placement_config: PlacementConfig,
) -> list[Building]:
    """Генерация параллельной рядовой застройки соразмерными корпусами (<= 90 м)."""
    fire_gap = engine._get_fire_gap(floors, is_parallel=True)
    insol_gap = engine._get_insolation_gap(floors)
    row_spacing = middle.depth + max(fire_gap, insol_gap)

    row_lines = engine._compute_row_positions(buildable, angle, row_spacing, middle.depth)
    buildings: list[Building] = []

    for r_idx, line in enumerate(row_lines):
        if engine._is_limit_reached(buildings, placement_config):
            break
        cands = create_linears_on_line(
            engine, line, middle, end, floors, angle, placement_config, line_index=r_idx
        )
        for b in cands:
            if engine._is_limit_reached(buildings, placement_config):
                break
            if engine._check_constraints(b, buildings, placement_config):
                buildings.append(b)

    return engine._enforce_normative_limits(buildings, placement_config)
