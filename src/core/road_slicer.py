"""Модуль нарезки участка улично-дорожной сетью (Street-Driven Subdivision).

Позволяет автоматически или интерактивно нарезать территорию на отдельные урбан-блоки (кварталы)
по линиям дорог заданной ширины с гарантированным отступом застройки (road_setback)
и сохранением геометрической корректности (Shapely).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Sequence

from shapely.geometry import (
    LineString,
    MultiLineString,
    MultiPolygon,
    Point,
    Polygon,
    box,
    mapping,
)
from shapely.ops import unary_union

from src.core.road_graph import (
    DEFAULT_CATEGORY_PARAMS,
    ALLOWED_JUNCTIONS,
    ENTRY_ALLOWED_INTERNAL_EDGES,
    Edge,
    Node,
    RoadGraph,
)


ROAD_CATEGORIES: dict[str, dict[str, Any]] = {
    "arterial": {
        "name": "Магистральная улица районного значения",
        "category": "arterial",
        "default_width": 22.0,
        "default_setback": 6.0,
        "lanes": "2+2 полосы (СП 42.13330)",
        "color": "#1e293b",
    },
    "district": {
        "name": "Внутриквартальная улица",
        "category": "district",
        "default_width": 15.0,
        "default_setback": 4.0,
        "lanes": "1+1 полоса (СП 42.13330)",
        "color": "#334155",
    },
    "local": {
        "name": "Местный / пожарный проезд",
        "category": "local",
        "default_width": 8.0,
        "default_setback": 3.0,
        "lanes": "Двухполосный проезд (СП 4.13130)",
        "color": "#475569",
    },
    "custom": {
        "name": "Пользовательская улица",
        "category": "custom",
        "default_width": 16.0,
        "default_setback": 4.0,
        "lanes": "Индивидуальная",
        "color": "#334155",
    },
}


@dataclass
class RoadSliceResult:
    """Результат нарезки территории дорожной сетью."""

    sub_blocks: list[Polygon] = field(default_factory=list)
    roads_polygon: Polygon | MultiPolygon | None = None
    buffer_polygon: Polygon | MultiPolygon | None = None
    user_roads_polygon: Polygon | MultiPolygon | None = None
    user_buffer_polygon: Polygon | MultiPolygon | None = None
    centerlines: list[LineString] = field(default_factory=list)
    roads_area_sqm: float = 0.0
    buffer_area_sqm: float = 0.0
    roads_length_m: float = 0.0
    road_setback: float = 4.0
    roads_items: list[dict[str, Any]] = field(default_factory=list)
    roads_geojson: dict[str, Any] = field(default_factory=dict)
    # Новые поля графового слоя (RoadGraph):
    road_graph: RoadGraph | None = None
    block_fronts: dict[int, list[Edge]] = field(default_factory=dict)
    validation_report: dict[str, Any] = field(default_factory=dict)


class RoadSlicer:
    """Движок моделирования улично-дорожной сети и нарезки участка."""

    DEFAULT_ROAD_WIDTH = 8.0
    DEFAULT_SETBACK = 3.0  # СП 42.13330 / СП 4.13130 (3 м для внутриквартальных дорог)
    DEFAULT_FILLET_RADIUS = 8.0  # СП 42.13330 п. 11.14: радиус закругления на перекрестках (5-12 м)
    MIN_BLOCK_AREA = 800.0  # Минимальная площадь жизнеспособного квартала в м²

    @classmethod
    def _apply_fillet(
        cls,
        geom: Polygon | MultiPolygon | None,
        radius: float,
    ) -> Polygon | MultiPolygon | None:
        """Скругление внутренних вогнутых углов перекрестков и примыканий (СП 42.13330 п. 11.14).
        
        Выполняет морфологическое замыкание (closing): буферизация на +R с круглым стилем сопряжений,
        затем сжатие на -R. Все перекрестки получают нормативные сопряжения радиуса R,
        а прямые внешние участки межи остаются строгими и недеформированными.
        """
        if geom is None or geom.is_empty or radius <= 0.1:
            return geom
        try:
            buffered = geom.buffer(radius, quad_segs=16, join_style="round").buffer(-radius, quad_segs=16, join_style="round")
            if not buffered.is_empty:
                if isinstance(buffered, (Polygon, MultiPolygon)):
                    return buffered
                if getattr(buffered, "geom_type", "") == "GeometryCollection":
                    polys = [p for p in buffered.geoms if isinstance(p, (Polygon, MultiPolygon)) and not p.is_empty]
                    if polys:
                        u = unary_union(polys)
                        if isinstance(u, (Polygon, MultiPolygon)):
                            return u
        except Exception:
            pass
        return geom

    @classmethod
    def create_preset_centerlines(
        cls,
        boundary: Polygon,
        preset: str = "longitudinal",
        pos_ratio: float = 0.5,
        pos_ratio_x: float = 0.5,
        pos_ratio_y: float = 0.5,
    ) -> list[LineString]:
        """Сгенерировать осевые линии дорог по типовому пресету со смещением.

        Args:
            boundary: Контур участка или допустимой зоны застройки.
            preset: Название пресета:
                - 'none': без дорог
                - 'longitudinal': 1 сквозная продольная дорога (вдоль длинной стороны)
                - 'transverse': 1 сквозная поперечная дорога (вдоль короткой стороны)
                - 'cross_2x2': 2 пересекающиеся дороги (деление на 4 квартала)
            pos_ratio: Общее смещение (0.15 .. 0.85), default 0.5 (центр).
            pos_ratio_x: Смещение по оси X (для поперечной или сетки).
            pos_ratio_y: Смещение по оси Y (для продольной или сетки).
        """
        if not boundary or boundary.is_empty or preset in ("none", "", None):
            return []

        minx, miny, maxx, maxy = boundary.bounds
        width = maxx - minx
        height = maxy - miny
        pad = max(width, height) * 0.15  # Запас выхода линии за пределы для чистого реза

        def _clamp(v: float) -> float:
            return max(0.15, min(0.85, float(v)))

        rx = _clamp(pos_ratio_x if pos_ratio_x != 0.5 else pos_ratio)
        ry = _clamp(pos_ratio_y if pos_ratio_y != 0.5 else pos_ratio)

        cx = minx + width * rx
        cy = miny + height * ry

        lines: list[LineString] = []

        if preset == "longitudinal":
            if width >= height:
                # Длинная сторона вдоль X: горизонтальная дорога на высоте cy
                lines.append(LineString([(minx - pad, cy), (maxx + pad, cy)]))
            else:
                # Длинная сторона вдоль Y: вертикальная дорога на координате cx
                lines.append(LineString([(cx, miny - pad), (cx, maxy + pad)]))

        elif preset == "transverse":
            if width >= height:
                # Поперечная дорога перпендикулярно длинной оси (вертикальный разрез)
                lines.append(LineString([(cx, miny - pad), (cx, maxy + pad)]))
            else:
                # Поперечная дорога (горизонтальный разрез)
                lines.append(LineString([(minx - pad, cy), (maxx + pad, cy)]))

        elif preset in ("cross_2x2", "cross", "grid", "grid_2x2"):
            lines.append(LineString([(minx - pad, cy), (maxx + pad, cy)]))
            lines.append(LineString([(cx, miny - pad), (cx, maxy + pad)]))

        elif preset in ("central_ring", "ring", "ring_loop"):
            rx1 = minx + width * 0.28
            rx2 = minx + width * 0.72
            ry1 = miny + height * 0.28
            ry2 = miny + height * 0.72
            lines.append(LineString([(rx1, ry1), (rx2, ry1), (rx2, ry2), (rx1, ry2), (rx1, ry1)]))
            lines.append(LineString([(minx - pad, cy), (rx1, cy)]))
            lines.append(LineString([(rx2, cy), (maxx + pad, cy)]))
            lines.append(LineString([(cx, miny - pad), (cx, ry1)]))
            lines.append(LineString([(cx, ry2), (cx, maxy + pad)]))

        elif preset in ("perimeter_grid", "grid_perimeter", "grid_3x2"):
            if width >= height:
                lines.append(LineString([(minx + width * 0.35, miny - pad), (minx + width * 0.35, maxy + pad)]))
                lines.append(LineString([(minx + width * 0.65, miny - pad), (minx + width * 0.65, maxy + pad)]))
                lines.append(LineString([(minx - pad, cy), (maxx + pad, cy)]))
            else:
                lines.append(LineString([(minx - pad, miny + height * 0.35), (maxx + pad, miny + height * 0.35)]))
                lines.append(LineString([(minx - pad, miny + height * 0.65), (maxx + pad, miny + height * 0.65)]))
                lines.append(LineString([(cx, miny - pad), (cx, maxy + pad)]))

        return lines

    @classmethod
    def extend_line_to_boundary(
        cls, line: LineString, site_boundary: Polygon
    ) -> LineString:
        """Продлить линию дороги в обе стороны за пределы участка для чистого сквозного разреза."""
        if not site_boundary or site_boundary.is_empty or len(line.coords) < 2 or getattr(line, "is_ring", False) or line.coords[0] == line.coords[-1]:
            return line

        minx, miny, maxx, maxy = site_boundary.bounds
        diag = math.hypot(maxx - minx, maxy - miny) * 1.5
        coords = list(line.coords)

        # 1. Продление начального отрезка назад
        p0, p1 = coords[0], coords[1]
        dx0, dy0 = p0[0] - p1[0], p0[1] - p1[1]
        len0 = math.hypot(dx0, dy0)
        ext_p0 = (p0[0] + (dx0 / len0) * diag, p0[1] + (dy0 / len0) * diag) if len0 > 1e-6 else p0

        # 2. Продление конечного отрезка вперед
        pn_prev, pn = coords[-2], coords[-1]
        dxn, dyn = pn[0] - pn_prev[0], pn[1] - pn_prev[1]
        lenn = math.hypot(dxn, dyn)
        ext_pn = (pn[0] + (dxn / lenn) * diag, pn[1] + (dyn / lenn) * diag) if lenn > 1e-6 else pn

        return LineString([ext_p0] + coords[1:-1] + [ext_pn])

    @classmethod
    def snap_and_extend_boundary_ends(
        cls, line: LineString, site_boundary: Polygon, tolerance: float = 20.0
    ) -> LineString:
        """Продлить только те концы дороги, которые расположены близко к внешней меже участка.
        
        Это гарантирует чистый разрез строительного пятна у внешних въездов/выездов,
        но НЕ простреливает тупики, Т-образные узлы и 3-сторонние перекрестки внутри участка.
        """
        if not site_boundary or site_boundary.is_empty or len(line.coords) < 2:
            return line

        coords = list(line.coords)
        exterior = site_boundary.exterior if hasattr(site_boundary, "exterior") else site_boundary.boundary
        ext_out = 20.0

        # Проверка начала (p0)
        p0 = Point(coords[0])
        ext_p0 = coords[0]
        if exterior.distance(p0) <= tolerance:
            dx0 = coords[0][0] - coords[1][0]
            dy0 = coords[0][1] - coords[1][1]
            l0 = math.hypot(dx0, dy0)
            if l0 > 1e-4:
                ext_p0 = (coords[0][0] + (dx0 / l0) * ext_out, coords[0][1] + (dy0 / l0) * ext_out)

        # Проверка конца (pn)
        pn = Point(coords[-1])
        ext_pn = coords[-1]
        if exterior.distance(pn) <= tolerance:
            dxn = coords[-1][0] - coords[-2][0]
            dyn = coords[-1][1] - coords[-2][1]
            ln = math.hypot(dxn, dyn)
            if ln > 1e-4:
                ext_pn = (coords[-1][0] + (dxn / ln) * ext_out, coords[-1][1] + (dyn / ln) * ext_out)

        return LineString([ext_p0] + coords[1:-1] + [ext_pn])

    @classmethod
    def slice_buildable_area(
        cls,
        buildable_area: Polygon | MultiPolygon,
        site_boundary: Polygon,
        road_lines: Sequence[LineString | list[tuple[float, float]] | dict[str, Any]] | None = None,
        preset: str = "none",
        road_width: float = DEFAULT_ROAD_WIDTH,
        road_setback: float = DEFAULT_SETBACK,
        pos_ratio: float = 0.5,
        pos_ratio_x: float = 0.5,
        pos_ratio_y: float = 0.5,
        min_block_area: float = MIN_BLOCK_AREA,
        extend_to_boundary: bool | None = None,
        fillet_radius: float = DEFAULT_FILLET_RADIUS,
    ) -> RoadSliceResult:
        """Разрезать зону застройки дорожной сетью на урбан-блоки с отступом застройки.

        Args:
            buildable_area: Исходная зона допустимой застройки.
            site_boundary: Внешняя граница земельного участка.
            road_lines: Список пользовательских линий дорог (координаты или LineString).
            preset: Типовой пресет (если road_lines не задан).
            road_width: Ширина проезжей части/полосы отвода дороги в метрах.
            road_setback: Гарантированный отступ зданий от дороги в метрах (СП 42.13330).
            pos_ratio: Положение оси дороги относительно участка (0.15 .. 0.85).
            pos_ratio_x: Положение по оси X (для сетки и поперечных дорог).
            pos_ratio_y: Положение по оси Y (для сетки и продольных дорог).
            min_block_area: Минимальный порог площади для образования квартала.
            extend_to_boundary: Продлевать ли дороги сквозь весь участок. По умолчанию:
                False для пользовательских дорог (уважает тупики, Т-образные примыкания и перекрестки 3-х дорог),
                True для стандартных пресетов (сквозная сетка).

        Returns:
            RoadSliceResult с суб-кварталами, геометрией асфальта, буферной зоны и метриками.
        """
        is_custom = bool(road_lines)
        if extend_to_boundary is None:
            should_extend = False if (is_custom or preset in ("central_ring", "ring", "ring_loop")) else True
        else:
            should_extend = extend_to_boundary
        if not buildable_area or buildable_area.is_empty:
            return RoadSliceResult(sub_blocks=[])

        # 1. Сбор дорог и их параметров (ширина, отступ, категория)
        road_defs: list[dict[str, Any]] = []

        if road_lines:
            for idx, item in enumerate(road_lines):
                line = None
                width = road_width
                setback = road_setback
                category = "district"
                name = f"Улица {idx + 1}"

                if isinstance(item, LineString):
                    if len(item.coords) >= 2:
                        line = item
                    is_auto = False
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    try:
                        line = LineString(item)
                    except Exception:
                        pass
                    is_auto = False
                elif isinstance(item, dict):
                    pts = item.get("points")
                    if isinstance(pts, (list, tuple)) and len(pts) >= 2:
                        try:
                            line = LineString(pts)
                        except Exception:
                            pass
                    category = item.get("category", "district")
                    cat_info = ROAD_CATEGORIES.get(category, ROAD_CATEGORIES["district"])
                    width = float(item.get("width") or cat_info["default_width"])
                    setback = float(item.get("setback") if item.get("setback") is not None else cat_info["default_setback"])
                    name = item.get("name") or cat_info["name"]
                    is_auto = bool(item.get("is_auto", False))
                else:
                    is_auto = False

                if line and len(line.coords) >= 2:
                    road_defs.append({
                        "line": line,
                        "width": width,
                        "setback": setback,
                        "category": category,
                        "name": name,
                        "is_auto": is_auto,
                    })
        elif preset and preset != "none":
            preset_lines = cls.create_preset_centerlines(
                site_boundary,
                preset=preset,
                pos_ratio=pos_ratio,
                pos_ratio_x=pos_ratio_x,
                pos_ratio_y=pos_ratio_y,
            )
            for idx, pl in enumerate(preset_lines):
                road_defs.append({
                    "line": pl,
                    "width": road_width,
                    "setback": road_setback,
                    "category": "district",
                    "name": f"Улица {idx + 1}",
                    "is_auto": False,
                })

        if not road_defs:
            # Дороги отсутствуют — возвращаем исходную зону как единый квартал
            sub_blocks = [buildable_area] if isinstance(buildable_area, Polygon) else list(buildable_area.geoms)
            return RoadSliceResult(
                sub_blocks=[b for b in sub_blocks if b.area >= min_block_area],
                roads_polygon=None,
                buffer_polygon=None,
                centerlines=[],
                roads_area_sqm=0.0,
                buffer_area_sqm=0.0,
                roads_length_m=0.0,
                road_setback=road_setback,
                roads_items=[],
                roads_geojson={"type": "FeatureCollection", "features": []},
            )

        # 2. Построение коридоров:
        # - асфальтовое полотно (индивидуальный half_w)
        # - коридор вырезки зоны застройки (half_w + road_setback)
        asphalt_corridors = []
        cut_corridors = []
        user_asphalt_corridors = []
        user_cut_corridors = []
        clipped_centerlines: list[LineString] = []
        clipped_centerline_is_auto: list[bool] = []
        roads_items_metadata: list[dict[str, Any]] = []
        total_len = 0.0

        for rdef in road_defs:
            line = rdef["line"]
            r_w = rdef["width"]
            r_s = rdef["setback"]
            r_is_auto = bool(rdef.get("is_auto", False))
            half_w = max(2.0, r_w / 2.0)
            cut_half_w = half_w + max(0.0, r_s)

            if should_extend and site_boundary and not site_boundary.is_empty:
                working_line = cls.extend_line_to_boundary(line, site_boundary)
            elif site_boundary and not site_boundary.is_empty:
                working_line = cls.snap_and_extend_boundary_ends(line, site_boundary, tolerance=20.0)
            else:
                working_line = line

            # Клипирование осевой линии границей участка
            r_len = 0.0
            if site_boundary and not site_boundary.is_empty:
                inter = working_line.intersection(site_boundary)
                if not inter.is_empty:
                    if isinstance(inter, LineString):
                        clipped_centerlines.append(inter)
                        clipped_centerline_is_auto.append(r_is_auto)
                        r_len = inter.length
                    elif isinstance(inter, MultiLineString):
                        for g in inter.geoms:
                            clipped_centerlines.append(g)
                            clipped_centerline_is_auto.append(r_is_auto)
                            r_len += g.length
                else:
                    clipped_centerlines.append(line)
                    clipped_centerline_is_auto.append(r_is_auto)
                    r_len = line.length
            else:
                clipped_centerlines.append(line)
                clipped_centerline_is_auto.append(r_is_auto)
                r_len = line.length

            total_len += r_len

            # cap_style=2 (flat / butt cap), join_style=2 (mitre)
            poly_asphalt = working_line.buffer(half_w, cap_style="flat", join_style="mitre")
            poly_cut = working_line.buffer(cut_half_w, cap_style="flat", join_style="mitre")
            asphalt_corridors.append(poly_asphalt)
            cut_corridors.append(poly_cut)
            if not r_is_auto:
                user_asphalt_corridors.append(poly_asphalt)
                user_cut_corridors.append(poly_cut)

            roads_items_metadata.append({
                "name": rdef["name"],
                "category": rdef["category"],
                "width": r_w,
                "setback": r_s,
                "length_m": round(r_len, 1),
                "points": list(line.coords),
                "is_auto": r_is_auto,
            })

        roads_raw_union = unary_union(asphalt_corridors)
        cut_raw_union = unary_union(cut_corridors)

        # СП 42.13330 п. 11.14: скругление перекрестков и примыканий (филлеты)
        if fillet_radius > 0:
            r_curb = min(15.0, max(2.0, float(fillet_radius)))
            if not roads_raw_union.is_empty:
                roads_raw_union = cls._apply_fillet(roads_raw_union, r_curb) or roads_raw_union
            if not cut_raw_union.is_empty:
                r_cut = r_curb + max(0.0, road_setback)
                cut_raw_union = cls._apply_fillet(cut_raw_union, r_cut) or cut_raw_union

        # Ограничиваем контуры границей участка
        roads_polygon = roads_raw_union.intersection(site_boundary)
        cut_polygon = cut_raw_union.intersection(site_boundary)

        # Буферная полоса отступа (между краем асфальта и линией застройки)
        buffer_polygon = cut_polygon.difference(roads_polygon) if any(r["setback"] > 0 for r in road_defs) else None

        # Отдельная геометрия только для пользовательских дорог (исключая is_auto)
        user_roads_polygon: Polygon | MultiPolygon | None = None
        user_buffer_polygon: Polygon | MultiPolygon | None = None
        if user_asphalt_corridors:
            user_roads_raw = unary_union(user_asphalt_corridors)
            user_cut_raw = unary_union(user_cut_corridors)
            if fillet_radius > 0:
                r_curb = min(15.0, max(2.0, float(fillet_radius)))
                if not user_roads_raw.is_empty:
                    user_roads_raw = cls._apply_fillet(user_roads_raw, r_curb) or user_roads_raw
                if not user_cut_raw.is_empty:
                    r_cut = r_curb + max(0.0, road_setback)
                    user_cut_raw = cls._apply_fillet(user_cut_raw, r_cut) or user_cut_raw
            user_roads_polygon = user_roads_raw.intersection(site_boundary)
            user_cut_polygon = user_cut_raw.intersection(site_boundary)
            if any(not r.get("is_auto", False) and r["setback"] > 0 for r in road_defs):
                user_buffer_polygon = user_cut_polygon.difference(user_roads_polygon)

        # 3. Разрезание зоны допустимой застройки с гарантированным отступом
        diff = buildable_area.difference(cut_raw_union)

        sub_blocks: list[Polygon] = []
        if isinstance(diff, Polygon):
            if diff.area >= min_block_area:
                sub_blocks.append(diff)
        elif isinstance(diff, MultiPolygon):
            for part in diff.geoms:
                if part.area >= min_block_area:
                    sub_blocks.append(part)

        # Если после разрезания блоки оказались меньше лимита, сохраняем исходную зону
        if not sub_blocks:
            sub_blocks = [buildable_area] if isinstance(buildable_area, Polygon) else list(buildable_area.geoms)

        # 4. Формирование GeoJSON для 3D/ГИС визуализации
        features = []

        # Асфальтовое полотно
        if roads_polygon and not roads_polygon.is_empty:
            features.append({
                "type": "Feature",
                "geometry": mapping(roads_polygon),
                "properties": {
                    "type": "internal_road",
                    "name": "Внутриквартальная улично-дорожная сеть",
                    "width": road_width,
                    "area": round(roads_polygon.area, 1),
                },
            })

        # Буферная зона / тротуар / озеленение вдоль дороги
        if buffer_polygon and not buffer_polygon.is_empty:
            features.append({
                "type": "Feature",
                "geometry": mapping(buffer_polygon),
                "properties": {
                    "type": "road_buffer",
                    "name": f"Техническая зона / отступ {road_setback} м",
                    "setback": road_setback,
                    "area": round(buffer_polygon.area, 1),
                },
            })

        # Осевые линии
        for i, line in enumerate(clipped_centerlines):
            is_auto = clipped_centerline_is_auto[i] if i < len(clipped_centerline_is_auto) else False
            features.append({
                "type": "Feature",
                "geometry": mapping(line),
                "properties": {
                    "type": "road_centerline",
                    "name": f"Ось улицы {i + 1}",
                    "is_auto": is_auto,
                },
            })

        geojson = {
            "type": "FeatureCollection",
            "features": features,
        }

        roads_area = round(roads_polygon.area, 1) if roads_polygon and not roads_polygon.is_empty else 0.0
        buffer_area = round(buffer_polygon.area, 1) if buffer_polygon and not buffer_polygon.is_empty else 0.0

        return RoadSliceResult(
            sub_blocks=sub_blocks,
            roads_polygon=roads_polygon,
            buffer_polygon=buffer_polygon,
            user_roads_polygon=user_roads_polygon,
            user_buffer_polygon=user_buffer_polygon,
            centerlines=clipped_centerlines,
            roads_area_sqm=roads_area,
            buffer_area_sqm=buffer_area,
            roads_length_m=round(total_len, 1),
            road_setback=road_setback,
            roads_items=roads_items_metadata,
            roads_geojson=geojson,
        )

    @classmethod
    def subdivide_blocks_bsp(
        cls,
        buildable_area: Polygon | MultiPolygon,
        site_boundary: Polygon,
        user_roads: Sequence[LineString | list[tuple[float, float]] | dict[str, Any]] | None = None,
        road_width: float = DEFAULT_ROAD_WIDTH,
        road_setback: float = DEFAULT_SETBACK,
        min_block_area: float = 2500.0,
        seed: int = 0,
        fillet_radius: float = DEFAULT_FILLET_RADIUS,
        auto_road_width: float = 6.0,
        auto_road_setback: float = 3.0,
    ) -> RoadSliceResult:
        """Рекурсивное BSP-дробление крупных кварталов локальными проездами поверх пользовательских дорог."""
        norm_user_roads: list[LineString | list[tuple[float, float]] | dict[str, Any]] | None = None
        if user_roads:
            norm_user_roads = []
            for item in user_roads:
                if isinstance(item, dict):
                    copied = dict(item)
                    copied["is_auto"] = False
                    norm_user_roads.append(copied)
                else:
                    norm_user_roads.append(item)

        base_result = cls.slice_buildable_area(
            buildable_area=buildable_area,
            site_boundary=site_boundary,
            road_lines=norm_user_roads,
            road_width=road_width,
            road_setback=road_setback,
            min_block_area=min_block_area,
            fillet_radius=fillet_radius,
        )

        if seed <= 0 or not base_result.sub_blocks:
            return base_result

        rng = random.Random(seed)
        auto_roads: list[dict[str, Any]] = []
        cut_half_w = max(2.0, auto_road_width / 2.0) + max(0.0, auto_road_setback)

        def _mrr_axes(poly: Polygon):
            mrr = poly.minimum_rotated_rectangle
            if not isinstance(mrr, Polygon) or mrr.is_empty:
                return None
            coords = list(mrr.exterior.coords)
            if len(coords) < 4:
                return None
            p0, p1, p2 = coords[0], coords[1], coords[2]
            e1 = (p1[0] - p0[0], p1[1] - p0[1])
            e2 = (p2[0] - p1[0], p2[1] - p1[1])
            len1 = math.hypot(e1[0], e1[1])
            len2 = math.hypot(e2[0], e2[1])
            if len1 < 1e-3 or len2 < 1e-3:
                return None
            u1 = (e1[0] / len1, e1[1] / len1)
            u2 = (e2[0] / len2, e2[1] / len2)
            cx = (p0[0] + p2[0]) * 0.5
            cy = (p0[1] + p2[1]) * 0.5
            if len1 >= len2:
                return (cx, cy, u1, len1, u2, len2)
            return (cx, cy, u2, len2, u1, len1)

        def _is_compact(poly: Polygon) -> bool:
            perim = poly.length
            if perim > 0 and (poly.area / perim) > 5.0:
                return True
            axes = _mrr_axes(poly)
            return axes is not None and axes[5] >= 25.0

        def _split_recursive(block: Polygon, depth: int) -> None:
            if depth > 4 or not block.is_valid or block.is_empty or block.area < 2.2 * min_block_area:
                return
            axes = _mrr_axes(block)
            if axes is None:
                return
            cx, cy, long_u, long_len, short_u, short_len = axes
            minx, miny, maxx, maxy = block.bounds
            diag = math.hypot(maxx - minx, maxy - miny)
            ext = diag * 0.75 + 20.0

            for _ in range(12):
                if rng.random() < 0.7:
                    cut_dir, span_dir, span_len = short_u, long_u, long_len
                else:
                    cut_dir, span_dir, span_len = long_u, short_u, short_len

                t = rng.uniform(0.35, 0.65)
                offset = (t - 0.5) * span_len
                pt = (cx + span_dir[0] * offset, cy + span_dir[1] * offset)

                angle_rad = math.radians(rng.uniform(-12.0, 12.0))
                cos_a, sin_a = math.cos(angle_rad), math.sin(angle_rad)
                j_dir = (
                    cut_dir[0] * cos_a - cut_dir[1] * sin_a,
                    cut_dir[0] * sin_a + cut_dir[1] * cos_a,
                )

                p_start = (pt[0] - j_dir[0] * ext, pt[1] - j_dir[1] * ext)
                p_end = (pt[0] + j_dir[0] * ext, pt[1] + j_dir[1] * ext)
                cut_line = LineString([p_start, p_end])
                cut_poly = cut_line.buffer(cut_half_w, cap_style="flat", join_style="mitre")

                diff = block.difference(cut_poly)
                pieces: list[Polygon] = []
                if isinstance(diff, Polygon):
                    pieces = [diff]
                elif isinstance(diff, MultiPolygon):
                    pieces = list(diff.geoms)
                elif getattr(diff, "geom_type", "") == "GeometryCollection":
                    pieces = [g for g in diff.geoms if isinstance(g, Polygon)]

                pieces = [p for p in pieces if not p.is_empty]
                if len(pieces) < 2:
                    continue
                if not all(p.is_valid and p.area >= min_block_area and _is_compact(p) for p in pieces):
                    continue

                clipped = cut_line.intersection(block.buffer(1.0))
                if not isinstance(clipped, LineString) or len(clipped.coords) < 2:
                    continue

                auto_roads.append({
                    "points": list(clipped.coords),
                    "width": auto_road_width,
                    "setback": auto_road_setback,
                    "category": "local",
                    "name": f"Проезд {len(auto_roads) + 1}",
                    "is_auto": True,
                })

                for child in pieces:
                    _split_recursive(child, depth + 1)
                return

        for blk in base_result.sub_blocks:
            _split_recursive(blk, depth=0)

        if not auto_roads:
            return base_result

        combined_roads = (norm_user_roads or []) + auto_roads
        return cls.slice_buildable_area(
            buildable_area=buildable_area,
            site_boundary=site_boundary,
            road_lines=combined_roads,
            road_width=road_width,
            road_setback=road_setback,
            min_block_area=min_block_area,
            fillet_radius=fillet_radius,
        )

    @classmethod
    def build_from_graph(
        cls,
        nodes: Sequence[Node] | RoadGraph,
        edges: Sequence[Edge] | None = None,
        buildable_area: Polygon | MultiPolygon | None = None,
        site_boundary: Polygon | None = None,
        min_block_area: float = MIN_BLOCK_AREA,
        buildings: Sequence[Polygon] | None = None,
        strict: bool = True,
        fillet_radius: float = DEFAULT_FILLET_RADIUS,
    ) -> RoadSliceResult:
        """Построить УДС и нарезать урбан-блоки на основе топологического графа RoadGraph.

        Выполняет:
        1. Валидацию графа (связность, планарность, иерархия категорий СП 42.13330/СП 4.13130).
        2. Проверку коллизий с существующими зданиями (дорога не должна рассекать пятна застройки).
        3. Буферизацию ребер (асфальт + отступ застройки) и вычитание из зоны застройки.
        4. Определение фронтов кварталов (block_fronts): ребер УДС, ограничивающих каждый sub_block.

        Args:
            nodes: Список узлов Node либо уже сконструированный объект RoadGraph.
            edges: Список ребер Edge (если nodes передан списком).
            buildable_area: Исходная зона допустимой застройки.
            site_boundary: Граница земельного участка (для клипирования коридоров).
            min_block_area: Минимальная площадь жизнеспособного урбан-блока (м²).
            buildings: Опциональный список полигонов зданий для проверки ненарушения контуров.
            strict: Если True — при непройденной валидации графа выбрасывать ValueError.
                Если False — возвращать результат с заполненным validation_report.

        Returns:
            RoadSliceResult с нарезанными sub_blocks, block_fronts, road_graph и validation_report.
        """
        if isinstance(nodes, RoadGraph):
            graph = nodes
        else:
            graph = RoadGraph(nodes=nodes, edges=edges or [])

        validation_report = graph.validate()
        if buildings:
            conflicts = graph.check_building_intersections(buildings)
            validation_report["building_conflicts"] = conflicts
            if conflicts:
                err_msg = f"Коридоры дорог рассекают контуры зданий ({len(conflicts)} коллизий)."
                validation_report["errors"].append(err_msg)
                validation_report["is_valid"] = False

        if strict and not validation_report["is_valid"]:
            errors_str = "; ".join(validation_report["errors"])
            raise ValueError(f"Валидация графа УДС не пройдена: {errors_str}")

        if not buildable_area or buildable_area.is_empty:
            return RoadSliceResult(
                sub_blocks=[],
                roads_polygon=None,
                buffer_polygon=None,
                centerlines=[],
                roads_area_sqm=0.0,
                buffer_area_sqm=0.0,
                roads_length_m=0.0,
                road_setback=cls.DEFAULT_SETBACK,
                roads_items=[],
                roads_geojson=graph.to_geojson(),
                road_graph=graph,
                block_fronts={},
                validation_report=validation_report,
            )

        asphalt_corridors: list[Polygon] = []
        cut_corridors: list[Polygon] = []
        centerlines: list[LineString] = []
        roads_items_metadata: list[dict[str, Any]] = []
        total_len = 0.0

        for edge in graph.edges.values():
            line = edge.line
            total_len += edge.length

            # Гарантированное сквозное продление лучей на внешних въездах ЗУ
            # Предотвращает микро-перемычки и неразрезанные полигоны при косых углах межи
            working_line = line
            ext_len = edge.width / 2.0 + edge.setback + 10.0
            coords = list(line.coords)
            if len(coords) >= 2:
                p_start, p_end = coords[0], coords[-1]
                dx = p_end[0] - p_start[0]
                dy = p_end[1] - p_start[1]
                dist = math.hypot(dx, dy)
                if dist > 1e-4:
                    ux = dx / dist
                    uy = dy / dist
                    if edge.from_node.kind == "entry":
                        p_start = (p_start[0] - ux * ext_len, p_start[1] - uy * ext_len)
                    if edge.to_node.kind == "entry":
                        p_end = (p_end[0] + ux * ext_len, p_end[1] + uy * ext_len)
                    working_line = LineString([p_start] + coords[1:-1] + [p_end])

            # Клипирование осевой линии границей участка
            if site_boundary and not site_boundary.is_empty:
                inter_cl = working_line.intersection(site_boundary)
                if not inter_cl.is_empty:
                    if isinstance(inter_cl, LineString):
                        centerlines.append(inter_cl)
                    elif isinstance(inter_cl, MultiLineString):
                        centerlines.extend(list(inter_cl.geoms))
                    elif getattr(inter_cl, "geom_type", "") == "GeometryCollection":
                        for g in inter_cl.geoms:
                            if isinstance(g, LineString):
                                centerlines.append(g)
                else:
                    centerlines.append(line)
            else:
                centerlines.append(line)

            half_w = max(1.5, edge.width / 2.0)
            cut_half = half_w + max(0.0, edge.setback)
            poly_asphalt = working_line.buffer(half_w, cap_style="flat", join_style="mitre")
            poly_cut = working_line.buffer(cut_half, cap_style="flat", join_style="mitre")
            asphalt_corridors.append(poly_asphalt)
            cut_corridors.append(poly_cut)

            roads_items_metadata.append({
                "id": edge.id,
                "name": f"Участок {edge.id} ({edge.category})",
                "category": edge.category,
                "width": edge.width,
                "setback": edge.setback,
                "length_m": round(edge.length, 1),
                "from_node": edge.from_node.id,
                "to_node": edge.to_node.id,
                "points": list(line.coords),
            })

        roads_raw_union = unary_union(asphalt_corridors) if asphalt_corridors else Polygon()
        cut_raw_union = unary_union(cut_corridors) if cut_corridors else Polygon()

        # СП 42.13330 п. 11.14: скругление перекрестков и примыканий (филлеты)
        if fillet_radius > 0:
            r_curb = min(15.0, max(2.0, float(fillet_radius)))
            if not roads_raw_union.is_empty:
                roads_raw_union = cls._apply_fillet(roads_raw_union, r_curb) or roads_raw_union
            if not cut_raw_union.is_empty:
                avg_setback = (
                    max((e.setback for e in graph.edges.values()), default=cls.DEFAULT_SETBACK)
                    if isinstance(nodes, RoadGraph) or (edges and len(edges) > 0)
                    else cls.DEFAULT_SETBACK
                )
                r_cut = r_curb + max(0.0, avg_setback)
                cut_raw_union = cls._apply_fillet(cut_raw_union, r_cut) or cut_raw_union

        def _clean_poly(g: Any) -> Polygon | MultiPolygon | None:
            if not g or g.is_empty:
                return None
            if isinstance(g, (Polygon, MultiPolygon)):
                return g
            if getattr(g, "geom_type", "") == "GeometryCollection":
                polys = [p for p in g.geoms if isinstance(p, (Polygon, MultiPolygon))]
                if polys:
                    u = unary_union(polys)
                    return u if not u.is_empty else None
            return None

        if site_boundary and not site_boundary.is_empty:
            roads_polygon = _clean_poly(roads_raw_union.intersection(site_boundary)) if not roads_raw_union.is_empty else None
            cut_polygon = _clean_poly(cut_raw_union.intersection(site_boundary)) if not cut_raw_union.is_empty else None
        else:
            roads_polygon = _clean_poly(roads_raw_union) if not roads_raw_union.is_empty else None
            cut_polygon = _clean_poly(cut_raw_union) if not cut_raw_union.is_empty else None

        buffer_polygon = (
            _clean_poly(cut_polygon.difference(roads_polygon))
            if cut_polygon and not cut_polygon.is_empty and roads_polygon and not roads_polygon.is_empty
            else None
        )

        # Вычитание коридоров дорог из зоны застройки
        if not cut_raw_union.is_empty:
            diff = buildable_area.difference(cut_raw_union)
        else:
            diff = buildable_area

        sub_blocks: list[Polygon] = []
        if isinstance(diff, Polygon):
            if diff.area >= min_block_area:
                sub_blocks.append(diff)
        elif isinstance(diff, MultiPolygon):
            for part in diff.geoms:
                if part.area >= min_block_area:
                    sub_blocks.append(part)
        elif getattr(diff, "geom_type", "") == "GeometryCollection":
            for part in diff.geoms:
                if isinstance(part, Polygon) and part.area >= min_block_area:
                    sub_blocks.append(part)

        if not sub_blocks and buildable_area and not buildable_area.is_empty:
            sub_blocks = [buildable_area] if isinstance(buildable_area, Polygon) else list(buildable_area.geoms)

        # Определение фронтов для каждого урбан-блока
        block_fronts: dict[int, list[Edge]] = {}
        for b_idx, block in enumerate(sub_blocks):
            front_edges: list[Edge] = []
            b_boundary = block.boundary
            for edge in graph.edges.values():
                p_cut = edge.poly_cut()
                # Пересечение или смежность коридора ребра с границей блока
                if p_cut.buffer(0.05).intersects(b_boundary) or b_boundary.distance(edge.line) <= (edge.width / 2.0 + edge.setback + 0.2):
                    front_edges.append(edge)
            block_fronts[b_idx] = front_edges

        # GeoJSON представление
        features = list(graph.to_geojson().get("features", []))
        if roads_polygon and not roads_polygon.is_empty:
            features.append({
                "type": "Feature",
                "geometry": mapping(roads_polygon),
                "properties": {
                    "type": "internal_road",
                    "name": "Внутриквартальная дорожная сеть (RoadGraph)",
                    "area": round(roads_polygon.area, 1),
                },
            })
        if buffer_polygon and not buffer_polygon.is_empty:
            features.append({
                "type": "Feature",
                "geometry": mapping(buffer_polygon),
                "properties": {
                    "type": "road_buffer",
                    "name": "Буферная зона отступа дороги",
                    "area": round(buffer_polygon.area, 1),
                },
            })

        geojson = {
            "type": "FeatureCollection",
            "features": features,
        }

        roads_area = round(roads_polygon.area, 1) if roads_polygon and not roads_polygon.is_empty else 0.0
        buffer_area = round(buffer_polygon.area, 1) if buffer_polygon and not buffer_polygon.is_empty else 0.0

        return RoadSliceResult(
            sub_blocks=sub_blocks,
            roads_polygon=roads_polygon,
            buffer_polygon=buffer_polygon,
            centerlines=centerlines,
            roads_area_sqm=roads_area,
            buffer_area_sqm=buffer_area,
            roads_length_m=round(total_len, 1),
            road_setback=cls.DEFAULT_SETBACK,
            roads_items=roads_items_metadata,
            roads_geojson=geojson,
            road_graph=graph,
            block_fronts=block_fronts,
            validation_report=validation_report,
        )
