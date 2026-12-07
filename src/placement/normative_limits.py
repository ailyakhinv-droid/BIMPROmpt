"""Контроль и принудительное соблюдение предельных градостроительных нормативов (BCR, FAR, Height)."""

from __future__ import annotations

import math
from typing import Any, Sequence

from src.models.building import Building, PlacedSection
from src.models.section import SectionType
from src.placement.config import PlacementConfig
from src.placement.geometry import MIN_MERIDIAN_INSOLATION_ANGLE_DEG, angle_to_horizontal


def section_min_height_m(sec: SectionType) -> float:
    """Минимальная физическая высота секции в метрах при min_floors."""
    fh = getattr(sec, "floor_height", 3.0) or 3.0
    gfh = getattr(sec, "ground_floor_height", None)
    has_comm = getattr(sec, "has_commercial_ground", False)
    first_h = gfh if (has_comm and gfh) else fh
    min_f = max(1, int(getattr(sec, "min_floors", 1) or 1))
    return float(first_h) + float(min_f - 1) * float(fh)


def is_section_compatible_with_height(
    sec: SectionType,
    max_building_height_m: float | None,
) -> bool:
    """Проверить, укладывается ли секция на min_floors в предельную высоту H_max."""
    if max_building_height_m is None or float(max_building_height_m) <= 0:
        return True
    return section_min_height_m(sec) <= float(max_building_height_m) + 1e-6


def clamp_section_floors(
    sec: SectionType,
    req_floors: int,
    max_floors_from_h: int | None = None,
    max_building_height_m: float | None = None,
) -> int:
    """Ограничить этажность секции с учетом ее диапазона и предельной высоты."""
    fl = min(req_floors, sec.max_floors)
    if max_floors_from_h is not None:
        fl = min(fl, max_floors_from_h)

    min_f = max(1, int(getattr(sec, "min_floors", 1) or 1))
    max_allowed = sec.max_floors
    if max_floors_from_h is not None:
        max_allowed = min(max_allowed, max_floors_from_h)

    # Жесткий расчет по паспортным характеристикам конкретной секции
    if max_building_height_m and max_building_height_m > 0:
        fh = getattr(sec, "floor_height", 3.0) or 3.0
        gfh = getattr(sec, "ground_floor_height", None) or fh
        has_comm = getattr(sec, "has_commercial_ground", False)
        if has_comm and max_building_height_m >= gfh:
            max_sec_f = 1 + int((max_building_height_m - gfh + 1e-6) // fh)
        elif has_comm:
            max_sec_f = 0
        else:
            max_sec_f = int((max_building_height_m + 1e-6) // fh)
        fl = min(fl, max_sec_f)
        max_allowed = min(max_allowed, max_sec_f)

    if min_f <= max_allowed:
        fl = max(min_f, fl)

    return max(1, fl)


def enforce_normative_limits(
    buildings: list[Building],
    placement_config: PlacementConfig,
    site_area: float,
    config: dict[str, Any] | None = None,
    library: Any | None = None,
    max_floors_from_h: int | None = None,
) -> list[Building]:
    """Строго скорректировать застройку под предельные нормативы BCR, FAR и Height."""
    if not buildings or site_area <= 0:
        return buildings

    cfg = config or {}
    raw_bcr = placement_config.max_bcr if placement_config.max_bcr is not None else cfg.get("max_bcr")
    raw_far = placement_config.max_far if placement_config.max_far is not None else cfg.get("max_far")

    max_bcr = float(raw_bcr) if raw_bcr is not None and float(raw_bcr) > 0 else None
    max_far = float(raw_far) if raw_far is not None and float(raw_far) > 0 else None

    # 0. Ограничение по предельной высоте/этажности (Hard Ceiling)
    raw_h_m = placement_config.max_building_height_m if placement_config.max_building_height_m is not None else cfg.get("max_building_height_m")
    max_h_m = float(raw_h_m) if raw_h_m is not None and float(raw_h_m) > 0 else None

    ceiling_fl = max_floors_from_h
    if getattr(placement_config, "urban_courtyard", False):
        dom_cap = getattr(placement_config, "courtyard_dominant_floors", None)
        if dom_cap and dom_cap > 0:
            ceiling_fl = min(ceiling_fl, dom_cap) if ceiling_fl is not None else dom_cap
    elif placement_config.target_floors and placement_config.target_floors > 0:
        ceiling_fl = min(ceiling_fl, placement_config.target_floors) if ceiling_fl is not None else placement_config.target_floors

    if ceiling_fl is not None or max_h_m is not None:
        for b in buildings:
            for s in b.sections:
                min_f = getattr(s.section_type, "min_floors", 1) or 1
                sec_ceiling = clamp_section_floors(
                    s.section_type,
                    ceiling_fl if ceiling_fl is not None else s.floors,
                    max_floors_from_h=ceiling_fl,
                    max_building_height_m=max_h_m,
                )
                if max_h_m is not None and sec_ceiling < min_f:
                    # Несовместимая секция не должна превышать H_max
                    s.floors = min(s.floors, sec_ceiling)
                else:
                    target_fl = max(min_f, sec_ceiling) if ceiling_fl is not None else sec_ceiling
                    if s.floors > target_fl:
                        s.floors = target_fl
                    elif s.floors < min_f and (max_h_m is None or min_f <= sec_ceiling):
                        s.floors = min_f

    # 0.1. Строгий аудит инсоляции секций типа М (СанПиН 1.2.3685-21)
    if library:
        lat_replacement_pool = [
            s for s in library.get_all()
            if (getattr(s, "is_latitudinal", False) or getattr(s, "is_universal", False) or not getattr(s, "is_meridian", False))
            and s.can_act_as("MIDDLE")
            and is_section_compatible_with_height(s, max_h_m)
        ]
        if lat_replacement_pool:
            for b in buildings:
                for s in b.sections:
                    if getattr(s.section_type, "is_meridian", False):
                        if angle_to_horizontal(s.angle) < MIN_MERIDIAN_INSOLATION_ANGLE_DEG:
                            best_lat = min(lat_replacement_pool, key=lambda c: abs(c.default_floors - s.floors))
                            s.section_type = best_lat
                            clamped_lat = clamp_section_floors(
                                best_lat,
                                max(best_lat.min_floors, s.floors),
                                max_floors_from_h=ceiling_fl,
                                max_building_height_m=max_h_m,
                            )
                            s.floors = max(best_lat.min_floors, clamped_lat) if is_section_compatible_with_height(best_lat, max_h_m) else clamped_lat

    # 1. Ограничение по BCR (процент застройки / пятно подошвы)
    if placement_config.only_ground_parking:
        max_bcr = min(max_bcr or 0.35, 0.35)

    if max_bcr is not None:
        allowed_footprint = site_area * max_bcr
        cur_footprint = sum(b.total_building_area for b in buildings)
        if cur_footprint > allowed_footprint * 1.005:
            kept: list[Building] = []
            acc_footprint = 0.0
            for b in buildings:
                b_area = b.total_building_area
                if acc_footprint + b_area <= allowed_footprint * 1.005:
                    kept.append(b)
                    acc_footprint += b_area

            if not kept and buildings:
                first_b = buildings[0]
                if first_b.total_building_area > allowed_footprint * 1.005:
                    fitted_secs = []
                    acc_sec = 0.0
                    for s in first_b.sections:
                        s_area = s.footprint.area
                        if acc_sec + s_area <= allowed_footprint * 1.005 or not fitted_secs:
                            fitted_secs.append(s)
                            acc_sec += s_area
                    buildings = [Building(sections=fitted_secs, typology=first_b.typology)]
                else:
                    buildings = [first_b]
            else:
                buildings = kept

    # 2. Ограничение по FAR (суммарная общая площадь / GFA) и вместимости наземных парковок
    allowed_gfa = site_area * max_far if max_far is not None else None

    if placement_config.only_ground_parking and buildings:
        cur_fp = sum(b.total_building_area for b in buildings)
        free_l = max(0.0, site_area - cur_fp)
        drv_est = free_l * 0.18
        green_min = site_area * 0.25
        avail_park_m2 = max(0.0, free_l - drv_est - green_min)
        max_ground_stalls = int(avail_park_m2 / 22.5)
        gfa_cap_by_parking = max(100.0, max_ground_stalls * 115.0)
        if allowed_gfa is None or gfa_cap_by_parking < allowed_gfa:
            allowed_gfa = gfa_cap_by_parking

    if allowed_gfa is not None and buildings:
        cur_gfa = sum(b.total_gfa for b in buildings)
        if cur_gfa > allowed_gfa * 1.005:
            has_towers = any(
                getattr(b, "typology", "").upper() in ("TOWER", "TOWERS", "POINT")
                or any(getattr(s.section_type, "is_tower", False) or s.section_type.category == "TOWER" for s in b.sections)
                for b in buildings
            )

            if has_towers or getattr(placement_config, "urban_courtyard", False):
                kept_towers: list[Building] = []
                acc_gfa = 0.0
                for b in buildings:
                    b_gfa = b.total_gfa
                    if acc_gfa + b_gfa <= allowed_gfa * 1.08 or not kept_towers:
                        kept_towers.append(b)
                        acc_gfa += b_gfa
                buildings = kept_towers
            else:
                ratio = allowed_gfa / cur_gfa
                new_buildings: list[Building] = []
                for b in buildings:
                    new_sections: list[PlacedSection] = []
                    for s in b.sections:
                        min_f = getattr(s.section_type, "min_floors", 1)
                        target_f = max(min_f, int(round(s.floors * ratio)))
                        if ceiling_fl is not None or max_h_m is not None:
                            target_f = clamp_section_floors(
                                s.section_type,
                                target_f,
                                max_floors_from_h=ceiling_fl,
                                max_building_height_m=max_h_m,
                            )
                        new_sections.append(
                            PlacedSection(
                                section_type=s.section_type,
                                x=s.x,
                                y=s.y,
                                angle=s.angle,
                                floors=max(1, target_f),
                                is_flipped=s.is_flipped,
                                floor_height=s.floor_height,
                                ground_floor_height=s.ground_floor_height,
                            )
                        )
                    new_buildings.append(
                        Building(
                            sections=new_sections,
                            typology=getattr(b, "typology", "LINEAR"),
                        )
                    )
                buildings = new_buildings

    return buildings
