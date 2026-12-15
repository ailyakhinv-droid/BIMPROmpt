"""Модель типовой секции жилого дома.

Содержит класс SectionType, описывающий геометрические
и планировочные параметры секции здания.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import re

from shapely.affinity import rotate, scale, translate
from shapely.geometry import Polygon, box


_LAT_TO_CYR_PREFIX = {
    "SH": "Ш",
    "YU": "Ю",
    "M": "М",
    "C": "С",
    "B": "Б",
}


@lru_cache(maxsize=1)
def _discover_bim_section_codes() -> frozenset[str]:
    """Определить коды секций, для которых в bim-viewer/sections присутствуют IFC-файлы."""
    codes: set[str] = set()
    sections_dir = Path(__file__).resolve().parent.parent.parent / "dashboard_studio" / "bim-viewer" / "sections"
    if not sections_dir.exists():
        return frozenset()

    for sub in sections_dir.iterdir():
        if not sub.is_dir():
            continue
        ifc_dir = sub / "ifc"
        has_ifc = ifc_dir.is_dir() and any(ifc_dir.glob("*.ifc"))
        if not has_ifc:
            continue

        tep_path = sub / "tep.json"
        if tep_path.is_file():
            try:
                tep_data = json.loads(tep_path.read_text(encoding="utf-8"))
                raw_code = str(tep_data.get("section_code") or "").strip().upper()
                if raw_code:
                    codes.add(raw_code.split("-")[0])
            except Exception:
                pass

        folder_base = sub.name.strip().upper().split("-")[0]
        if folder_base:
            codes.add(folder_base)
            for lat, cyr in _LAT_TO_CYR_PREFIX.items():
                if folder_base.startswith(lat):
                    codes.add(cyr + folder_base[len(lat):])
                    break

    return frozenset(codes)


@dataclass
class SectionType:
    """Тип секции жилого дома.

    Attributes:
        id: Уникальный идентификатор типа секции.
        name: Наименование секции на русском языке.
        category: Категория секции (MIDDLE, CORNER, END).
        width: Ширина секции в метрах (по фасаду).
        depth: Глубина секции в метрах (перпендикулярно фасаду).
        width_small: Малая ширина секции в метрах (для Г-образных угловых секций).
        depth_small: Малая глубина секции в метрах (для Г-образных угловых секций).
        min_floors: Минимальное количество этажей.
        max_floors: Максимальное количество этажей.
        default_floors: Количество этажей по умолчанию.
        floor_area: Общая площадь этажа в м².
        apartments_per_floor: Количество квартир на этаже по типам.
        apt_areas: Площади квартир по типам в м².
        has_commercial_ground: Наличие коммерческого первого этажа.
        parking_per_apt: Количество машиномест на квартиру.
    """

    id: str
    name: str
    category: str
    width: float
    depth: float
    min_floors: int
    max_floors: int
    default_floors: int
    floor_area: float
    width_small: float | None = None
    depth_small: float | None = None
    apartments_per_floor: dict[str, int] = field(default_factory=dict)
    apt_areas: dict[str, float] = field(default_factory=dict)
    has_commercial_ground: bool = False
    parking_per_apt: float = 0.5
    elevators: int = 1
    section_code: str = ""
    living_area_per_floor: float = 0.0
    commercial_area_ground: float = 0.0
    floor_height: float = 3.15
    ground_floor_height: float = 4.20
    has_bim: bool | None = None

    @classmethod
    def from_json(cls, filepath: str | Path) -> SectionType:
        """Загрузить тип секции из JSON-файла."""
        path = Path(filepath)
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        
        # Фильтруем только поля, присутствующие в dataclass
        import dataclasses
        valid_fields = {f.name for f in dataclasses.fields(cls)}
        filtered_data = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered_data)

    @property
    def min_height_m(self) -> float:
        """Минимальная высота секции в метрах при min_floors."""
        # ponytail: строгий расчет высоты по паспорту секции — upgrade path: учет парапетов и надстроек
        if self.min_floors <= 0:
            return 0.0
        if self.has_commercial_ground and self.min_floors > 1:
            gh = self.ground_floor_height if self.ground_floor_height > 0 else self.floor_height
            return round(gh + (self.min_floors - 1) * self.floor_height, 2)
        return round(self.min_floors * self.floor_height, 2)

    @property
    def max_height_m(self) -> float:
        """Максимальная высота секции в метрах при max_floors."""
        if self.max_floors <= 0:
            return 0.0
        if self.has_commercial_ground and self.max_floors > 1:
            gh = self.ground_floor_height if self.ground_floor_height > 0 else self.floor_height
            return round(gh + (self.max_floors - 1) * self.floor_height, 2)
        return round(self.max_floors * self.floor_height, 2)

    @property
    def residential_area_per_floor(self) -> float:
        """Жилая площадь на одном этаже в м².

        Вычисляется как сумма произведений площади квартиры
        на количество квартир данного типа на этаже.
        """
        total = 0.0
        for apt_type, count in self.apartments_per_floor.items():
            area = self.apt_areas.get(apt_type, 0.0)
            total += area * count
        return total

    @property
    def is_meridian(self) -> bool:
        """Является ли секция меридиональной.

        Меридиональные секции имеют двухстороннюю ориентацию квартир (восток-запад)
        и по нормам инсоляции (СанПиН 1.2.3685-21, СП 42.13330) не могут размещаться
        строго горизонтально (восток-запад). Угол их продольной оси к горизонтали
        должен составлять не менее 25-30°, чтобы обеспечить инсоляцию северного фасада
        не менее 1.5-2 ч.
        """
        name_l = (self.name or "").lower()
        code_l = (self.section_code or "").lower()
        id_l = (self.id or "").lower()
        return "меридиан" in name_l or "meridian" in name_l or code_l.startswith("м") or id_l.startswith("mid_m")

    @property
    def is_latitudinal(self) -> bool:
        """Является ли секция широтной (ориентация восток-запад допустима)."""
        name_l = (self.name or "").lower()
        code_l = (self.section_code or "").lower()
        id_l = (self.id or "").lower()
        return "широтн" in name_l or "latitud" in name_l or code_l.startswith("ш") or id_l.startswith("end_sh")

    @property
    def is_universal(self) -> bool:
        """Ш-секции универсальны: могут использоваться как рядовые, торцевые и точечные башни."""
        cat_u = (self.category or "").upper()
        return cat_u == "UNIVERSAL" or self.is_latitudinal

    def can_act_as(self, role: str) -> bool:
        """Проверить, может ли секция выполнять роль (MIDDLE, END, TOWER, CORNER)."""
        role_u = role.upper()
        cat_u = (self.category or "").upper()
        if cat_u == role_u:
            return True
        # ponytail: Ш-секции универсальны (встают как рядовые и торцевые, но не как угловые и не подменяют башни)
        # upgrade path: добавить явное поле roles: list[str] в JSON при расширении библиотеки
        if self.is_universal and role_u in ("MIDDLE", "END", "TOWER"):
            return True
        return False

    @property
    def total_apts_per_floor(self) -> int:
        """Общее количество квартир на одном этаже."""
        return sum(self.apartments_per_floor.values())

    @property
    def has_bim_model(self) -> bool:
        """Есть ли у секции привязанная BIM/IFC-модель."""
        if self.has_bim is not None:
            return bool(self.has_bim)
        bim_codes = _discover_bim_section_codes()
        code = (self.section_code or "").strip().upper()
        if code and code in bim_codes:
            return True
        name_u = (self.name or "").upper()
        id_u = (self.id or "").upper()
        for bc in bim_codes:
            if re.search(rf"(?<![A-ZА-ЯЁ0-9]){re.escape(bc)}(?![A-ZА-ЯЁ0-9])", name_u):
                return True
            if bc == "Ш1" and ("SH1" in id_u or "Ш1" in id_u):
                return True
        return False

    def create_footprint(
        self,
        x: float,
        y: float,
        angle: float = 0.0,
        is_flipped: bool = False,
    ) -> Polygon:
        """Создать полигон пятна застройки секции.

        Для угловых секций (CORNER) с заданными малыми габаритами создаёт
        Г-образный контур с вырезом со стороны внутреннего двора.
        Для остальных секций создаёт прямоугольник.

        Args:
            x: Координата X центра секции.
            y: Координата Y центра секции.
            angle: Угол поворота в градусах (против часовой стрелки).
            is_flipped: Отразить ли секцию зеркально по горизонтали (для правого угла скобы).

        Returns:
            Полигон пятна застройки.
        """
        hw = self.width / 2.0
        hd = self.depth / 2.0

        if self.category == "CORNER":
            # Для угловых Г-образных секций толщина обоих примыкающих крыльев должна соответствовать
            # глубине типовых рядовых секций (17.0 м), чтобы наружные и дворовые фасады
            # формировали непрерывные гладкие плоскости без выступов и разрывов.
            ws = self.width_small if (self.width_small and self.width_small >= 16.0) else 17.0
            ds = self.depth_small if (self.depth_small and self.depth_small >= 16.0) else 17.0
            footprint = Polygon([
                (-hw, hd),
                (hw, hd),
                (hw, hd - ds),
                (-hw + ws, hd - ds),
                (-hw + ws, -hd),
                (-hw, -hd),
                (-hw, hd),
            ])
            if is_flipped:
                footprint = scale(footprint, xfact=-1.0, yfact=1.0, origin=(0, 0))
        else:
            footprint = box(-hw, -hd, hw, hd)

        # Поворачиваем вокруг центра
        if angle != 0.0:
            footprint = rotate(footprint, angle, origin=(0, 0), use_radians=False)

        # Перемещаем в заданную позицию
        footprint = translate(footprint, xoff=x, yoff=y)

        # ponytail: нормализация координат вершин (0.1 мм) для идеальной стыковки в GEOS/Shapely без float-артефактов
        footprint = Polygon([(round(px, 4), round(py, 4)) for px, py in footprint.exterior.coords])

        return footprint

    def __repr__(self) -> str:
        """Строковое представление типа секции."""
        return (
            f"SectionType(id='{self.id}', name='{self.name}', "
            f"category='{self.category}', {self.width}×{self.depth} м, "
            f"{self.default_floors} эт.)"
        )
