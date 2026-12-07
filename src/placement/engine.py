"""Движок расстановки типовых секций и зданий (PlacementEngine).

Координирует выбор градостроительной типологии (AUTO / MIXED, U_SHAPE, L_SHAPE, TOWER, LINEAR, PERIMETER),
нарезку улично-дорожной сетью на урбан-блоки, соблюдение нормативных ограничений (BCR, FAR, Height)
и применение градостроительной морфологии по Стандарту КРТ ДОМ.РФ.
"""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import MultiPolygon, Polygon

from src.core.buildable_area import get_obb_dimensions
from src.library.section_library import SectionLibrary
from src.models.building import Building, PlacedSection
from src.models.section import SectionType
from src.models.site import Site
from src.placement.config import PlacementConfig, PlacementResult
from src.placement.constraints import (
    check_placement_constraints,
    classify_fire_gap as _classify_fire_gap,
    fits_in_buildable as _fits_in_buildable_fn,
)
from src.placement.geometry import (
    MIN_MERIDIAN_INSOLATION_ANGLE_DEG,
    RECOMMENDED_MERIDIAN_ANGLE_DEG,
    analyze_front_profile,
    angle_to_horizontal,
    compute_row_positions,
    get_building_edges_with_normals,
)
from src.placement.linear_layout import (
    build_linear_local,
    create_linears_on_line,
    create_single_linear,
    find_middle_packing,
    generate_linear,
)
from src.placement.mixed_layout import fill_remaining_space, generate_mixed_layout
from src.placement.street_front_layout import generate_street_front_layout
from src.placement.normative_limits import (
    clamp_section_floors,
    enforce_normative_limits,
    is_section_compatible_with_height,
    section_min_height_m,
)
from src.placement.tower_layout import create_single_tower, generate_tower_layout
from src.placement.u_shape_layout import (
    build_l_shape_local,
    build_u_shape_local,
    create_l_building,
    create_u_building,
    generate_l_shape_layout,
    generate_u_shape_layout,
    get_solar_courtyard_angle,
    transform_sections,
)

# Свойства-алиасы для Building для совместимости с API анализа и тестов
if not hasattr(Building, "footprint_area"):
    Building.footprint_area = property(lambda self: self.total_building_area if self.sections else 0.0)
if not hasattr(Building, "gfa"):
    Building.gfa = property(lambda self: self.total_gfa if self.sections else 0.0)


class PlacementEngine:
    """Движок расстановки типовых секций и зданий."""

    def __init__(
        self,
        site_or_config: Site | PlacementConfig | dict[str, Any] | None = None,
        library: SectionLibrary | None = None,
        config: dict[str, Any] | PlacementConfig | None = None,
    ) -> None:
        """Инициализировать движок. Поддерживает как (site, library, config), так и (PlacementConfig)."""
        if isinstance(site_or_config, PlacementConfig):
            self.placement_config: PlacementConfig | None = site_or_config
            self.site: Site | None = None
            self.library: SectionLibrary = library if library is not None else SectionLibrary()
            self.config: dict[str, Any] = config if isinstance(config, dict) else {}
        elif isinstance(site_or_config, dict):
            self.placement_config = None
            self.site = None
            self.library = library if library is not None else SectionLibrary()
            self.config = site_or_config
        else:
            self.site = site_or_config
            self.library = library if library is not None else SectionLibrary()
            if isinstance(config, PlacementConfig):
                self.placement_config = config
                self.config = {}
            else:
                self.placement_config = None
                self.config = config if config is not None else {}

        # Инициализация параметров высоты
        cfg_dict = self.config
        p_cfg = getattr(self, "placement_config", None)

        floor_h = 3.0
        if p_cfg and p_cfg.floor_height is not None:
            floor_h = float(p_cfg.floor_height)
        elif "floor_height" in cfg_dict:
            floor_h = float(cfg_dict["floor_height"])
        self._current_floor_height: float = floor_h

        ground_h = None
        if p_cfg and p_cfg.ground_floor_height is not None:
            ground_h = float(p_cfg.ground_floor_height)
        elif "ground_floor_height" in cfg_dict:
            ground_h = float(cfg_dict["ground_floor_height"]) if cfg_dict["ground_floor_height"] is not None else None
        self._current_ground_floor_height: float | None = ground_h

        max_h = None
        if p_cfg and p_cfg.max_building_height_m is not None:
            max_h = float(p_cfg.max_building_height_m)
        elif "max_building_height_m" in cfg_dict:
            max_h = float(cfg_dict["max_building_height_m"]) if cfg_dict["max_building_height_m"] is not None else None
        self._max_building_height_m: float | None = max_h

        max_floors_from_h = None
        if self._max_building_height_m and self._max_building_height_m >= 9.0:
            gh = (
                self._current_ground_floor_height
                if self._current_ground_floor_height is not None
                else self._current_floor_height
            )
            extra_first = max(0.0, gh - self._current_floor_height)
            max_floors_from_h = max(
                1,
                int((self._max_building_height_m - extra_first) // self._current_floor_height),
            )
        self._max_floors_from_h = max_floors_from_h

        if self.site is not None and getattr(self.site, "buildable_area", None) is None:
            try:
                b_setback = float(self.config.get("boundary_setback", 6.0))
                r_setback = float(self.config.get("red_line_setback", 5.0))
                self.site.compute_buildable_area(b_setback, r_setback)
            except Exception:
                pass

    def place(
        self,
        site_or_poly: Site | Polygon,
        placement_config: PlacementConfig | None = None,
    ) -> PlacementResult:
        """Разместить секции на участке (Site или Polygon) и вернуть PlacementResult."""
        if placement_config is None:
            placement_config = getattr(self, "placement_config", None) or PlacementConfig()

        if isinstance(site_or_poly, Polygon):
            site = Site(boundary=site_or_poly)
            b_setback = float(self.config.get("boundary_setback", 6.0))
            r_setback = float(self.config.get("red_line_setback", 5.0))
            site.compute_buildable_area(boundary_setback=b_setback, red_line_setback=r_setback)
            self.site = site
        elif isinstance(site_or_poly, Site):
            self.site = site_or_poly
            if self.site.buildable_area is None:
                b_setback = float(self.config.get("boundary_setback", 6.0))
                r_setback = float(self.config.get("red_line_setback", 5.0))
                self.site.compute_buildable_area(boundary_setback=b_setback, red_line_setback=r_setback)
        else:
            raise TypeError(f"Expected Site or Polygon, got {type(site_or_poly)}")

        buildings = self.generate(placement_config)
        site_area = self.site.area if self.site else 0.0
        footprint = sum(b.footprint_area for b in buildings)
        bcr = footprint / site_area if site_area > 0 else 0.0
        gfa = sum(b.gfa for b in buildings)
        far = gfa / site_area if site_area > 0 else 0.0

        return PlacementResult(
            buildings=buildings,
            site_area=site_area,
            footprint_area=footprint,
            bcr=bcr,
            gfa=gfa,
            far=far,
        )

    def _is_bcr_reached(
        self,
        buildings: list[Building],
        placement_config: PlacementConfig | None = None,
    ) -> bool:
        """Проверить, достигнут ли предельный BCR (или квота подблока) по текущей застройке."""
        if not buildings or not getattr(self.site, "area", None) or self.site.area <= 0:
            return False
        cur_footprint = sum(b.total_building_area for b in buildings)
        active_budget = getattr(self, "_active_footprint_budget", None)
        if active_budget is not None:
            return cur_footprint >= float(active_budget) * 0.999
        raw_bcr = (
            placement_config.max_bcr
            if (placement_config and placement_config.max_bcr is not None)
            else self.config.get("max_bcr")
        )
        if raw_bcr is None or float(raw_bcr) <= 0:
            return False
        max_bcr = float(raw_bcr)
        return cur_footprint >= self.site.area * max_bcr * 0.999

    def _is_far_reached(
        self,
        buildings: list[Building],
        placement_config: PlacementConfig | None = None,
    ) -> bool:
        """Проверить, достигнут ли предельный FAR по текущей застройке."""
        if not buildings or not getattr(self.site, "area", None) or self.site.area <= 0:
            return False
        raw_far = (
            placement_config.max_far
            if (placement_config and placement_config.max_far is not None)
            else self.config.get("max_far")
        )
        if raw_far is None or float(raw_far) <= 0:
            return False
        max_far = float(raw_far)
        cur_gfa = sum(b.total_gfa for b in buildings)
        return cur_gfa >= self.site.area * max_far * 0.999

    def _is_limit_reached(
        self,
        buildings: list[Building],
        placement_config: PlacementConfig | None = None,
    ) -> bool:
        """Проверить, достигнут ли любой из предельных нормативов (BCR или FAR)."""
        return self._is_bcr_reached(buildings, placement_config) or self._is_far_reached(buildings, placement_config)

    def generate(
        self,
        placement_config: PlacementConfig | None = None,
    ) -> list[Building]:
        """Сгенерировать расстановку зданий на участке."""
        if placement_config is None:
            placement_config = getattr(self, "placement_config", None) or PlacementConfig()

        if self.site is None or getattr(self.site, "buildable_area", None) is None:
            raise ValueError(
                "Зона допустимой застройки не вычислена. "
                "Вызовите site.compute_buildable_area() перед расстановкой."
            )

        self._placed_building_count: int = 0

        if placement_config.floor_height is not None:
            self._current_floor_height = float(placement_config.floor_height)
        else:
            self._current_floor_height = float(self.config.get("floor_height", 3.0))

        if placement_config.ground_floor_height is not None:
            self._current_ground_floor_height = float(placement_config.ground_floor_height)
        else:
            self._current_ground_floor_height = self.config.get("ground_floor_height")

        self._max_building_height_m = (
            placement_config.max_building_height_m
            if placement_config.max_building_height_m is not None
            else self.config.get("max_building_height_m")
        )

        max_floors_from_h = None
        if self._max_building_height_m and self._max_building_height_m >= 9.0:
            ground_h = (
                self._current_ground_floor_height
                if self._current_ground_floor_height is not None
                else float(self.config.get("ground_floor_height", self._current_floor_height))
            )
            extra_first = max(0.0, ground_h - self._current_floor_height)
            max_floors_from_h = max(
                1,
                int((self._max_building_height_m - extra_first) // self._current_floor_height),
            )
        self._max_floors_from_h = max_floors_from_h

        buildable = self.site.buildable_area

        # 1. Основная ось участка
        if placement_config.placement_angle is not None:
            primary_angle = placement_config.placement_angle
        else:
            front_prof = analyze_front_profile(buildable)
            primary_angle = front_prof["primary_edge_angle"]

        self._last_primary_angle = primary_angle

        # 2. Выбор секций
        sections = self._select_sections(placement_config)
        if not sections:
            return []

        middle = sections["middle"]
        end = sections.get("end", middle)
        corner = sections.get("corner", middle)
        tower = sections.get("tower", middle)

        self._middle_pool = sections.get("middle_pool", [middle])
        self._end_pool = sections.get("end_pool", [end])
        self._corner_pool = sections.get("corner_pool", [corner])
        self._tower_pool = sections.get("tower_pool", [tower])
        self._has_preferred_sections = bool(placement_config.preferred_section_ids)

        # 3. Этажность
        floors = placement_config.target_floors
        if floors is None:
            floors = middle.default_floors
        floors = self._clamp_floors(middle, floors)

        # 4. Проверка нарезки улично-дорожной сетью на кварталы
        roads_res = getattr(self.site, "roads_result", None)
        sub_blocks = [
            b for b in getattr(roads_res, "sub_blocks", [])
            if b and not b.is_empty and b.area >= 600.0
        ] if roads_res else []

        if not sub_blocks and isinstance(buildable, MultiPolygon) and len(buildable.geoms) > 1:
            sub_blocks = [p for p in buildable.geoms if p.area >= 600.0]

        if len(sub_blocks) >= 2:
            all_buildings: list[Building] = []
            raw_bcr = (
                placement_config.max_bcr
                if placement_config.max_bcr is not None
                else self.config.get("max_bcr")
            )
            total_bcr_budget = (
                self.site.area * float(raw_bcr)
                if (raw_bcr is not None and float(raw_bcr) > 0 and self.site.area > 0)
                else None
            )
            remaining_blocks_area = sum(b.area for b in sub_blocks)
            old_budget = getattr(self, "_active_footprint_budget", None)
            try:
                for b_idx, block_poly in enumerate(sub_blocks):
                    if total_bcr_budget is not None and remaining_blocks_area > 0:
                        used_footprint = sum(b.total_building_area for b in all_buildings)
                        remaining_budget = max(0.0, total_bcr_budget - used_footprint)
                        if remaining_budget <= 1.0:
                            break
                        self._active_footprint_budget = remaining_budget * (block_poly.area / remaining_blocks_area)
                        self._remaining_total_bcr_budget = remaining_budget
                    else:
                        self._active_footprint_budget = None
                        self._remaining_total_bcr_budget = None

                    block_b = self._generate_for_sub_block(
                        block_poly=block_poly,
                        placement_config=placement_config,
                        sections=sections,
                        floors=floors,
                        max_floors_from_h=max_floors_from_h,
                        block_index=b_idx,
                        total_blocks=len(sub_blocks),
                        existing_buildings=all_buildings,
                    )
                    all_buildings.extend(block_b)
                    remaining_blocks_area = max(0.0, remaining_blocks_area - block_poly.area)
            finally:
                self._active_footprint_budget = old_budget
                self._remaining_total_bcr_budget = None
            final_buildings = self._enforce_normative_limits(all_buildings, placement_config)
            return self._apply_morphology_pipeline(final_buildings, placement_config)

        # 5. Выбор стратегии в зависимости от типологии (для единого квартала)
        typology = placement_config.typology.upper()

        all_pref_are_towers = False
        if placement_config.preferred_section_ids:
            pref_types = [self.library.get_by_id(sid) for sid in placement_config.preferred_section_ids]
            pref_types = [s for s in pref_types if s is not None]
            if pref_types and all(s.category.upper() == "TOWER" or (not s.can_act_as("MIDDLE") and not s.can_act_as("CORNER")) for s in pref_types):
                all_pref_are_towers = True

        if typology in ("TOWER", "TOWERS", "POINT") or (typology in ("AUTO", "MIXED") and all_pref_are_towers):
            tower_sec = sections.get("tower", middle)
            t_floors = placement_config.target_floors or tower_sec.default_floors
            if max_floors_from_h is not None:
                t_floors = min(t_floors, max_floors_from_h)
            if not self._has_preferred_sections and t_floors < tower_sec.min_floors:
                viable_mid = [
                    s for s in self._filter_sections_by_height(self.library.get_middle_sections())
                    if s.min_floors <= t_floors <= s.max_floors
                ]
                if viable_mid:
                    tower_sec = viable_mid[0]
            t_floors = self._clamp_floors(tower_sec, t_floors)
            buildings = self._generate_tower_layout(
                buildable, primary_angle, tower_sec, t_floors, placement_config
            )
        elif typology in ("LINEAR", "SECTIONAL"):
            buildings = self._generate_linear(
                buildable, primary_angle, middle, end, floors, placement_config
            )
        elif typology == "U_SHAPE":
            buildings = self._generate_u_shape_layout(
                buildable, primary_angle, middle, corner, end, floors, placement_config
            )
        elif typology == "L_SHAPE":
            buildings = self._generate_l_shape_layout(
                buildable, primary_angle, middle, corner, end, floors, placement_config
            )
        elif typology in ("PERIMETER", "URBAN_BLOCK", "COURTYARD"):
            from src.core.perimeter_placement import PerimeterPlacementEngine
            engine = PerimeterPlacementEngine(self.site, self.library, self.config)
            buildings = engine.generate(
                buildable,
                primary_angle,
                self._middle_pool,
                self._corner_pool,
                self._end_pool,
                floors,
                placement_config,
            )
        elif typology in ("STREET_FRONT", "EDGE_FOLLOWING"):
            buildings = self._generate_street_front_layout(
                buildable, middle, end, floors, placement_config, corner=corner
            )
        else:  # AUTO / MIXED
            buildings = self._generate_mixed_layout(
                buildable, primary_angle, middle, corner, end, floors, placement_config
            )

        final_buildings = self._enforce_normative_limits(buildings, placement_config)
        return self._apply_morphology_pipeline(final_buildings, placement_config)

    def _generate_for_sub_block(
        self,
        block_poly: Polygon,
        placement_config: PlacementConfig,
        sections: dict[str, Any],
        floors: int,
        max_floors_from_h: int | None = None,
        block_index: int = 0,
        total_blocks: int = 1,
        existing_buildings: list[Building] | None = None,
    ) -> list[Building]:
        """Сгенерировать застройку внутри отдельного урбан-блока (квартала)."""
        if not block_poly or block_poly.is_empty or block_poly.area < 500.0:
            return []

        front_prof = analyze_front_profile(block_poly)
        if placement_config.placement_angle is not None:
            primary_angle = placement_config.placement_angle
        else:
            primary_angle = front_prof["primary_edge_angle"]

        middle = sections["middle"]
        end = sections.get("end", middle)
        corner = sections.get("corner", middle)
        tower = sections.get("tower", middle)

        typology = placement_config.typology.upper()

        if typology in ("AUTO", "MIXED"):
            all_pref_are_towers = False
            user_has_pref = bool(placement_config.preferred_section_ids)
            if user_has_pref:
                pref_types = [self.library.get_by_id(sid) for sid in placement_config.preferred_section_ids]
                pref_types = [s for s in pref_types if s is not None]
                if pref_types and all(s.category.upper() == "TOWER" or (not s.can_act_as("MIDDLE") and not s.can_act_as("CORNER")) for s in pref_types):
                    all_pref_are_towers = True

            if all_pref_are_towers:
                effective_typology = "TOWER"
            else:
                b_len, b_w, _ = get_obb_dimensions(block_poly)
                b_aspect = b_len / max(1.0, b_w)
                b_area = block_poly.area
                if b_area >= 3000.0 and b_w >= 45.0 and b_aspect <= 2.5:
                    effective_typology = "MIXED"
                elif b_aspect >= 2.0 or b_w < 45.0:
                    effective_typology = "LINEAR"
                elif b_area < 1800.0:
                    effective_typology = "TOWER"
                else:
                    effective_typology = "MIXED"
        else:
            effective_typology = typology

        old_block_poly = getattr(self, "_active_block_poly", None)
        self._active_block_poly = block_poly
        try:
            if effective_typology in ("TOWER", "TOWERS", "POINT"):
                tower_sec = sections.get("tower", middle)
                t_floors = placement_config.target_floors or tower_sec.default_floors
                if max_floors_from_h is not None:
                    t_floors = min(t_floors, max_floors_from_h)
                t_floors = self._clamp_floors(tower_sec, t_floors)
                b_res = self._generate_tower_layout(
                    block_poly, primary_angle, tower_sec, t_floors, placement_config
                )
            elif effective_typology in ("LINEAR", "SECTIONAL"):
                b_res = self._generate_linear(
                    block_poly, primary_angle, middle, end, floors, placement_config
                )
            elif effective_typology == "U_SHAPE":
                b_res = self._generate_u_shape_layout(
                    block_poly, primary_angle, middle, corner, end, floors, placement_config
                )
                if not b_res:
                    b_res = self._generate_l_shape_layout(
                        block_poly, primary_angle, middle, corner, end, floors, placement_config
                    )
                if not b_res:
                    b_res = self._generate_linear(
                        block_poly, primary_angle, middle, end, floors, placement_config
                    )
            elif effective_typology == "L_SHAPE":
                b_res = self._generate_l_shape_layout(
                    block_poly, primary_angle, middle, corner, end, floors, placement_config
                )
            elif effective_typology in ("PERIMETER", "URBAN_BLOCK", "COURTYARD"):
                from src.core.perimeter_placement import PerimeterPlacementEngine
                engine = PerimeterPlacementEngine(self.site, self.library, self.config)
                b_res = engine.generate(
                    block_poly,
                    primary_angle,
                    self._middle_pool,
                    self._corner_pool,
                    self._end_pool,
                    floors,
                    placement_config,
                )
                if not b_res:
                    b_res = self._generate_u_shape_layout(
                        block_poly, primary_angle, middle, corner, end, floors, placement_config
                    )
            elif effective_typology in ("STREET_FRONT", "EDGE_FOLLOWING"):
                b_res = self._generate_street_front_layout(
                    block_poly,
                    middle,
                    end,
                    floors,
                    placement_config,
                    corner=corner,
                    existing_buildings=existing_buildings,
                )
            else:  # MIXED
                b_res = self._generate_mixed_layout(
                    block_poly, primary_angle, middle, corner, end, floors, placement_config
                )
                if not b_res:
                    b_res = self._generate_linear(
                        block_poly, primary_angle, middle, end, floors, placement_config
                    )
            return b_res
        finally:
            self._active_block_poly = old_block_poly

    def _enforce_normative_limits(
        self,
        buildings: list[Building],
        placement_config: PlacementConfig,
    ) -> list[Building]:
        """Строго скорректировать застройку под предельные нормативы BCR, FAR и Height."""
        site_area = self.site.area if self.site else 0.0
        return enforce_normative_limits(
            buildings=buildings,
            placement_config=placement_config,
            site_area=site_area,
            config=self.config,
            library=self.library,
            max_floors_from_h=self._max_floors_from_h,
        )

    def _apply_morphology_pipeline(
        self,
        buildings: list[Building],
        placement_config: PlacementConfig,
    ) -> list[Building]:
        """Безопасный адаптер применения градостроительной морфологии ДОМ.РФ.

        Если dom_rf_preset не задан и флаги выключены, возвращает исходные здания
        без каких-либо изменений (100% обратная совместимость).
        """
        dom_rf_preset = getattr(placement_config, "dom_rf_preset", None)
        has_flags = (
            getattr(placement_config, "enforce_street_wall", False)
            or getattr(placement_config, "enforce_facade_limits", False)
            or getattr(placement_config, "enforce_skyline", False)
        )
        if getattr(placement_config, "urban_courtyard", False):
            return buildings
        if not dom_rf_preset and not has_flags:
            return buildings

        try:
            from src.standards.dom_rf import get_dom_rf_model
            from src.morphology.facade_splitter import enforce_facade_length_limit, apply_facade_staggering
            from src.morphology.skyline import apply_skyline_hierarchy, enforce_courtyard_dh_ratio
            from src.morphology.street_wall import orient_courtyard_inward

            cfg = get_dom_rf_model(dom_rf_preset)
            max_facade_len = cfg.max_facade_length_m
            gap_m = cfg.pedestrian_gap_width_m

            res = list(buildings)

            # 1. Лимит длины фасадов
            if dom_rf_preset or getattr(placement_config, "enforce_facade_limits", False):
                split_b: list[Building] = []
                for b in res:
                    splitted = enforce_facade_length_limit(b, max_length_m=max_facade_len, gap_m=gap_m)
                    for sb in splitted:
                        staggered = apply_facade_staggering(sb, offset_m=1.5)
                        cand = (
                            staggered
                            if (self._fits_in_buildable(staggered) and self._check_constraints(staggered, split_b, placement_config))
                            else sb
                        )
                        if self._fits_in_buildable(cand) and self._check_constraints(cand, split_b, placement_config):
                            split_b.append(cand)
                        else:
                            nudged = None
                            ang_r = math.radians(sb.sections[0].angle)
                            for nudge_d in (-2.0, -4.0, -6.0, -8.0, -12.0, 2.0, 4.0, 6.0, 8.0, 12.0):
                                n_secs = [
                                    PlacedSection(
                                        section_type=s.section_type,
                                        x=round(s.x + math.cos(ang_r) * nudge_d, 4),
                                        y=round(s.y + math.sin(ang_r) * nudge_d, 4),
                                        angle=s.angle,
                                        floors=s.floors,
                                        is_flipped=s.is_flipped,
                                        floor_height=s.floor_height,
                                        ground_floor_height=s.ground_floor_height,
                                    )
                                    for s in sb.sections
                                ]
                                cand_nudge = Building(sections=n_secs, typology=sb.typology)
                                if self._fits_in_buildable(cand_nudge) and self._check_constraints(cand_nudge, split_b, placement_config):
                                    nudged = cand_nudge
                                    break
                            if nudged:
                                split_b.append(nudged)
                            elif len(sb.sections) > 1:
                                cand_sub = Building(sections=sb.sections[:-1], typology=sb.typology)
                                if self._fits_in_buildable(cand_sub) and self._check_constraints(cand_sub, split_b, placement_config):
                                    split_b.append(cand_sub)
                            elif self._fits_in_buildable(sb) and self._check_constraints(sb, split_b, placement_config):
                                split_b.append(sb)
                res = split_b

            # 2. Ориентация дворов внутрь приватного пространства квартала
            if self.site.buildable_area and not self.site.buildable_area.is_empty:
                b_poly = self.site.buildable_area
                if hasattr(b_poly, "convex_hull"):
                    b_poly = b_poly.convex_hull
                oriented_b = []
                for b in res:
                    ob = orient_courtyard_inward(b, b_poly)
                    if self._fits_in_buildable(ob) and self._check_constraints(ob, oriented_b, placement_config):
                        oriented_b.append(ob)
                    elif self._fits_in_buildable(b) and self._check_constraints(b, oriented_b, placement_config):
                        oriented_b.append(b)
                res = oriented_b

            # 3. Высотный силуэт (правило 80/20) и комфортные пропорции двора (D/H >= 1.2)
            if dom_rf_preset or getattr(placement_config, "enforce_skyline", False):
                res = apply_skyline_hierarchy(res, model_config=cfg)
                res = enforce_courtyard_dh_ratio(
                    res,
                    min_dh_ratio=cfg.min_courtyard_ratio_dh,
                    floor_height=self._current_floor_height,
                )

            # 4. Финальная проверка соблюдения противопожарных и инсоляционных разрывов
            final_safe: list[Building] = []
            for b in res:
                if self._fits_in_buildable(b) and self._check_constraints(b, final_safe, placement_config):
                    final_safe.append(b)

            return self._enforce_normative_limits(final_safe, placement_config)
        except Exception as ex:
            print(f"Предупреждение: ошибка морфологического пайплайна ДОМ.РФ: {ex}")
            return buildings

    def _try_place_with_nudge(
        self,
        create_fn: Any,
        base_x: float,
        base_y: float,
        ux: tuple[float, float],
        uy: tuple[float, float],
        buildings: list[Building],
        placement_config: PlacementConfig,
        nudge_offsets: list[tuple[float, float]] | None = None,
    ) -> Building | None:
        """Попробовать разместить корпус с микросдвигом (nudge), если исходная позиция не проходит."""
        if nudge_offsets is None:
            nudge_offsets = [
                (0.0, 0.0),
                (1.5, 0.0), (-1.5, 0.0), (0.0, 1.5), (0.0, -1.5),
                (3.0, 0.0), (-3.0, 0.0), (0.0, 3.0), (0.0, -3.0),
                (4.5, 0.0), (-4.5, 0.0), (0.0, 4.5), (0.0, -4.5),
                (6.0, 0.0), (-6.0, 0.0), (0.0, 6.0), (0.0, -6.0),
                (8.0, 0.0), (-8.0, 0.0), (0.0, 8.0), (0.0, -8.0),
                (10.0, 0.0), (-10.0, 0.0), (0.0, 10.0), (0.0, -10.0),
                (12.0, 0.0), (-12.0, 0.0), (0.0, 12.0), (0.0, -12.0),
                (15.0, 0.0), (-15.0, 0.0), (0.0, 15.0), (0.0, -15.0),
                (3.0, 3.0), (-3.0, 3.0), (3.0, -3.0), (-3.0, -3.0),
                (4.5, 4.5), (-4.5, 4.5), (4.5, -4.5), (-4.5, -4.5),
                (6.0, 6.0), (-6.0, 6.0), (6.0, -6.0), (-6.0, -6.0),
            ]

        for dx, dy in nudge_offsets:
            tx = base_x + dx * ux[0] + dy * uy[0]
            ty = base_y + dx * ux[1] + dy * uy[1]
            cand = create_fn(tx, ty)
            if cand and self._fits_in_buildable(cand) and self._check_constraints(cand, buildings, placement_config):
                return cand
        return None

    def _clamp_floors(self, sec: SectionType, req_floors: int) -> int:
        """Ограничить этажность секции с учетом ее диапазона и предельной высоты."""
        max_f_h = (
            None
            if (self._max_building_height_m and self._max_building_height_m > 0)
            else self._max_floors_from_h
        )
        return clamp_section_floors(
            sec=sec,
            req_floors=req_floors,
            max_floors_from_h=max_f_h,
            max_building_height_m=self._max_building_height_m,
        )

    def _fits_in_buildable(self, building: Building) -> bool:
        """Проверить, что здание строго помещается в зону допустимой застройки."""
        target = getattr(self, "_active_block_poly", None) or (self.site.buildable_area if self.site else None)
        if target is None:
            return False
        return _fits_in_buildable_fn(building, target)

    @staticmethod
    def get_building_edges_with_normals(building: Building) -> list[dict[str, Any]]:
        """Извлечь наружные ребра здания с внешними нормалями и типами ('FACADE' или 'END')."""
        return get_building_edges_with_normals(building)

    def classify_fire_gap(
        self,
        b1: Building,
        b2: Building,
        gap_end: float = 10.0,
        gap_parallel: float = 18.0,
    ) -> tuple[float, str]:
        """Определить требуемое нормативное противопожарное расстояние между зданиями."""
        return _classify_fire_gap(b1, b2, gap_end=gap_end, gap_parallel=gap_parallel)

    def _check_constraints(
        self,
        new_building: Building,
        existing_buildings: list[Building],
        placement_config: PlacementConfig | None = None,
    ) -> bool:
        """Проверить нормативные противопожарные и инсоляционные расстояния, а также лимит BCR."""
        site_area = self.site.area if self.site else 0.0
        return check_placement_constraints(
            new_building=new_building,
            existing_buildings=existing_buildings,
            placement_config=placement_config,
            site_area=site_area,
            config=self.config,
        )

    def _get_fire_gap(self, floors: int, is_parallel: bool = False) -> float:
        """Минимальный противопожарный разрыв в метрах."""
        p_cfg = getattr(self, "placement_config", None)
        gap_end = (
            getattr(p_cfg, "fire_gap_end_to_end", None)
            if p_cfg is not None
            else None
        ) or self.config.get("fire_gap_end_to_end", 10.0)
        gap_parallel = (
            getattr(p_cfg, "fire_gap_parallel", None)
            if p_cfg is not None
            else None
        ) or self.config.get("fire_gap_parallel", 18.0)
        if is_parallel:
            return float(gap_parallel)
        return float(gap_end)

    def _get_insolation_gap(self, floors: int) -> float:
        """Инсоляционный разрыв в метрах."""
        floor_height = getattr(self, "_current_floor_height", None) or self.config.get("floor_height", 3.0)
        building_height = floors * floor_height
        insol_factor = self.config.get("insolation_factor", 0.5)
        return building_height * insol_factor

    def _compute_row_positions(
        self,
        buildable: Polygon,
        angle: float,
        row_spacing: float,
        section_depth: float = 17.0,
    ) -> list[Any]:
        return compute_row_positions(buildable, angle, row_spacing, section_depth)

    def _filter_sections_by_height(self, sections: Sequence[SectionType]) -> list[SectionType]:
        """Исключить секции, чья минимальная высота при min_floors превышает H_max."""
        max_h = getattr(self, "_max_building_height_m", None)
        if not max_h or float(max_h) <= 0:
            return list(sections)
        return [s for s in sections if is_section_compatible_with_height(s, max_h)]

    def _find_best_section(
        self,
        sections: list[SectionType],
        target_floors: int | None,
        role: str = "MIDDLE",
        facade_angle: float | None = None,
    ) -> SectionType | None:
        """Подобрать наилучшую секцию с учетом диапазона этажей, роли и ориентации фасада."""
        sections = self._filter_sections_by_height(sections)
        if not sections:
            return None

        ceiling_f = getattr(self, "_max_floors_from_h", None)
        if target_floors is not None:
            ceiling_f = min(ceiling_f, target_floors) if ceiling_f is not None else target_floors

        if ceiling_f is not None:
            viable = [s for s in sections if s.min_floors <= ceiling_f]
            if viable:
                sections = viable

        if target_floors is None:
            return sections[0]

        is_near_horizontal = False
        if facade_angle is not None:
            is_near_horizontal = angle_to_horizontal(facade_angle) < MIN_MERIDIAN_INSOLATION_ANGLE_DEG

        if is_near_horizontal:
            lat_sections = [
                s for s in sections
                if (getattr(s, "is_latitudinal", False) or getattr(s, "is_universal", False) or not getattr(s, "is_meridian", False))
            ]
            if not lat_sections:
                lat_sections = [
                    s for s in self._filter_sections_by_height(self.library.get_all())
                    if (getattr(s, "is_latitudinal", False) or getattr(s, "is_universal", False) or not getattr(s, "is_meridian", False))
                    and s.can_act_as(role)
                ]
            if lat_sections:
                sections = lat_sections

        matching = [s for s in sections if s.min_floors <= target_floors <= s.max_floors]
        pool = matching if matching else sections

        def rank_section(s: SectionType) -> tuple:
            if is_near_horizontal:
                orient_p = 0 if (s.is_latitudinal or s.is_universal or not getattr(s, "is_meridian", False)) else 100
            else:
                orient_p = 0 if s.is_meridian else 1
            role_p = 0 if s.category.upper() == role.upper() else 1
            low_cap_p = max(0, target_floors - s.max_floors)
            fl_diff = abs(s.default_floors - target_floors) if matching else (
                (s.min_floors - target_floors) if target_floors < s.min_floors else (target_floors - s.max_floors)
            )
            return (orient_p, role_p, low_cap_p, fl_diff)

        return min(pool, key=rank_section)

    def _select_sections(
        self, placement_config: PlacementConfig
    ) -> dict[str, Any] | None:
        """Выбрать секции для расстановки с учетом этажности и предпочтений."""
        target_fl = placement_config.target_floors

        if placement_config.preferred_section_ids:
            sections: dict[str, Any] = {}
            pref_middles: list[SectionType] = []
            pref_ends: list[SectionType] = []
            pref_corners: list[SectionType] = []
            pref_towers: list[SectionType] = []

            for sid in placement_config.preferred_section_ids:
                s = self.library.get_by_id(sid)
                if s and is_section_compatible_with_height(s, getattr(self, "_max_building_height_m", None)):
                    if s.can_act_as("MIDDLE"):
                        pref_middles.append(s)
                    if s.can_act_as("END"):
                        pref_ends.append(s)
                    if s.can_act_as("CORNER"):
                        pref_corners.append(s)
                    if s.can_act_as("TOWER"):
                        pref_towers.append(s)

            lib_middles = self._filter_sections_by_height(self.library.get_middle_sections())
            lib_ends = self._filter_sections_by_height(self.library.get_end_sections())
            lib_corners = self._filter_sections_by_height(self.library.get_corner_sections())
            lib_towers = self._filter_sections_by_height(self.library.get_tower_sections())

            if pref_middles:
                sections["middle"] = self._find_best_section(pref_middles, target_fl, role="MIDDLE")
                sections["middle_pool"] = pref_middles
            elif lib_middles:
                sections["middle"] = self._find_best_section(lib_middles, target_fl, role="MIDDLE")
                sections["middle_pool"] = lib_middles

            if pref_ends:
                sections["end"] = self._find_best_section(pref_ends, target_fl, role="END")
                sections["end_pool"] = pref_ends
            else:
                best_end = self._find_best_section(lib_ends, target_fl, role="END")
                sections["end"] = best_end if best_end else sections.get("middle")
                sections["end_pool"] = lib_ends if lib_ends else ([sections["end"]] if sections.get("end") else [])

            if pref_corners:
                sections["corner"] = self._find_best_section(pref_corners, target_fl, role="CORNER")
                sections["corner_pool"] = pref_corners
            else:
                best_cor = self._find_best_section(lib_corners, target_fl, role="CORNER")
                sections["corner"] = best_cor if best_cor else sections.get("middle")
                sections["corner_pool"] = lib_corners if lib_corners else ([sections["corner"]] if sections.get("corner") else [])

            if pref_towers:
                sections["tower"] = self._find_best_section(pref_towers, target_fl, role="TOWER")
                sections["tower_pool"] = pref_towers
            else:
                best_tower = self._find_best_section(lib_towers, target_fl, role="TOWER") if lib_towers else None
                sections["tower"] = best_tower if best_tower else sections.get("middle")
                sections["tower_pool"] = lib_towers

            return sections if ("middle" in sections or "tower" in sections) else None

        middles = self._filter_sections_by_height(self.library.get_middle_sections())
        ends = self._filter_sections_by_height(self.library.get_end_sections())
        corners = self._filter_sections_by_height(self.library.get_corner_sections())
        towers = self._filter_sections_by_height(self.library.get_tower_sections())

        floor_ceiling = None
        if target_fl is not None:
            floor_ceiling = target_fl
        if getattr(self, "_max_floors_from_h", None) is not None:
            floor_ceiling = min(floor_ceiling or 999, self._max_floors_from_h)

        if floor_ceiling is not None:
            viable_m = [s for s in middles if s.min_floors <= floor_ceiling]
            if viable_m:
                middles = viable_m
            viable_e = [s for s in ends if s.min_floors <= floor_ceiling]
            if viable_e:
                ends = viable_e
            viable_c = [s for s in corners if s.min_floors <= floor_ceiling]
            if viable_c:
                corners = viable_c
            viable_t = [s for s in towers if s.min_floors <= floor_ceiling]
            if viable_t:
                towers = viable_t
            elif getattr(self, "_max_building_height_m", None):
                towers = []

        if not middles and not towers:
            return None

        best_middle = self._find_best_section(middles, target_fl, role="MIDDLE") if middles else (towers[0] if towers else None)
        best_end = self._find_best_section(ends, target_fl, role="END") if ends else best_middle
        best_corner = self._find_best_section(corners, target_fl, role="CORNER") if corners else best_middle
        best_tower = self._find_best_section(towers, target_fl, role="TOWER") if towers else best_middle

        def _prioritize(lead_sec, pool_secs):
            if not lead_sec or not pool_secs:
                return pool_secs
            return [lead_sec] + [s for s in pool_secs if s.id != lead_sec.id]

        result: dict[str, Any] = {
            "middle": best_middle,
            "end": best_end if best_end else best_middle,
            "corner": best_corner if best_corner else best_middle,
            "tower": best_tower if best_tower else best_middle,
            "middle_pool": _prioritize(best_middle, middles),
            "end_pool": _prioritize(best_end, ends),
            "corner_pool": _prioritize(best_corner, corners),
            "tower_pool": _prioritize(best_tower, towers),
        }
        return result

    # ─────────────────────────────────────────────────────────────────
    # Делегирование в модули планировочных типологий
    # ─────────────────────────────────────────────────────────────────

    def _build_linear_local(
        self,
        middle: SectionType,
        end: SectionType,
        floors: int,
        num_middle: int | list[SectionType],
        cascade_floors: bool = False,
        min_wing_floors: int = 8,
        facade_angle: float | None = None,
    ) -> list[PlacedSection]:
        return build_linear_local(
            self, middle, end, floors, num_middle, cascade_floors, min_wing_floors, facade_angle
        )

    def _find_middle_packing(
        self,
        avail_width: float,
        candidate_sections: list[SectionType],
        max_middle_secs: int,
        target_floors: int | None = None,
        preferred_lead: SectionType | None = None,
        facade_angle: float | None = None,
    ) -> list[SectionType]:
        return find_middle_packing(
            self, avail_width, candidate_sections, max_middle_secs, target_floors, preferred_lead, facade_angle
        )

    def _create_single_linear(
        self,
        center_line: Any,
        middle: SectionType,
        end: SectionType,
        floors: int,
        angle: float,
        placement_config: PlacementConfig,
        preferred_lead: SectionType | None = None,
    ) -> Building | None:
        return create_single_linear(
            self, center_line, middle, end, floors, angle, placement_config, preferred_lead
        )

    def _create_linears_on_line(
        self,
        center_line: Any,
        middle: SectionType,
        end: SectionType,
        floors: int,
        angle: float,
        placement_config: PlacementConfig,
        line_index: int = 0,
    ) -> list[Building]:
        return create_linears_on_line(
            self, center_line, middle, end, floors, angle, placement_config, line_index
        )

    def _generate_linear(
        self,
        buildable: Polygon,
        angle: float,
        middle: SectionType,
        end: SectionType,
        floors: int,
        placement_config: PlacementConfig,
    ) -> list[Building]:
        return generate_linear(
            self, buildable, angle, middle, end, floors, placement_config
        )

    def _build_u_shape_local(
        self,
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
        return build_u_shape_local(
            self, middle, corner, end, floors, num_back, num_wing_left, num_wing_right,
            cascade_floors, min_wing_floors, building_angle
        )

    def _build_l_shape_local(
        self,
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
        return build_l_shape_local(
            self, middle, corner, end, floors, num_mid_x, num_mid_y,
            cascade_floors, min_wing_floors, building_angle
        )

    def _transform_sections(
        self,
        local_sections: list[PlacedSection],
        pos_x: float,
        pos_y: float,
        angle_deg: float,
    ) -> list[PlacedSection]:
        return transform_sections(
            local_sections, pos_x, pos_y, angle_deg,
            self._current_floor_height, self._current_ground_floor_height
        )

    def _create_u_building(
        self,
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
        return create_u_building(
            self, cx, cy, angle, middle, corner, end, floors, num_back,
            num_wing_left, num_wing_right, cascade_floors, min_wing_floors
        )

    def _create_l_building(
        self,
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
        return create_l_building(
            self, cx, cy, angle, middle, corner, end, floors,
            num_mid_x, num_mid_y, cascade_floors, min_wing_floors
        )

    def _get_solar_courtyard_angle(
        self, placement_config: PlacementConfig, primary_angle: float
    ) -> float:
        return get_solar_courtyard_angle(placement_config, primary_angle)

    def _generate_u_shape_layout(
        self,
        buildable: Polygon,
        angle: float,
        middle: SectionType,
        corner: SectionType,
        end: SectionType,
        floors: int,
        placement_config: PlacementConfig,
    ) -> list[Building]:
        return generate_u_shape_layout(
            self, buildable, angle, middle, corner, end, floors, placement_config
        )

    def _generate_l_shape_layout(
        self,
        buildable: Polygon,
        angle: float,
        middle: SectionType,
        corner: SectionType,
        end: SectionType,
        floors: int,
        placement_config: PlacementConfig,
    ) -> list[Building]:
        return generate_l_shape_layout(
            self, buildable, angle, middle, corner, end, floors, placement_config
        )

    def _create_single_tower(
        self,
        x: float,
        y: float,
        angle: float,
        tower_sec: SectionType,
        floors: int,
    ) -> Building:
        return create_single_tower(
            x, y, angle, tower_sec, floors,
            self._current_floor_height, self._current_ground_floor_height,
            clamp_floors_fn=self._clamp_floors,
        )

    def _generate_tower_layout(
        self,
        buildable: Polygon,
        angle: float,
        tower_sec: SectionType,
        floors: int,
        placement_config: PlacementConfig,
    ) -> list[Building]:
        return generate_tower_layout(
            self, buildable, angle, tower_sec, floors, placement_config
        )

    def _fill_remaining_space(
        self,
        buildable: Polygon,
        buildings: list[Building],
        angle: float,
        middle: SectionType,
        end: SectionType,
        floors: int,
        placement_config: PlacementConfig,
        corner: SectionType | None = None,
    ) -> None:
        fill_remaining_space(
            self, buildable, buildings, angle, middle, end, floors, placement_config, corner=corner
        )

    def _generate_mixed_layout(
        self,
        buildable: Polygon,
        angle: float,
        middle: SectionType,
        corner: SectionType,
        end: SectionType,
        floors: int,
        placement_config: PlacementConfig,
    ) -> list[Building]:
        return generate_mixed_layout(
            self, buildable, angle, middle, corner, end, floors, placement_config
        )

    def _generate_street_front_layout(
        self,
        buildable: Polygon | MultiPolygon,
        middle: SectionType,
        end: SectionType,
        floors: int,
        placement_config: PlacementConfig,
        corner: SectionType | None = None,
        existing_buildings: list[Building] | None = None,
    ) -> list[Building]:
        return generate_street_front_layout(
            self,
            buildable,
            middle,
            end,
            floors,
            placement_config,
            corner=corner,
            existing_buildings=existing_buildings,
        )
