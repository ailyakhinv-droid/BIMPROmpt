"""Конфигурация и результаты работы подсистемы посадки зданий."""

from __future__ import annotations

from dataclasses import dataclass, field
from src.models.building import Building


@dataclass
class PlacementResult:
    """Результат расстановки зданий на участке."""

    buildings: list[Building] = field(default_factory=list)
    site_area: float = 0.0
    footprint_area: float = 0.0
    bcr: float = 0.0
    gfa: float = 0.0
    far: float = 0.0

    def __iter__(self):
        return iter(self.buildings)

    def __len__(self):
        return len(self.buildings)

    def __getitem__(self, idx):
        return self.buildings[idx]


# Свойства-алиасы для Building для совместимости с API анализа и тестов
if not hasattr(Building, "footprint_area"):
    Building.footprint_area = property(lambda self: self.total_building_area if self.sections else 0.0)
if not hasattr(Building, "gfa"):
    Building.gfa = property(lambda self: self.total_gfa if self.sections else 0.0)


@dataclass
class PlacementConfig:
    """Параметры для алгоритма расстановки.

    Attributes:
        target_floors: Целевая этажность (None = default из секции).
        placement_angle: Угол размещения в градусах (None = авто по длинной оси).
        preferred_section_ids: Список предпочтительных ID секций.
        min_sections_per_building: Мин. кол-во секций в здании.
        max_sections_per_building: Макс. кол-во секций в здании.
        typology: Типология застройки ("AUTO", "TOWER", "U_SHAPE", "L_SHAPE", "LINEAR").
        courtyard_orientation: Раскрытие дворов ("SOUTH", "NORTH", "EAST", "WEST", "AUTO").
        variable_insolation: Переменный шаг инсоляции (уменьшенный разрыв с торцов).
        cascade_floors: Каскадное понижение этажности к югу (дворам).
        asymmetric_wings: Асимметричная длина крыльев (живой силуэт, раскрытие к свету).
        min_wing_floors: Минимальная этажность южных торцов/крыльев.
        allow_towers_in_mixed: Разрешить башни-акценты на свободных пятнах в AUTO/смешанном режиме.
    """

    target_floors: int | None = None
    placement_angle: float | None = None
    preferred_section_ids: list[str] | None = None
    min_sections_per_building: int = 2
    max_sections_per_building: int = 14
    typology: str = "AUTO"
    courtyard_orientation: str = "SOUTH"
    variable_insolation: bool = True
    cascade_floors: bool = True
    asymmetric_wings: bool = True
    min_wing_floors: int = 8
    floor_height: float = 3.0
    ground_floor_height: float | None = None
    max_building_height_m: float | None = None
    allow_towers_in_mixed: bool = True
    urban_block_size: float = 100.0
    internal_road_width: float = 18.0
    perimeter_layout_style: str = "U_SHAPE"
    max_bcr: float | None = None
    max_far: float | None = None
    fire_gap_end_to_end: float = 10.0
    fire_gap_parallel: float = 18.0
    only_ground_parking: bool = False
    dom_rf_preset: str | None = None
    enforce_street_wall: bool = False
    enforce_facade_limits: bool = False
    enforce_skyline: bool = False
    car_free_courtyard: bool = True
    urban_courtyard: bool = False
    courtyard_style: str = "U_DEFAULT"
    courtyard_base_floors_min: int | None = None
    courtyard_base_floors_max: int | None = None
    courtyard_dominant_floors: int | None = None
