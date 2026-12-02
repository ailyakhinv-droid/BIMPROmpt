"""Движок расстановки зданий на участке (Фасад для обратной совместимости).

Основная модульная реализация расположена в пакете `src.placement/`:
- `src.placement.config`: PlacementConfig, PlacementResult
- `src.placement.geometry`: углы, анализ профиля фронта, нормали, расчет линий
- `src.placement.constraints`: границы, противопожарные расстояния, инсоляция
- `src.placement.normative_limits`: высотный потолок, предельные BCR и FAR
- `src.placement.linear_layout`: рядовая посадка
- `src.placement.u_shape_layout`: П-образные и Г-образные корпуса со дворами
- `src.placement.tower_layout`: точечная и башенная застройка
- `src.placement.mixed_layout`: естественная смешанная квартальная композиция (AUTO)
- `src.placement.engine`: координатор расстановки PlacementEngine
"""

from __future__ import annotations

from src.placement import (
    MIN_MERIDIAN_INSOLATION_ANGLE_DEG,
    RECOMMENDED_MERIDIAN_ANGLE_DEG,
    PlacementConfig,
    PlacementEngine,
    PlacementResult,
    analyze_front_profile,
    angle_to_horizontal,
    build_l_shape_local,
    build_linear_local,
    build_u_shape_local,
    check_placement_constraints,
    classify_fire_gap,
    clamp_section_floors,
    compute_row_positions,
    create_l_building,
    create_linears_on_line,
    create_single_linear,
    create_single_tower,
    create_u_building,
    enforce_normative_limits,
    fill_remaining_space,
    find_middle_packing,
    fits_in_buildable,
    generate_l_shape_layout,
    generate_linear,
    generate_mixed_layout,
    generate_tower_layout,
    generate_u_shape_layout,
    get_building_edges_with_normals,
    get_solar_courtyard_angle,
    transform_sections,
)

__all__ = [
    "PlacementEngine",
    "PlacementConfig",
    "PlacementResult",
    "MIN_MERIDIAN_INSOLATION_ANGLE_DEG",
    "RECOMMENDED_MERIDIAN_ANGLE_DEG",
    "angle_to_horizontal",
    "analyze_front_profile",
    "compute_row_positions",
    "get_building_edges_with_normals",
    "classify_fire_gap",
    "check_placement_constraints",
    "fits_in_buildable",
    "clamp_section_floors",
    "enforce_normative_limits",
    "create_single_tower",
    "generate_tower_layout",
    "build_linear_local",
    "find_middle_packing",
    "create_single_linear",
    "create_linears_on_line",
    "generate_linear",
    "transform_sections",
    "get_solar_courtyard_angle",
    "build_u_shape_local",
    "build_l_shape_local",
    "create_u_building",
    "create_l_building",
    "generate_u_shape_layout",
    "generate_l_shape_layout",
    "fill_remaining_space",
    "generate_mixed_layout",
]
