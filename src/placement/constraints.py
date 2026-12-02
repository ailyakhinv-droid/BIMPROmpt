"""Проверка геометрических, противопожарных и инсоляционных ограничений застройки."""

from __future__ import annotations

import math
from typing import Any, Sequence

from shapely.geometry import MultiPolygon, Point, Polygon
from src.models.building import Building
from src.placement.config import PlacementConfig
from src.placement.geometry import (
    MIN_MERIDIAN_INSOLATION_ANGLE_DEG,
    angle_to_horizontal,
    get_building_edges_with_normals,
)


def fits_in_buildable(
    building: Building,
    buildable_area: Polygon | MultiPolygon,
    active_block_poly: Polygon | None = None,
) -> bool:
    """Проверить, что здание строго помещается в зону допустимой застройки."""
    try:
        footprint = building.footprint
        target = active_block_poly or buildable_area
        return target.buffer(1e-3).covers(footprint)
    except Exception:
        return False


def classify_fire_gap(
    b1: Building,
    b2: Building,
    gap_end: float = 10.0,
    gap_parallel: float = 18.0,
) -> tuple[float, str]:
    """Определить требуемое нормативное противопожарное расстояние между зданиями.

    Нормативы СП 4.13130, СП 42.13330:
    - 10 м: минимальный просвет между глухими торцами секций (END_TO_END)
      или между торцом и лицевым/дворовым фасадом (END_TO_FACADE).
    - 15-20 м (по умолч. 18 м): минимальное расстояние при параллельной посадке
      между продольными фасадами (FACADE_PARALLEL).
    - Для башен (точечных домов): все 4 стороны являются лицевыми фасадами.
    """
    D = b1.footprint.distance(b2.footprint)
    edges1 = get_building_edges_with_normals(b1)
    edges2 = get_building_edges_with_normals(b2)

    facing_pairs: list[tuple[float, str, str]] = []
    for e1 in edges1:
        for e2 in edges2:
            d = e1["line"].distance(e2["line"])
            if d > D + 1.5:
                continue
            n1 = e1["normal"]
            n2 = e2["normal"]
            dot = n1[0] * n2[0] + n1[1] * n2[1]
            if dot > -0.2:
                continue
            vx = e2["mid"][0] - e1["mid"][0]
            vy = e2["mid"][1] - e1["mid"][1]
            if (vx * n1[0] + vy * n1[1]) <= 0:
                continue
            facing_pairs.append((d, e1["type"], e2["type"]))

    if not facing_pairs:
        min_d = float("inf")
        pair_types = ("FACADE", "FACADE")
        for e1 in edges1:
            for e2 in edges2:
                d = e1["line"].distance(e2["line"])
                if d < min_d:
                    min_d = d
                    pair_types = (e1["type"], e2["type"])
        facing_pairs.append((min_d, pair_types[0], pair_types[1]))

    is_facade_facade = any(p[1] == "FACADE" and p[2] == "FACADE" for p in facing_pairs if p[0] <= D + 1.0)
    is_end_end = any(p[1] == "END" and p[2] == "END" for p in facing_pairs if p[0] <= D + 1.0)
    is_end_facade = any(
        (p[1] == "END" and p[2] == "FACADE") or (p[1] == "FACADE" and p[2] == "END")
        for p in facing_pairs
        if p[0] <= D + 1.0
    )

    if is_facade_facade:
        return gap_parallel, "FACADE_PARALLEL"
    elif is_end_end and not is_end_facade:
        return gap_end, "END_TO_END"
    elif is_end_facade:
        return gap_end, "END_TO_FACADE"
    else:
        return gap_end, "END_TO_END"


def check_placement_constraints(
    new_building: Building,
    existing_buildings: list[Building],
    placement_config: PlacementConfig | None = None,
    site_area: float = 0.0,
    config: dict[str, Any] | None = None,
) -> bool:
    """Проверить нормативные противопожарные и инсоляционные расстояния, а также лимит BCR."""
    cfg = config or {}

    # 0. Ограничение инсоляции для меридиональных секций (СанПиН 1.2.3685-21)
    for sec in new_building.sections:
        if getattr(sec.section_type, "is_meridian", False):
            if angle_to_horizontal(sec.angle) < MIN_MERIDIAN_INSOLATION_ANGLE_DEG:
                return False

    if placement_config is not None:
        if len(new_building.sections) > placement_config.max_sections_per_building:
            return False
        if new_building.typology != "TOWER" and len(new_building.sections) < placement_config.min_sections_per_building:
            return False

        raw_bcr = placement_config.max_bcr if placement_config.max_bcr is not None else cfg.get("max_bcr")
        if raw_bcr is not None and site_area > 0:
            max_bcr = float(raw_bcr)
            cur_fp = sum(b.total_building_area for b in existing_buildings) + new_building.total_building_area
            if cur_fp > site_area * max_bcr * 1.005:
                return False

    new_fp = new_building.footprint
    gap_end = float(getattr(placement_config, "fire_gap_end_to_end", None) or cfg.get("fire_gap_end_to_end", 10.0))
    gap_parallel = float(getattr(placement_config, "fire_gap_parallel", None) or cfg.get("fire_gap_parallel", 18.0))

    for existing in existing_buildings:
        exist_fp = existing.footprint

        if new_fp.intersects(exist_fp):
            return False

        distance = new_fp.distance(exist_fp)

        # Дифференцированный противопожарный разрыв
        req_fire_dist, gap_mode = classify_fire_gap(
            new_building, existing, gap_end=gap_end, gap_parallel=gap_parallel
        )
        if distance < req_fire_dist - 1e-3:
            return False

        # Инсоляционный разрыв проверяется для обращённых фасадов
        max_height = max(new_building.height, existing.height)
        insol_factor = float(cfg.get("insolation_factor", 0.5))
        req_insol_gap = max_height * insol_factor

        if gap_mode == "FACADE_PARALLEL":
            if distance < req_insol_gap - 1e-3:
                return False
        else:
            if distance < gap_end - 1e-3:
                return False

        # Направленная защита от затенения высотными башнями (H >= 35м / >= 12 эт.)
        is_tower_interaction = (
            getattr(new_building, "typology", "").upper() in ("TOWER", "TOWERS", "POINT")
            or getattr(existing, "typology", "").upper() in ("TOWER", "TOWERS", "POINT")
            or any(getattr(s.section_type, "category", "").upper() == "TOWER" for s in new_building.sections)
            or any(getattr(s.section_type, "category", "").upper() == "TOWER" for s in existing.sections)
        )
        if is_tower_interaction:
            c_new = new_fp.centroid
            c_ext = exist_fp.centroid
            if new_building.height >= existing.height:
                higher_b, lower_b = new_building, existing
                h_c, l_c = c_new, c_ext
            else:
                higher_b, lower_b = existing, new_building
                h_c, l_c = c_ext, c_new

            v_dx = l_c.x - h_c.x
            v_dy = l_c.y - h_c.y

            # Если высотная башня расположена к югу от жилого дома (v_dy > 0),
            # точечная башня имеет узкий угол затенения, солнце огибает ее за 30-45 минут (СанПиН 1.2.3685-21).
            if higher_b.height >= 35.0 and v_dy > 0 and v_dy > abs(v_dx) * 0.50:
                req_south_shadow_gap = max(gap_parallel, higher_b.height * 0.40)
                if distance < req_south_shadow_gap - 1e-3:
                    return False

            # Защита меридиональных секций М к востоку/западу
            has_m_lower = any(getattr(s.section_type, "is_meridian", False) for s in lower_b.sections)
            has_m_higher = any(getattr(s.section_type, "is_meridian", False) for s in higher_b.sections)
            if (has_m_lower or has_m_higher) and higher_b.height >= 28.0 and abs(v_dx) > abs(v_dy) * 0.70:
                req_lateral_meridian_gap = max(gap_parallel, higher_b.height * 0.35)
                if distance < req_lateral_meridian_gap - 1e-3:
                    return False

    return True
