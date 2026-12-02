"""Пакет алгоритмов пространственной посадки зданий (Placement Subsystem)."""

from src.placement.config import PlacementConfig, PlacementResult
from src.placement.engine import PlacementEngine
from src.placement.geometry import (
    MIN_MERIDIAN_INSOLATION_ANGLE_DEG,
    RECOMMENDED_MERIDIAN_ANGLE_DEG,
    angle_to_horizontal,
    analyze_front_profile,
    compute_row_positions,
    get_building_edges_with_normals,
)
from src.placement.constraints import (
    classify_fire_gap,
    check_placement_constraints,
    fits_in_buildable,
)
from src.placement.normative_limits import (
    clamp_section_floors,
    enforce_normative_limits,
)
from src.placement.tower_layout import (
    create_single_tower,
    generate_tower_layout,
)
from src.placement.linear_layout import (
    build_linear_local,
    find_middle_packing,
    create_single_linear,
    create_linears_on_line,
    generate_linear,
)
from src.placement.u_shape_layout import (
    transform_sections,
    get_solar_courtyard_angle,
    build_u_shape_local,
    build_l_shape_local,
    create_u_building,
    create_l_building,
    generate_u_shape_layout,
    generate_l_shape_layout,
)
from src.placement.mixed_layout import (
    fill_remaining_space,
    generate_mixed_layout,
)
from src.placement.street_front_layout import (
    extract_block_edges,
    generate_street_front_layout,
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
    "extract_block_edges",
    "generate_street_front_layout",
]
