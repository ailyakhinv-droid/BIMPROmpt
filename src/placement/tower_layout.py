"""Модуль генерации точечной и башенной застройки (Tower / Point layout)."""

from __future__ import annotations

import math
from typing import Any, TYPE_CHECKING

from shapely.geometry import Polygon

from src.core.buildable_area import get_obb_dimensions
from src.models.building import Building, PlacedSection
from src.models.section import SectionType
from src.placement.config import PlacementConfig

if TYPE_CHECKING:
    from src.placement.engine import PlacementEngine


def create_single_tower(
    x: float,
    y: float,
    angle: float,
    tower_sec: SectionType,
    floors: int,
    floor_height: float = 3.0,
    ground_floor_height: float | None = None,
    clamp_floors_fn: Any | None = None,
) -> Building:
    """Создать отдельное башенное (точечное) 1-секционное здание."""
    if clamp_floors_fn is not None:
        fl = clamp_floors_fn(tower_sec, floors)
    else:
        fl = min(floors, tower_sec.max_floors)

    placed_sec = PlacedSection(
        section_type=tower_sec,
        x=x,
        y=y,
        angle=angle,
        floors=fl,
        floor_height=getattr(tower_sec, "floor_height", floor_height),
        ground_floor_height=getattr(tower_sec, "ground_floor_height", ground_floor_height),
    )
    return Building(sections=[placed_sec], typology="TOWER")


def generate_tower_layout(
    engine: Any,
    buildable: Polygon,
    angle: float,
    tower_sec: SectionType,
    floors: int,
    placement_config: PlacementConfig,
) -> list[Building]:
    """Генерация регулярной / шахматной точечной (башенной) застройки.

    Размещает отдельно стоящие башни с соблюдением требований инсоляции,
    освещенности и противопожарных разрывов.
    """
    length, width, _ = get_obb_dimensions(buildable)
    centroid = buildable.centroid

    fire_gap = engine._get_fire_gap(floors, is_parallel=True)
    cur_fh = getattr(engine, "_current_floor_height", 3.0)
    cur_gfh = getattr(engine, "_current_ground_floor_height", None)
    gh = getattr(tower_sec, "ground_floor_height", None) or cur_fh
    fh = getattr(tower_sec, "floor_height", None) or cur_fh
    h = gh + (floors - 1) * fh if getattr(tower_sec, "has_commercial_ground", False) else floors * fh
    cfg_dict = getattr(engine, "config", {})
    insol_factor = float(cfg_dict.get("insolation_factor", 0.5))
    req_gap = max(fire_gap, h * insol_factor, 24.0)

    step_x = tower_sec.width + req_gap
    step_y = tower_sec.depth + req_gap

    cols = max(1, int((length + req_gap) / step_x))
    rows = max(1, int((width + req_gap) / step_y))

    span_x = (cols - 1) * step_x
    span_y = (rows - 1) * step_y
    start_ox = -span_x / 2.0
    start_oy = -span_y / 2.0

    rad_p = math.radians(angle)
    rad_n = math.radians(angle + 90.0)
    ux = (math.cos(rad_p), math.sin(rad_p))
    uy = (math.cos(rad_n), math.sin(rad_n))

    patterns = ["staggered", "grid"]
    best_buildings: list[Building] = []

    for pattern in patterns:
        cand_buildings: list[Building] = []
        for r in range(rows):
            if engine._is_limit_reached(cand_buildings, placement_config):
                break
            min_t_fl = getattr(tower_sec, "min_floors", 1) or 1
            if placement_config.cascade_floors and rows > 1:
                row_fl = max(min_t_fl, floors - (rows - 1 - r) * 2)
            else:
                row_fl = max(min_t_fl, floors)

            x_offset = (step_x * 0.5) if (pattern == "staggered" and r % 2 == 1 and cols > 1) else 0.0

            for c in range(cols):
                if engine._is_limit_reached(cand_buildings, placement_config):
                    break
                ox = start_ox + c * step_x + x_offset
                oy = start_oy + r * step_y
                px = centroid.x + ox * ux[0] + oy * uy[0]
                py = centroid.y + ox * ux[1] + oy * uy[1]

                cand_b = engine._create_single_tower(px, py, angle, tower_sec, row_fl)
                if engine._fits_in_buildable(cand_b) and engine._check_constraints(
                    cand_b, cand_buildings, placement_config
                ):
                    cand_buildings.append(cand_b)

        if len(cand_buildings) > len(best_buildings):
            best_buildings = cand_buildings

    if not best_buildings:
        cand_single = engine._create_single_tower(centroid.x, centroid.y, angle, tower_sec, floors)
        if engine._fits_in_buildable(cand_single):
            best_buildings.append(cand_single)

    return engine._enforce_normative_limits(best_buildings, placement_config)
