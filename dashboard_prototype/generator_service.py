"""Сервис генерации застройки для автономного дашборда ТЭП.
Полная поддержка всех функций Streamlit:
- Режим 1: По кадастровому номеру / адресу / координатам WGS-84 + прикрепление CAD;
- Режим 2: По чертежу DWG / DXF с инспекцией слоев и геопривязкой к МСК/кадастру;
- Тонкая настройка координат (ручная широта/долгота);
- Генерация расстановки (AUTO, Towers, U-Shape, L-Shape, Linear);
- Режимы (заданная этажность, подбор под ТЭП, максимизация);
- Территориальный баланс РНГП (парковки, гостевые, подземный дефицит в м², площадки);
- Матрица вариантов по этажности (Optimizer.generate_variants);
- Каталог библиотеки секций;
- Экспорт DXF, 3D HTML, GeoJSON и отчетов.
"""

from __future__ import annotations

import base64
import json
import math
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import shapely
import yaml
from shapely.geometry import Polygon, MultiPolygon, LineString, LinearRing
from shapely.ops import unary_union

from src.models.site import Site
from src.models.building import Building, PlacedSection
from src.core.cadastre import (
    PRESET_PARCELS,
    get_cadastral_parcel,
    create_site_from_cadastre,
    smart_resolve_location,
    parse_cadastral_components,
    fetch_pkk_parcel_data,
    create_site_from_coordinate_table,
    parse_coordinate_table,
)
parse_gpzu_file = None
from src.core.site_parser import create_rectangular_site
from src.core.buildable_area import compute_buildable_area
from src.core.placement import PlacementConfig, PlacementEngine
from src.placement.normative_limits import (
    clamp_section_floors,
    is_section_compatible_with_height,
    section_min_height_m,
)
from src.core.optimizer import Optimizer
from src.core.tep_calculator import calculate_tep, check_normatives
from src.core.regional_norms import load_regional_norms, get_regional_norm
from src.core.territory_balance import calculate_territory_balance, TerritoryBalanceResult
from src.core.insolation import resolve_sanpin_insolation_zone
from src.library.section_library import SectionLibrary
from src.visualization.viewer_3d import build_3d_geojson_data, generate_3d_viewer_html as _raw_generate_3d_viewer_html
from src.visualization.map_view import generate_leaflet_map_html
export_dxf = None
from src.export.html_3d_export import export_3d_html
export_geojson = None
from src.export.report import generate_report, generate_html_report
parse_cad_site = None
inspect_cad_layers = None
from src.geo.msk_converter import (
    get_msk_key_for_region,
    detect_msk_by_coordinates,
    msk_to_wgs84_coords,
    wgs84_to_msk_coords,
    resolve_zone_preset,
    MSK_PRESETS,
)
from src.core.road_graph import RoadGraph
from src.core.road_slicer import RoadSlicer

# Глобальное состояние отслеживания перебора вариантов (для индикатора UI на лету)
_OPTIMIZATION_PROGRESS: dict[str, Any] = {
    "active": False,
    "step": 0,
    "total": 0,
    "percent": 0,
    "current_floors": 0,
    "current_angle": 0.0,
    "current_typology": "",
    "tested_count": 0,
    "best_gfa": 0.0,
    "best_floors": 0,
    "best_typology": "",
    "message": "",
}


PKK_NOT_FOUND_ERROR = (
    "Контур участка не найден в ПКК. "
    "Проверьте кадастровый номер или введите координаты с указанием МСК."
)


class PkkNotFoundError(ValueError):
    """Исключение при отсутствии контура участка в ПКК/НСПД."""


def get_optimization_progress() -> dict[str, Any]:
    """Получить текущее состояние фонового перебора вариантов."""
    return dict(_OPTIMIZATION_PROGRESS)


def set_optimization_progress(data: dict[str, Any]) -> None:
    """Обновить прогресс перебора вариантов."""
    global _OPTIMIZATION_PROGRESS
    _OPTIMIZATION_PROGRESS.update(data)


def geom_to_svg_path(geom, minx, miny, maxx, maxy, width=1000, height=700, pad=40):
    """Преобразовать геометрию Shapely в SVG path 'd' с переворотом оси Y и центрированием."""
    if geom is None or geom.is_empty:
        return ""
    dx = maxx - minx
    dy = maxy - miny
    if dx <= 0 or dy <= 0:
        return ""
    scale = min((width - 2 * pad) / dx, (height - 2 * pad) / dy)
    ox = pad + ((width - 2 * pad) - dx * scale) / 2
    oy = pad + ((height - 2 * pad) - dy * scale) / 2

    def pt(x, y):
        sx = ox + (x - minx) * scale
        sy = oy + (maxy - y) * scale
        return f"{sx:.1f},{sy:.1f}"

    if geom.geom_type == "Polygon":
        pts = [pt(x, y) for x, y in geom.exterior.coords]
        d = "M " + " L ".join(pts) + " Z"
        for interior in geom.interiors:
            i_pts = [pt(x, y) for x, y in interior.coords]
            d += " M " + " L ".join(i_pts) + " Z"
        return d
    elif geom.geom_type == "MultiPolygon":
        parts = []
        for poly in geom.geoms:
            pts = [pt(x, y) for x, y in poly.exterior.coords]
            sub_d = "M " + " L ".join(pts) + " Z"
            for interior in poly.interiors:
                i_pts = [pt(x, y) for x, y in interior.coords]
                sub_d += " M " + " L ".join(i_pts) + " Z"
            parts.append(sub_d)
        return " ".join(parts)
    elif geom.geom_type in ("LineString", "LinearRing"):
        pts = [pt(x, y) for x, y in geom.coords]
        return "M " + " L ".join(pts)
    elif geom.geom_type == "MultiLineString":
        parts = []
        for line in geom.geoms:
            if not line.is_empty:
                pts = [pt(x, y) for x, y in line.coords]
                parts.append("M " + " L ".join(pts))
        return " ".join(parts)
    elif geom.geom_type == "GeometryCollection":
        parts = []
        for sub_g in geom.geoms:
            sub_d = geom_to_svg_path(sub_g, minx, miny, maxx, maxy, width, height, pad)
            if sub_d:
                parts.append(sub_d)
        return " ".join(parts)
    return ""


def geom_centroid_svg(geom, minx, miny, maxx, maxy, width=1000, height=700, pad=40):
    """Получить SVG координаты центроида геометрии."""
    if geom is None or geom.is_empty:
        return 0, 0
    c = geom.centroid
    dx = maxx - minx
    dy = maxy - miny
    scale = min((width - 2 * pad) / dx, (height - 2 * pad) / dy)
    ox = pad + ((width - 2 * pad) - dx * scale) / 2
    oy = pad + ((height - 2 * pad) - dy * scale) / 2
    return round(ox + (c.x - minx) * scale, 1), round(oy + (maxy - c.y) * scale, 1)


def _get_geom_vertices_count(geom: Any) -> int:
    """Безопасный подсчет вершин контура (поддерживает Polygon, MultiPolygon и др.)."""
    if geom is None or getattr(geom, "is_empty", True):
        return 0
    if hasattr(geom, "exterior"):
        return max(0, len(geom.exterior.coords) - 1)
    if hasattr(geom, "geoms"):
        return sum(_get_geom_vertices_count(g) for g in geom.geoms)
    return 0


# Кешированное состояние последней генерации
_LAST_STATE = {
    "site": None,
    "buildings": None,
    "tep": None,
    "config": None,
    "balance": None,
    "insolation_report": None,
    "last_result": None,
}

_CONFIG = None
_LIBRARY = None


def get_config():
    global _CONFIG
    if _CONFIG is None:
        config_path = PROJECT_ROOT / "config" / "defaults.yaml"
        with config_path.open("r", encoding="utf-8") as f:
            _CONFIG = yaml.safe_load(f)
    return dict(_CONFIG)


def get_library():
    global _LIBRARY
    if _LIBRARY is None:
        _LIBRARY = SectionLibrary(PROJECT_ROOT / "config" / "sections")
    return _LIBRARY


def get_library_catalog() -> list[dict[str, Any]]:
    """Получить полный каталог типовых секций из библиотеки с их характеристиками."""
    library = get_library()
    sections = library.get_all()
    catalog = []
    category_names = {
        "MIDDLE": "Рядовая секция (центральное звено корпуса)",
        "CORNER": "Угловая поворотная секция (дворы)",
        "END": "Торцевая секция с окнами на фасад",
        "TOWER": "Точечная башня (доминанта)",
        "UNIVERSAL": "Универсальная широтная секция (рядовая/точечная)",
    }
    for s in sections:
        cat = s.category.upper()
        total_apts = sum(s.apartments_per_floor.values())
        min_h = getattr(s, "min_height_m", round(s.min_floors * getattr(s, "floor_height", 3.15), 2))
        max_h = getattr(s, "max_height_m", round(s.max_floors * getattr(s, "floor_height", 3.15), 2))
        catalog.append({
            "id": s.id,
            "code": getattr(s, "section_code", "") or s.id,
            "name": s.name,
            "category": cat,
            "category_name": category_names.get(cat, cat),
            "width": s.width,
            "depth": s.depth,
            "floor_area": round(s.floor_area, 1),
            "living_area_per_floor": round(getattr(s, "living_area_per_floor", 0.0), 1),
            "elevators": s.elevators,
            "min_floors": s.min_floors,
            "max_floors": s.max_floors,
            "default_floors": s.default_floors,
            "min_height_m": min_h,
            "max_height_m": max_h,
            "floor_height": getattr(s, "floor_height", 3.15),
            "ground_floor_height": getattr(s, "ground_floor_height", 4.20),
            "has_commercial_ground": s.has_commercial_ground,
            "commercial_area_ground": round(getattr(s, "commercial_area_ground", 0.0), 1),
            "apartments_per_floor": s.apartments_per_floor,
            "total_apartments_per_floor": total_apts,
            "apt_areas": getattr(s, "apt_areas", {}),
            "has_bim": bool(getattr(s, "has_bim_model", getattr(s, "has_bim", False))),
        })
    return catalog


def update_library_sections(payload: dict[str, Any]) -> dict[str, Any]:
    """Обновить численные параметры секций (мин/макс этажность и высоты) в памяти и на диске."""
    library = get_library()
    sections_data = payload.get("sections") or []
    updated_count = 0
    sections_dir = PROJECT_ROOT / "config" / "sections"

    for item in sections_data:
        sec_id = item.get("id")
        if not sec_id:
            continue
        sec = library.get_by_id(sec_id)
        if not sec:
            continue

        changed = False
        if "min_floors" in item:
            val = int(item["min_floors"])
            sec.min_floors = max(1, val)
            changed = True

        if "max_floors" in item:
            val = int(item["max_floors"])
            sec.max_floors = max(sec.min_floors, val)
            changed = True

        if changed:
            updated_count += 1
            # Сохраняем обновленные числовые параметры в JSON файл секции
            json_path = sections_dir / f"{sec.id}.json"
            if json_path.exists():
                try:
                    with json_path.open("r", encoding="utf-8") as f:
                        file_data = json.load(f)
                    file_data["min_floors"] = sec.min_floors
                    file_data["max_floors"] = sec.max_floors
                    with json_path.open("w", encoding="utf-8") as f:
                        json.dump(file_data, f, ensure_ascii=False, indent=2)
                except Exception as ex:
                    print(f"Ошибка сохранения {json_path}: {ex}")

    return {
        "success": True,
        "updated": updated_count,
        "catalog": get_library_catalog(),
    }


def inspect_cad_bytes(file_bytes: bytes, filename: str) -> list[dict[str, Any]]:
    """Инспекция слоев загруженного чертежа DWG / DXF."""
    layers_info = inspect_cad_layers(file_bytes, filename)
    result = []
    for l in layers_info:
        result.append({
            "name": l.name,
            "total_entities": l.total_entities,
            "is_candidate": l.is_candidate,
            "is_red_line_candidate": l.is_red_line_candidate,
            "lines_count": l.lines_count,
            "polylines_count": l.polylines_count,
        })
    return result


def _create_site_from_params(
    params: dict[str, Any], config: dict[str, Any]
) -> tuple[Site, Any, str, str, str, dict[str, Any]]:
    """Создать и подготовить объект Site по входным параметрам запроса."""
    site_mode = params.get("site_mode")
    if not site_mode:
        site_mode = "cad" if (params.get("cad_file_base64") or params.get("cad_file")) else "cadastre"
    site_rotation = float(params.get("site_rotation", 0.0))
    override_lat = float(params.get("override_lat", 0.0))
    override_lon = float(params.get("override_lon", 0.0))

    cad_file_b64 = params.get("cad_file_base64") or params.get("cad_file")
    if cad_file_b64 and isinstance(cad_file_b64, str) and "," in cad_file_b64 and cad_file_b64.startswith("data:"):
        cad_file_b64 = cad_file_b64.split(",", 1)[1]
    cad_filename = params.get("cad_filename", "contour.dxf")
    boundary_layer = params.get("boundary_layer") or None
    red_lines_layer = params.get("red_lines_layer") or None
    if red_lines_layer in ("(нет)", "none", ""):
        red_lines_layer = None

    site = None
    parcel_region_name = "Российская Федерация"
    parcel_district_name = "Участок проектирования"
    parcel_address = "Российская Федерация"
    norm_id = "russia_sp42"

    # =========================================================================
    # РЕЖИМ: ПО ЧЕРТЕЖУ DWG / DXF (ОСНОВНОЙ РЕЖИМ ПРОЕКТИРОВАНИЯ)
    # =========================================================================
    if site_mode == "cad":
        assigned_cad = (params.get("assigned_cad_query") or "").strip()
        file_bytes = None
        if cad_file_b64:
            if isinstance(cad_file_b64, bytes):
                file_bytes = cad_file_b64
            elif isinstance(cad_file_b64, str):
                p_cand = Path(cad_file_b64)
                if p_cand.exists() and p_cand.is_file():
                    try:
                        file_bytes = p_cand.read_bytes()
                        cad_filename = p_cand.name
                    except Exception:
                        pass
                if not file_bytes:
                    try:
                        file_bytes = base64.b64decode(cad_file_b64)
                    except Exception:
                        file_bytes = None

        # Если file_bytes не переданы через base64, проверяем cad_filename как локальный путь к файлу
        if not file_bytes and cad_filename:
            for cand in [Path(cad_filename), PROJECT_ROOT / cad_filename]:
                if cand.exists() and cand.is_file():
                    try:
                        with open(cand, "rb") as f_cand:
                            file_bytes = f_cand.read()
                        cad_filename = cand.name
                        break
                    except Exception:
                        pass

        # Предварительный парсинг чертежа для извлечения кадастрового номера
        detected_cad = None
        if file_bytes:
            try:
                from src.core.cad_parser import _load_dxf_document, extract_cadastral_info_from_doc
                doc_tmp = _load_dxf_document(file_bytes, filename=cad_filename)
                cads_found = extract_cadastral_info_from_doc(doc_tmp, filename=cad_filename)
                if cads_found:
                    detected_cad = cads_found[0]
            except Exception:
                pass

        # Если в файле обнаружен кадастровый номер — он имеет наивысший приоритет
        if cad_file_b64 and detected_cad:
            assigned_cad = detected_cad
        elif not assigned_cad:
            assigned_cad = detected_cad or ""

        if assigned_cad:
            reg_name, dist_name, resolved_norm_id, c_lat, c_lon = smart_resolve_location(assigned_cad)
            norm_id = resolved_norm_id or "russia_sp42"
        else:
            reg_name, dist_name, resolved_norm_id, c_lat, c_lon = "Российская Федерация", "Участок проектирования", "russia_sp42", 55.751244, 37.618423
            norm_id = "russia_sp42"

        # Если файл еще не загружен пользователем, подгружаем тестовый контур МСК для мгновенной демонстрации
        if not file_bytes:
            sample_dxf_path = PROJECT_ROOT / "output" / "test_boundary_msk.dxf"
            if sample_dxf_path.exists():
                try:
                    with open(sample_dxf_path, "rb") as f_samp:
                        file_bytes = f_samp.read()
                    cad_filename = "test_boundary_msk.dxf"
                except Exception:
                    file_bytes = None

        if file_bytes:
            try:
                site, cad_meta = parse_cad_site(
                    file_bytes,
                    filename=cad_filename,
                    boundary_layer=boundary_layer,
                    red_lines_layer=red_lines_layer,
                    normalize_origin=True,
                )
            except Exception as e:
                print(f"Ошибка парсинга чертежа DXF: {e}")
                site = create_rectangular_site(240, 160, geo_center=(c_lat, c_lon))
                site.georef_source = f"Ошибка чертежа: {e}"
                cad_meta = {
                    "boundary_layer": "Не найден",
                    "red_lines_layer": "",
                    "vertices_count": 4,
                    "error": str(e),
                }
            layers_info = []
            try:
                layers_info = inspect_cad_layers(file_bytes, filename=cad_filename)
            except Exception as e:
                print(f"Ошибка чтения слоев CAD: {e}")

            comps = parse_cadastral_components(assigned_cad) if assigned_cad else {}
            reg_code = comps.get("region_code") if comps else None

            # Определение системы координат МСК
            is_msk = abs(site.base_offset[0]) > 500 or abs(site.base_offset[1]) > 500
            requested_msk = (params.get("msk_zone") or "").strip()

            detected_msk = None
            # 1. Если пользователь явно выбрал МСК вручную, уважаем его выбор
            if requested_msk:
                detected_msk, _ = resolve_zone_preset(requested_msk)

            # 2. Если МСК не выбрана явно (авторежим), определяем по коду региона кадастрового номера
            if not detected_msk and reg_code:
                detected_msk = get_msk_key_for_region(reg_code, site.base_offset[0], site.base_offset[1])

            # 3. Если всё ещё не определено — эвристика по величинам координат (с подсказкой региона)
            if not detected_msk and reg_code:
                detected_msk = detect_msk_by_coordinates(site.base_offset[0], site.base_offset[1], region_hint=reg_code)

            if detected_msk in MSK_PRESETS:
                preset = MSK_PRESETS[detected_msk]
                cad_reg_mismatch = False
                if assigned_cad and ":" in assigned_cad:
                    c_prefix = assigned_cad.split(":")[0].zfill(2)
                    cad_reg_mismatch = (f"-{c_prefix} " not in detected_msk) and (f"_{c_prefix}" not in detected_msk)
                if not assigned_cad or c_lat == 0.0 or c_lon == 0.0 or cad_reg_mismatch:
                    exp_c = (preset["default_lat"], preset["default_lon"])
                    parcel_region_name = preset.get("region", reg_name or "Российская Федерация")
                    parcel_district_name = f"г. {preset['city']}" if preset.get("city") else (dist_name or "")
                else:
                    exp_c = (c_lat, c_lon)
                    parcel_region_name = reg_name or preset.get("region", "Российская Федерация")
                    parcel_district_name = dist_name or (f"г. {preset['city']}" if preset.get("city") else "")
                norm_id = resolved_norm_id or ("moscow_mngs" if "77" in detected_msk else ("spb_rnp" if "78" in detected_msk else "russia_sp42"))
            else:
                exp_c = (c_lat, c_lon)

            is_manual_override = (
                override_lat != 0.0 and override_lon != 0.0 and bool(params.get("user_has_moved_site"))
            )
            if is_manual_override:
                site.geo_center = (override_lat, override_lon)
                site.georef_source = "Ручные координаты WGS-84"
            elif is_msk and detected_msk:
                cad_swap_xy = bool(params.get("cad_swap_xy", False))
                cad_lat, cad_lon = msk_to_wgs84_coords(
                    site.base_offset[0],
                    site.base_offset[1],
                    detected_msk,
                    axis_order="swap" if cad_swap_xy else "auto",
                    expected_center=exp_c,
                )
                site.geo_center = (cad_lat, cad_lon)
                site.georef_source = f"По координатам чертежа ({detected_msk})"
            elif c_lat != 0.0 and c_lon != 0.0:
                site.geo_center = (c_lat, c_lon)
                site.georef_source = "По кадастровому номеру / адресу"
            else:
                site.geo_center = (55.751244, 37.618423)
                site.georef_source = "Требуется выбор зоны МСК"

            final_cad_num = assigned_cad or (params.get("assigned_cad_query") or cad_meta.get("detected_cadastre") or f"Чертёж: {cad_filename}")
            site.cadastral_number = final_cad_num
            site.address = f"{parcel_region_name}, {parcel_district_name} ({final_cad_num})"
            parcel_address = site.address

            site.cad_info = {
                "is_cad": True,
                "filename": cad_filename,
                "detected_cadastre": final_cad_num,
                "cadastral_number": final_cad_num,
                "boundary_layer": boundary_layer or cad_meta.get("boundary_layer") or "0",
                "red_lines_layer": red_lines_layer or cad_meta.get("red_lines_layer") or "",
                "vertices_count": _get_geom_vertices_count(site.boundary),
                "dimensions": {
                    "width_m": round(site.boundary.bounds[2] - site.boundary.bounds[0], 1),
                    "depth_m": round(site.boundary.bounds[3] - site.boundary.bounds[1], 1),
                },
                "base_offset": {
                    "x": round(site.base_offset[0], 2),
                    "y": round(site.base_offset[1], 2),
                },
                "detected_msk": detected_msk,
                "available_msk_presets": list(MSK_PRESETS.keys()),
                "wgs84": {
                    "lat": round(site.geo_center[0], 6),
                    "lon": round(site.geo_center[1], 6),
                },
                "area_sqm": round(site.area, 1),
                "area_ha": round(site.area / 10000.0, 2),
                "layers": [
                    {
                        "name": l.name,
                        "count": l.total_entities,
                        "is_candidate": l.is_candidate,
                        "is_redline": l.is_red_line_candidate,
                    }
                    for l in layers_info
                ],
            }
        else:
            site = create_rectangular_site(200, 150, geo_center=(c_lat, c_lon))
            site.georef_source = "Прямоугольный участок"
            site.cad_info = {"is_cad": False}

    # =========================================================================
    # РЕЖИМ: КОНЦЕПТУАЛЬНЫЙ УЧАСТОК (СВОБОДНЫЕ РАЗМЕРЫ В МЕТРАХ)
    # =========================================================================
    elif site_mode == "concept":
        c_w = float(params.get("concept_width") or 200.0)
        c_d = float(params.get("concept_depth") or 150.0)
        concept_q = (params.get("cad_query") or "").strip()
        if concept_q:
            reg_name, dist_name, resolved_norm_id, c_lat, c_lon = smart_resolve_location(concept_q)
        else:
            reg_name, dist_name, resolved_norm_id, c_lat, c_lon = "Российская Федерация", "Концепт", "russia_sp42", 55.751244, 37.618423
        use_lat = override_lat if override_lat != 0.0 else c_lat
        use_lon = override_lon if override_lon != 0.0 else c_lon
        norm_id = resolved_norm_id or "russia_sp42"

        site = create_rectangular_site(c_w, c_d, geo_center=(use_lat, use_lon))
        parcel_region_name = reg_name
        parcel_district_name = dist_name
        site.cadastral_number = f"Концепт {c_w:.0f}×{c_d:.0f}м"
        site.address = f"{reg_name}, {dist_name} (концепт {c_w:.0f}×{c_d:.0f} м, {site.area:,.0f} м²)"
        parcel_address = site.address
        site.georef_source = f"Концептуальный участок ({c_w:.0f}×{c_d:.0f} м)"
        site.cad_info = {
            "is_cad": False,
            "is_concept": True,
            "dimensions": {"width_m": c_w, "depth_m": c_d},
            "area_sqm": round(site.area, 1),
            "area_ha": round(site.area / 10000.0, 2),
            "vertices_count": 4,
        }

    # =========================================================================
    # РЕЖИМ: ПО КАДАСТРОВОМУ НОМЕРУ / АДРЕСУ РОСРЕЕСТРА
    # =========================================================================
    else:
        cad_query = (params.get("cad_query") or "").strip()
        custom_area = float(params.get("custom_area") or 32000)
        enable_red_line = bool(params.get("enable_red_line", False))
        gpzu_coords_text = (params.get("gpzu_coordinates") or params.get("points_text") or "").strip()

        if cad_query:
            reg_name, dist_name, resolved_norm_id, auto_lat, auto_lon = smart_resolve_location(cad_query)
        else:
            reg_name, dist_name, resolved_norm_id, auto_lat, auto_lon = "Российская Федерация", "Участок", "russia_sp42", 55.751244, 37.618423
        norm_id = resolved_norm_id or "russia_sp42"

        use_lat = override_lat if override_lat != 0.0 else auto_lat
        use_lon = override_lon if override_lon != 0.0 else auto_lon

        if gpzu_coords_text:
            try:
                requested_msk = params.get("msk_zone") or params.get("crs")
                exp_c = (use_lat, use_lon) if (use_lat != 0.0 and use_lon != 0.0) else (auto_lat, auto_lon)
                site_gpzu, gpzu_meta = create_site_from_coordinate_table(
                    gpzu_coords_text,
                    msk_zone=requested_msk,
                    expected_center=exp_c,
                    region_hint=reg_name,
                    cad_num=cad_query,
                )
                site = site_gpzu
                parcel_region_name = reg_name
                parcel_district_name = dist_name
                parcel_address = site.address
                site.cad_info = {
                    "is_cad": False,
                    "is_gpzu": True,
                    "points_count": gpzu_meta.get("points_count", 0),
                    "detected_msk": gpzu_meta.get("coordinate_system"),
                    "available_msk_presets": list(MSK_PRESETS.keys()),
                    "dimensions": {
                        "width_m": round(site.boundary.bounds[2] - site.boundary.bounds[0], 1),
                        "depth_m": round(site.boundary.bounds[3] - site.boundary.bounds[1], 1),
                    },
                    "base_offset": {
                        "x": round(site.base_offset[0], 2),
                        "y": round(site.base_offset[1], 2),
                    },
                    "wgs84": {
                        "lat": round(site.geo_center[0], 6),
                        "lon": round(site.geo_center[1], 6),
                    },
                    "calibrated_pkk": False,
                    "pkk_shift_m": 0.0,
                    "area_sqm": round(site.area, 1),
                    "area_ha": round(site.area / 10000.0, 2),
                }
            except Exception as e:
                print(f"Ошибка применения координат ГПЗУ: {e}")
                site = None

        if site is None:
            try:
                parcel = get_cadastral_parcel(
                    cad_query,
                    custom_area_sqm=custom_area,
                    override_lat=use_lat,
                    override_lon=use_lon,
                    add_red_line=enable_red_line,
                    allow_synthetic_fallback=False,
                )
                if parcel is None:
                    if not cad_file_b64:
                        raise PkkNotFoundError(PKK_NOT_FOUND_ERROR)
                else:
                    site = create_site_from_cadastre(parcel)
                    parcel_region_name = parcel.region_name
                    parcel_district_name = parcel.district_name
                    parcel_address = parcel.address
                    src_txt = "ПКК Росреестра" if parcel.source == "pkk_rosreestr" else f"По кадастру ({parcel.region_name})"
                    site.georef_source = src_txt
                    site.cad_info = {
                        "is_cad": False,
                        "is_pkk": parcel.source == "pkk_rosreestr",
                        "source": parcel.source,
                        "dimensions": {
                            "width_m": round(site.boundary.bounds[2] - site.boundary.bounds[0], 1),
                            "depth_m": round(site.boundary.bounds[3] - site.boundary.bounds[1], 1),
                        },
                        "area_sqm": round(site.area, 1),
                        "area_ha": round(site.area / 10000.0, 2),
                        "wgs84": {
                            "lat": round(site.geo_center[0], 6),
                            "lon": round(site.geo_center[1], 6),
                        },
                    }
            except PkkNotFoundError:
                raise
            except Exception as ex:
                if not cad_file_b64:
                    raise PkkNotFoundError(PKK_NOT_FOUND_ERROR) from ex
                site = create_rectangular_site(200, 150, geo_center=(use_lat, use_lon))
                site.address = f"{reg_name}, {dist_name} (участок)"
                site.cad_info = {"is_cad": False}

        # Если прикреплен файл CAD поверх кадастра
        if cad_file_b64:
            try:
                sub_bytes = None
                if isinstance(cad_file_b64, bytes):
                    sub_bytes = cad_file_b64
                elif isinstance(cad_file_b64, str):
                    p_cand = Path(cad_file_b64)
                    if p_cand.exists() and p_cand.is_file():
                        try:
                            sub_bytes = p_cand.read_bytes()
                        except Exception:
                            pass
                    if not sub_bytes:
                        try:
                            sub_bytes = base64.b64decode(cad_file_b64)
                        except Exception:
                            sub_bytes = None
                if sub_bytes:
                    sub_site, sub_meta = parse_cad_site(
                        sub_bytes,
                        filename=cad_filename,
                        boundary_layer=boundary_layer,
                        red_lines_layer=red_lines_layer,
                        normalize_origin=True,
                    )
                    site.boundary = sub_site.boundary
                    site.base_offset = sub_site.base_offset
                    if sub_site.red_lines:
                        site.red_lines = sub_site.red_lines

                # Если чертеж содержит геодезические координаты МСК и не задан ручной override
                is_sub_msk = abs(sub_site.base_offset[0]) > 500 or abs(sub_site.base_offset[1]) > 500
                det_sub_msk = None
                if is_sub_msk and (override_lat == 0.0 or override_lon == 0.0):
                    requested_msk = (params.get("msk_zone") or "").strip()
                    if requested_msk:
                        det_sub_msk, _ = resolve_zone_preset(requested_msk)
                    else:
                        sub_det_cad = sub_meta.get("detected_cadastre")
                        effective_cad = sub_det_cad or cad_query
                        c_comps = parse_cadastral_components(effective_cad)
                        c_reg = c_comps.get("region_code") if c_comps else None
                        if c_reg:
                            det_sub_msk = get_msk_key_for_region(c_reg, sub_site.base_offset[0], sub_site.base_offset[1])
                        if not det_sub_msk and c_reg:
                            det_sub_msk = detect_msk_by_coordinates(sub_site.base_offset[0], sub_site.base_offset[1], region_hint=c_reg)

                    if det_sub_msk:
                        exp_lat, exp_lon = auto_lat, auto_lon
                        sub_det_cad = sub_meta.get("detected_cadastre")
                        if sub_det_cad:
                            _, _, _, c_lat_sub, c_lon_sub = smart_resolve_location(sub_det_cad)
                            if c_lat_sub != 0.0 and c_lon_sub != 0.0:
                                exp_lat, exp_lon = c_lat_sub, c_lon_sub
                                site.cadastral_number = sub_det_cad
                        if (exp_lat == 0.0 or exp_lon == 0.0) and det_sub_msk in MSK_PRESETS:
                            preset = MSK_PRESETS[det_sub_msk]
                            exp_lat, exp_lon = preset["default_lat"], preset["default_lon"]
                        sub_cad_swap = bool(params.get("cad_swap_xy", False))
                        sub_lat, sub_lon = msk_to_wgs84_coords(
                            sub_site.base_offset[0],
                            sub_site.base_offset[1],
                            det_sub_msk,
                            axis_order="swap" if sub_cad_swap else "auto",
                            expected_center=(exp_lat, exp_lon),
                        )
                        site.geo_center = (sub_lat, sub_lon)

                site.georef_source = f"Контур из чертежа {cad_filename} ({site.area:,.0f} м²)"
                site.cad_info = {
                    "is_cad": True,
                    "filename": cad_filename,
                    "boundary_layer": boundary_layer or sub_meta.get("boundary_layer") or "0",
                    "red_lines_layer": red_lines_layer or sub_meta.get("red_lines_layer") or "",
                    "vertices_count": _get_geom_vertices_count(site.boundary),
                    "dimensions": {
                        "width_m": round(site.boundary.bounds[2] - site.boundary.bounds[0], 1),
                        "depth_m": round(site.boundary.bounds[3] - site.boundary.bounds[1], 1),
                    },
                    "base_offset": {
                        "x": round(site.base_offset[0], 2),
                        "y": round(site.base_offset[1], 2),
                    },
                    "detected_msk": det_sub_msk,
                    "available_msk_presets": list(MSK_PRESETS.keys()),
                    "wgs84": {
                        "lat": round(site.geo_center[0], 6),
                        "lon": round(site.geo_center[1], 6),
                    },
                    "calibrated_pkk": False,
                    "pkk_shift_m": 0.0,
                    "area_sqm": round(site.area, 1),
                    "area_ha": round(site.area / 10000.0, 2),
                }
            except Exception as e:
                print(f"Ошибка применения CAD-контура: {e}")
        else:
            if not getattr(site, "cad_info", None):
                site.cad_info = {"is_cad": False}

    # Поворот участка вокруг геометрического центра
    if site_rotation != 0.0:
        site.rotate(site_rotation)

    # Нормативы
    chosen_norm_id = params.get("regional_norm_id") or norm_id or "russia_sp42"
    selected_norm = get_regional_norm(chosen_norm_id) or get_regional_norm("russia_sp42")

    custom_norm_data = params.get("custom_regional_norm")
    if custom_norm_data and isinstance(custom_norm_data, dict):
        try:
            from src.core.regional_norms import (
                RegionalNorm,
                DensityNormConfig,
                ParkingNormConfig,
                PlaygroundNormConfig,
                ParkingCalculationMethod,
            )
            p_method_str = custom_norm_data.get("parking_method", "per_1000_people")
            try:
                p_method = ParkingCalculationMethod(p_method_str)
            except Exception:
                p_method = ParkingCalculationMethod.PER_1000_PEOPLE

            g_ratio = float(custom_norm_data.get("green_ratio_min", selected_norm.density.green_ratio_min))
            if g_ratio > 1.0:
                g_ratio /= 100.0
            g_share = float(custom_norm_data.get("guest_share", selected_norm.parking.guest_share))
            if g_share > 1.0:
                g_share /= 100.0
            bcr_val = float(params.get("max_bcr") or custom_norm_data.get("max_bcr", selected_norm.density.max_bcr))
            if bcr_val > 1.0:
                bcr_val /= 100.0

            selected_norm = RegionalNorm(
                id="custom",
                name=custom_norm_data.get("name", "Пользовательский норматив"),
                description="Индивидуальные параметры под ГПЗУ",
                density=DensityNormConfig(
                    max_far=float(params.get("max_far") or custom_norm_data.get("max_far", selected_norm.density.max_far)),
                    max_bcr=bcr_val,
                    green_ratio_min=g_ratio,
                ),
                parking=ParkingNormConfig(
                    method=p_method,
                    ratio=float(custom_norm_data.get("parking_ratio", selected_norm.parking.ratio)),
                    guest_share=g_share,
                    area_per_car=float(custom_norm_data.get("area_per_car", 25.0)),
                ),
                playgrounds=PlaygroundNormConfig(
                    children=float(custom_norm_data.get("play_children", selected_norm.playgrounds.children)),
                    sport=float(custom_norm_data.get("play_sport", selected_norm.playgrounds.sport)),
                    relax=float(custom_norm_data.get("play_relax", selected_norm.playgrounds.relax)),
                    utility=float(custom_norm_data.get("play_utility", selected_norm.playgrounds.utility)),
                    waste=float(custom_norm_data.get("play_waste", selected_norm.playgrounds.waste)),
                ),
                living_area_per_person=float(custom_norm_data.get("living_area_per_person", getattr(selected_norm, "living_area_per_person", 28.2))),
            )
        except Exception as ex:
            print(f"Ошибка применения пользовательского норматива: {ex}")

    max_bcr = float(params.get("max_bcr") or selected_norm.density.max_bcr)
    max_far = float(params.get("max_far") or selected_norm.density.max_far)
    green_ratio_min = float(params.get("green_ratio_min") or selected_norm.density.green_ratio_min)
    config["max_bcr"] = max_bcr
    config["max_far"] = max_far
    config["green_ratio_min"] = green_ratio_min

    # Отступы (жестко фиксированы для MVP)
    boundary_setback = 6.0
    red_line_setback = 5.0 if getattr(site, "red_lines", None) else 0.0
    config["boundary_setback"] = boundary_setback
    config["red_line_setback"] = red_line_setback

    floor_height = float(params.get("floor_height", 3.0))
    max_building_height_m = float(params.get("max_building_height_m", 0.0))
    config["floor_height"] = floor_height
    config["max_building_height_m"] = max_building_height_m if max_building_height_m > 0 else None

    # 3. Обработка зон с особыми условиями использования (ЗОУИТ) — отключено в MVP
    use_zouit = False
    zouit_zones: list[Any] = []
    config["use_zouit"] = use_zouit
    site.zouit_polygons = []
    site.zouit_info = zouit_zones

    # Допустимая зона застройки
    try:
        compute_buildable_area(site, config)
    except Exception:
        pass

    _apply_roads_to_site(site, params)

    return site, selected_norm, parcel_region_name, parcel_district_name, parcel_address, config


def _apply_roads_to_site(site: Any, params: dict[str, Any]) -> None:
    """Применить параметры улично-дорожной сети (RoadGraph / RoadSlicer) к участку.

    Поддерживает:
    - Вариант А: Контурная сеть вдоль кварталов от точек въезда (RoadGraph.build_contour_network);
    - Порталы въезда (только входные створы без внутреннего транзита);
    - Стандартные пресеты и свободное черчение через RoadSlicer.slice_buildable_area.
    """
    road_preset = params.get("road_preset", "none")
    road_width = float(params.get("road_width", 8.0))
    road_setback = float(params.get("road_setback", 3.0))
    road_pos = float(params.get("road_pos", 0.5))
    road_pos_x = float(params.get("road_pos_x", 0.5))
    road_pos_y = float(params.get("road_pos_y", 0.5))
    custom_roads = params.get("custom_roads") or []
    entry_points = params.get("entry_points") or []
    entry_road_mode = params.get("entry_road_mode", "contour")
    uds_mode = params.get("uds_mode", "entries" if entry_points else "free_draw")
    fillet_radius = float(params.get("road_fillet_radius", params.get("fillet_radius", 8.0)))
    block_seed = int(params.get("block_seed", 0) or 0)
    min_block_area = float(params.get("min_block_area", 2500.0) or 2500.0)

    try:
        # 1. Естественная нарезка на кварталы по точкам въезда (Natural Urban Network)
        if entry_points and uds_mode == "entries" and entry_road_mode in ("skeleton", "through", "split", "natural", None):
            hub = params.get("hub_point")
            if params.get("road_shape") == "straight":
                hub = False
            rg = RoadGraph.build_natural_network(
                site_boundary=site.boundary,
                buildable_area=site.buildable_area,
                entry_points=entry_points,
                hub_point=hub,
                default_category=params.get("road_category", "district"),
                default_width=road_width,
                default_setback=road_setback,
                fillet_radius=fillet_radius,
            )
            min_area = min(RoadSlicer.MIN_BLOCK_AREA, (site.buildable_area.area if site.buildable_area else 10000.0) * 0.05)
            road_res = RoadSlicer.build_from_graph(
                rg,
                buildable_area=site.buildable_area,
                site_boundary=site.boundary,
                min_block_area=min_area,
                strict=False,
                fillet_radius=fillet_radius,
            )
        # 2. Режим контурного объезда вокруг застройки:
        elif entry_points and uds_mode == "entries" and entry_road_mode in ("contour", "gates_only"):
            connect_perimeter = (entry_road_mode == "contour")
            rg = RoadGraph.build_contour_network(
                site_boundary=site.boundary,
                buildable_area=site.buildable_area,
                entry_points=entry_points,
                connect_perimeter=connect_perimeter,
                default_category=params.get("road_category", "local"),
                default_width=road_width,
                default_setback=road_setback,
            )
            min_area = min(RoadSlicer.MIN_BLOCK_AREA, (site.buildable_area.area if site.buildable_area else 10000.0) * 0.05)
            road_res = RoadSlicer.build_from_graph(
                rg,
                buildable_area=site.buildable_area,
                site_boundary=site.boundary,
                min_block_area=min_area,
                strict=False,
                fillet_radius=fillet_radius,
            )
        elif not road_preset or road_preset == "none":
            # 3a. BSP-дробление кварталов локальными проездами поверх пользовательских дорог
            road_res = RoadSlicer.subdivide_blocks_bsp(
                buildable_area=site.buildable_area,
                site_boundary=site.boundary,
                user_roads=custom_roads,
                road_width=road_width,
                road_setback=road_setback,
                min_block_area=min_block_area,
                seed=block_seed,
                fillet_radius=fillet_radius,
            )
        else:
            # 3b. Стандартная нарезка по пресетам или начерченным линиям:
            road_res = RoadSlicer.slice_buildable_area(
                site.buildable_area,
                site.boundary,
                road_lines=custom_roads,
                preset=road_preset,
                road_width=road_width,
                road_setback=road_setback,
                pos_ratio=road_pos,
                pos_ratio_x=road_pos_x,
                pos_ratio_y=road_pos_y,
                fillet_radius=fillet_radius,
            )

        # Если задан block_seed > 0 поверх графа/пресета, доразбиваем крупные кварталы BSP-проездами
        if block_seed > 0 and road_res and road_res.sub_blocks and (entry_points or (road_preset and road_preset != "none")):
            existing_user_roads = [
                {
                    "points": item["points"],
                    "width": item.get("width", road_width),
                    "setback": item.get("setback", road_setback),
                    "name": item.get("name", "Магистраль"),
                    "category": item.get("category", "local"),
                    "is_auto": False,
                }
                for item in (getattr(road_res, "roads_items", None) or [])
                if item.get("points")
            ]
            if not existing_user_roads and getattr(road_res, "centerlines", None):
                existing_user_roads = [cl for cl in road_res.centerlines if cl and not cl.is_empty]
            road_res = RoadSlicer.subdivide_blocks_bsp(
                buildable_area=site.buildable_area,
                site_boundary=site.boundary,
                user_roads=existing_user_roads,
                road_width=road_width,
                road_setback=road_setback,
                min_block_area=min_block_area,
                seed=block_seed,
                fillet_radius=fillet_radius,
            )

        site.roads_result = road_res
        if road_res.roads_polygon is not None and not road_res.roads_polygon.is_empty and road_res.sub_blocks:
            site.buildable_area = unary_union(road_res.sub_blocks)
    except Exception as e:
        print(f"Ошибка нарезки дорожной сетью: {e}")
        site.roads_result = None


def preview_site(params: dict[str, Any]) -> dict[str, Any]:
    """Сформировать предпросмотр участка для Этапа 1 (Посадка и ориентация).

    Возвращает интерактивную карту Leaflet с transform-ручками для прямого
    перетаскивания и поворота контура, БЕЗ корпусов и секций.
    """
    config = get_config()
    try:
        site, selected_norm, parcel_region_name, parcel_district_name, parcel_address, config = (
            _create_site_from_params(params, config)
        )
    except PkkNotFoundError as exc:
        return {"success": False, "error": str(exc)}

    # Подготовка SVG контура
    b_minx, b_miny, b_maxx, b_maxy = site.boundary.bounds
    pad_m = 15.0
    minx, miny, maxx, maxy = b_minx - pad_m, b_miny - pad_m, b_maxx + pad_m, b_maxy + pad_m
    svg_w, svg_h = 1000, 700

    dx = maxx - minx
    dy = maxy - miny
    pad_svg = 40.0  # Должен точно совпадать с pad=40 в geom_to_svg_path
    svg_scale = min((svg_w - 2 * pad_svg) / dx, (svg_h - 2 * pad_svg) / dy) if dx > 0 and dy > 0 else 1.0
    svg_ox = pad_svg + ((svg_w - 2 * pad_svg) - dx * svg_scale) / 2
    svg_oy = pad_svg + ((svg_h - 2 * pad_svg) - dy * svg_scale) / 2

    site_path = geom_to_svg_path(site.boundary, minx, miny, maxx, maxy, svg_w, svg_h)
    buildable_path = (
        geom_to_svg_path(site.buildable_area, minx, miny, maxx, maxy, svg_w, svg_h)
        if site.buildable_area
        else ""
    )
    red_lines = [
        geom_to_svg_path(rl, minx, miny, maxx, maxy, svg_w, svg_h)
        for rl in getattr(site, "red_lines", [])
    ]
    zouit_paths = [
        geom_to_svg_path(zp, minx, miny, maxx, maxy, svg_w, svg_h)
        for zp in getattr(site, "zouit_polygons", [])
        if zp and not zp.is_empty
    ]

    # Дороги и урбан-блоки
    roads_result = getattr(site, "roads_result", None)
    roads_corridor_path = ""
    roads_buffer_path = ""
    user_corridor_path = ""
    user_buffer_path = ""
    roads_centerlines = []
    sub_blocks_paths = []
    if roads_result:
        if roads_result.roads_polygon and not roads_result.roads_polygon.is_empty:
            roads_corridor_path = geom_to_svg_path(roads_result.roads_polygon, minx, miny, maxx, maxy, svg_w, svg_h)
        if getattr(roads_result, "buffer_polygon", None) and not roads_result.buffer_polygon.is_empty:
            roads_buffer_path = geom_to_svg_path(roads_result.buffer_polygon, minx, miny, maxx, maxy, svg_w, svg_h)
        user_roads_poly = getattr(roads_result, "user_roads_polygon", None)
        if user_roads_poly and not user_roads_poly.is_empty:
            user_corridor_path = geom_to_svg_path(user_roads_poly, minx, miny, maxx, maxy, svg_w, svg_h)
        user_buf_poly = getattr(roads_result, "user_buffer_polygon", None)
        if user_buf_poly and not user_buf_poly.is_empty:
            user_buffer_path = geom_to_svg_path(user_buf_poly, minx, miny, maxx, maxy, svg_w, svg_h)
        roads_centerlines = [
            geom_to_svg_path(cl, minx, miny, maxx, maxy, svg_w, svg_h)
            for cl in getattr(roads_result, "centerlines", [])
            if not cl.is_empty
        ]
        sub_blocks_data = [
            {
                "index": idx + 1,
                "area_sqm": round(sb.area, 1),
                "area_ha": round(sb.area / 10000.0, 2),
                "path": geom_to_svg_path(sb, minx, miny, maxx, maxy, svg_w, svg_h),
                "centroid_svg": list(geom_centroid_svg(sb, minx, miny, maxx, maxy, svg_w, svg_h)),
                "centroid": [round(sb.centroid.x, 2), round(sb.centroid.y, 2)],
            }
            for idx, sb in enumerate(getattr(roads_result, "sub_blocks", []))
            if not sb.is_empty
        ]
        sub_blocks_paths = [b["path"] for b in sub_blocks_data]

    # Leaflet HTML с interactive_transform=True и БЕЗ зданий
    try:
        leaflet_html = generate_leaflet_map_html(
            site,
            buildings=None,
            tep=None,
            height=640,
            show_sections=False,
            interactive_transform=True,
        )
    except Exception as e:
        leaflet_html = f"<!-- Leaflet Preview Error: {e} -->"

    viewer_3d_html = ""
    try:
        viewer_3d_data = build_3d_geojson_data(site, buildings=None, tep=None)
        if params.get("include_3d_html"):
            viewer_3d_html = generate_3d_viewer_html(
                site,
                buildings=None,
                tep=None,
                height="640px",
                default_basemap="light",
                standalone=False,
            )
    except Exception as e:
        viewer_3d_data = None
        viewer_3d_html = f"<!-- 3D Preview Error: {e} -->"

    geo_lat, geo_lon = site.geo_center if site.geo_center else (57.161069, 65.674079)
    msk_zone_str = str(
        (getattr(site, "cad_info", None) or {}).get("detected_msk")
        or params.get("msk_zone")
        or ""
    )
    zone_name, norm_hours, zone_label = resolve_sanpin_insolation_zone(
        geo_lat,
        region_name=parcel_region_name,
        msk_zone=msk_zone_str,
    )
    insolation_zone_meta = {
        "zone_name": zone_name,
        "norm_hours": norm_hours,
        "label": zone_label,
    }
    yandex_maps_url = f"https://yandex.ru/maps/?pt={geo_lon:.6f},{geo_lat:.6f}&z=16&l=map"
    pkk_url = f"https://pkk.rosreestr.ru/#/search/{geo_lat:.6f},{geo_lon:.6f}/16"

    return {
        "stage": 1,
        "site_locked": False,
        "id": f"preview_{int(math.floor(math.sin(site.area) * 100000))}",
        "label": f"{parcel_region_name} · Этап 1: Посадка",
        "cadastral_number": site.cadastral_number,
        "region_name": parcel_region_name,
        "district_name": parcel_district_name,
        "address": parcel_address,
        "norm_name": selected_norm.name,
        "insolation_zone": insolation_zone_meta,
        "site_rotation": round(site.rotation_deg, 1),
        "site_area_sqm": round(site.area, 1),
        "site_area_ha": round(site.area / 10000.0, 2),
        "buildable_area_sqm": round(site.buildable_area.area, 1) if site.buildable_area else 0,
        "geo_center": {"lat": round(geo_lat, 6), "lon": round(geo_lon, 6)},
        "georef_source": getattr(site, "georef_source", ""),
        "base_offset": list(getattr(site, "base_offset", (0.0, 0.0))),
        "cad_info": getattr(site, "cad_info", None),
        "vertices_count": _get_geom_vertices_count(site.boundary),
        "site_dimensions": [
            round(site.boundary.bounds[2] - site.boundary.bounds[0], 1),
            round(site.boundary.bounds[3] - site.boundary.bounds[1], 1),
        ],
        "yandex_maps_url": yandex_maps_url,
        "pkk_url": pkk_url,
        "svg_viewbox": f"0 0 {svg_w} {svg_h}",
        "svg_meta": {
            "minx": minx,
            "miny": miny,
            "maxx": maxx,
            "maxy": maxy,
            "scale": svg_scale,
            "ox": svg_ox,
            "oy": svg_oy,
            "width": svg_w,
            "height": svg_h,
        },
        "site_path": site_path,
        "boundary_coords": list(site.boundary.exterior.coords) if hasattr(site.boundary, "exterior") else [],
        "buildable_path": buildable_path,
        "red_lines_paths": red_lines,
        "zouit_paths": zouit_paths,
        "zouit_info": getattr(site, "zouit_info", []),
        "roads": {
            "corridor_path": roads_corridor_path,
            "buffer_path": roads_buffer_path,
            "user_corridor_path": user_corridor_path,
            "user_buffer_path": user_buffer_path,
            "centerlines_paths": roads_centerlines,
            "sub_blocks_paths": sub_blocks_paths,
            "sub_blocks_data": sub_blocks_data if roads_result else [],
            "sub_blocks_count": len(sub_blocks_paths),
            "area_sqm": roads_result.roads_area_sqm if roads_result else 0.0,
            "buffer_area_sqm": getattr(roads_result, "buffer_area_sqm", 0.0) if roads_result else 0.0,
            "length_m": roads_result.roads_length_m if roads_result else 0.0,
            "road_setback": getattr(roads_result, "road_setback", 4.0) if roads_result else 4.0,
            "roads_items": getattr(roads_result, "roads_items", []) if roads_result else [],
            "roads_geojson": getattr(roads_result, "roads_geojson", {"type": "FeatureCollection", "features": []}) if roads_result else {"type": "FeatureCollection", "features": []},
        },
        "optimization_note": "",
        "leaflet_html": leaflet_html,
        "viewer_3d_html": viewer_3d_html,
        "viewer_3d_data": viewer_3d_data,
        "buildings": [],
        "sections": [],
        "tep": {
            "gfa": 0,
            "residential_area": 0,
            "commercial_area": 0,
            "building_area": 0,
            "bcr": 0.0,
            "far": 0.0,
            "apartments_total": 0,
            "population": 0,
            "parking_required": 0,
            "green_area": round(site.area * 0.25),
        },
    }


def run_pipeline(params: dict[str, Any]) -> dict[str, Any]:
    """Запустить полный расчет застройки по параметрам интерфейса (Этап 2)."""
    global _LAST_STATE

    if params.get("stage") == 1 or params.get("preview_only") is True:
        return preview_site(params)

    set_optimization_progress({"active": True, "percent": 5})

    config = get_config()
    library = get_library()

    section_overrides = params.get("section_overrides") or {}
    if section_overrides and isinstance(section_overrides, dict):
        for s_id, s_ovr in section_overrides.items():
            s_obj = library.get_by_id(s_id)
            if s_obj and isinstance(s_ovr, dict):
                if "min_floors" in s_ovr:
                    val = int(s_ovr["min_floors"])
                    s_obj.min_floors = max(1, val)
                if "max_floors" in s_ovr:
                    val = int(s_ovr["max_floors"])
                    s_obj.max_floors = max(s_obj.min_floors, val)

    try:
        site, selected_norm, parcel_region_name, parcel_district_name, parcel_address, config = (
            _create_site_from_params(params, config)
        )
    except PkkNotFoundError as exc:
        return {"success": False, "error": str(exc)}

    # 4. Конфигурация расстановки (жестко фиксируем STREET_FRONT)
    typology = "STREET_FRONT"
    courtyard_orientation = params.get("courtyard_orientation", "STREET")
    variable_insolation = bool(params.get("variable_insolation", True))
    cascade_floors = bool(params.get("cascade_floors", True))
    asymmetric_wings = bool(params.get("asymmetric_wings", True))
    min_wing_floors = int(params.get("min_wing_floors", 8))
    allow_towers_in_mixed = bool(params.get("allow_towers_in_mixed", True))
    max_sections = int(params.get("max_sections", 8))
    preferred_sections = params.get("preferred_section_ids") or None
    floor_height = float(params.get("floor_height", config.get("floor_height", 3.0)))
    max_building_height_m = float(params.get("max_building_height_m", config.get("max_building_height_m", 0.0) or 0.0))
    raw_target_floors = params.get("target_floors")
    if raw_target_floors not in (None, ""):
        target_floors = int(raw_target_floors)
    elif max_building_height_m and max_building_height_m > 0:
        target_floors = min(
            50,
            max(1, 1 + int((max_building_height_m - 4.2) // 3.0))
            if max_building_height_m >= 4.2
            else max(1, int(max_building_height_m // floor_height)),
        )
    else:
        target_floors = 14

    urban_block_size = float(params.get("urban_block_size", 100.0))
    internal_road_width = float(params.get("internal_road_width", 16.0))
    perimeter_layout_style = params.get("perimeter_layout_style", "U_SHAPE")
    max_bcr = float(config["max_bcr"]) if config.get("max_bcr") is not None else None
    # Отключаем ограничение по FAR: плотность лимитируется только max_bcr и H_max
    config["max_far"] = 999.0
    max_far = None
    fire_gap_end_to_end = float(params.get("fire_gap_end_to_end", config.get("fire_gap_end_to_end", 10.0)))
    fire_gap_parallel = float(params.get("fire_gap_parallel", config.get("fire_gap_parallel", 18.0)))
    if params.get("building_gap") not in (None, ""):
        fire_gap_parallel = float(params["building_gap"])
        fire_gap_end_to_end = max(6.0, min(fire_gap_parallel, 10.0))
    only_ground_parking = bool(params.get("only_ground_parking", False)) or (params.get("parking_type") in ("ground", "only_ground", "surface"))
    car_free_courtyard = bool(params.get("car_free_courtyard", True))
    allow_parking_in_zouit = bool(params.get("allow_parking_in_zouit", False))
    entry_points = params.get("entry_points") or []
    dom_rf_preset = params.get("dom_rf_preset") or params.get("dom_rf_model")
    if dom_rf_preset in ("none", "", "null", False, "default"):
        dom_rf_preset = None

    max_f_from_h = target_floors
    if max_building_height_m and max_building_height_m > 0:
        max_f_from_h = int(max_building_height_m // floor_height)
        target_floors = min(target_floors, max_f_from_h)
    if dom_rf_preset:
        from src.standards.dom_rf import get_dom_rf_model
        dom_cfg = get_dom_rf_model(dom_rf_preset)
        target_floors = min(target_floors, dom_cfg.accent_floors_max)
        max_f_from_h = min(max_f_from_h, dom_cfg.accent_floors_max)

    enforce_street_wall = bool(params.get("enforce_street_wall", False))
    enforce_facade_limits = bool(params.get("enforce_facade_limits", False))
    enforce_skyline = bool(params.get("enforce_skyline", False))

    v1_max_bcr = min(max_bcr, 0.35) if max_bcr is not None else 0.35
    v1_floors = min(8, max_f_from_h)
    placement_cfg = PlacementConfig(
        target_floors=v1_floors,
        max_sections_per_building=max_sections,
        typology=typology,
        courtyard_orientation=courtyard_orientation,
        variable_insolation=variable_insolation,
        cascade_floors=cascade_floors,
        asymmetric_wings=asymmetric_wings,
        min_wing_floors=min(v1_floors, min_wing_floors),
        floor_height=floor_height,
        max_building_height_m=max_building_height_m if max_building_height_m > 0 else None,
        allow_towers_in_mixed=allow_towers_in_mixed,
        preferred_section_ids=preferred_sections,
        urban_block_size=urban_block_size,
        internal_road_width=internal_road_width,
        perimeter_layout_style=perimeter_layout_style,
        max_bcr=v1_max_bcr,
        max_far=max_far,
        fire_gap_end_to_end=fire_gap_end_to_end,
        fire_gap_parallel=fire_gap_parallel,
        only_ground_parking=False,
        dom_rf_preset=dom_rf_preset,
        enforce_street_wall=enforce_street_wall,
        enforce_facade_limits=enforce_facade_limits,
        enforce_skyline=enforce_skyline,
        car_free_courtyard=car_free_courtyard,
        urban_courtyard=True,
        courtyard_base_floors_min=min(5, max_f_from_h),
        courtyard_base_floors_max=v1_floors,
        courtyard_dominant_floors=min(9, max_f_from_h),
    )

    # 5. Режимы генерации
    gen_mode = params.get("gen_mode", "fixed")
    opt_note = ""

    # ── Параметры контроля инсоляции СанПиН 1.2.3685-21 ──────────────────────
    insol_params = params.get("insolation", {}) or {}
    insol_enabled = bool(insol_params.get("enabled", params.get("enable_insolation", True)))
    site_lat, site_lon = site.geo_center if site.geo_center else (56.85, 53.20)
    msk_zone_str = str(
        (getattr(site, "cad_info", None) or {}).get("detected_msk")
        or params.get("msk_zone")
        or ""
    )
    zone_name, norm_hours, zone_label = resolve_sanpin_insolation_zone(
        site_lat,
        region_name=parcel_region_name,
        msk_zone=msk_zone_str,
    )
    insolation_zone_meta = {
        "zone_name": zone_name,
        "norm_hours": norm_hours,
        "label": zone_label,
    }
    insol_norm_hours = norm_hours
    insol_allow_interm = bool(insol_params.get("allow_intermittent", params.get("insolation_allow_intermittent", True)))
    insol_include_surr = bool(insol_params.get("include_surroundings", params.get("insolation_include_surroundings", True)))
    insol_default_surr_h = float(insol_params.get("default_surrounding_height", params.get("default_surrounding_height", 15.0)))
    insol_grid_step = float(insol_params.get("grid_step_m", params.get("insolation_grid_step", 3.0)))
    insol_auto_cascade = bool(insol_params.get("auto_cascade_reduction", params.get("insolation_auto_cascade", True)))
    surr_height_overrides = params.get("surrounding_height_overrides", {}) or {}

    surrounding_buildings_list = []
    if insol_include_surr and site.geo_center:
        lat, lon = site.geo_center
        if abs(lat) > 1.0 and abs(lon) > 1.0:
            try:
                from src.geo.osm_surroundings import get_surrounding_buildings
                minx_s, miny_s, maxx_s, maxy_s = site.boundary.bounds
                half_diag_s = 0.5 * math.hypot(maxx_s - minx_s, maxy_s - miny_s)
                surr_radius = round(max(220.0, min(650.0, half_diag_s + 150.0))) if half_diag_s > 220.0 else 220.0
                surr_fc = get_surrounding_buildings(lat, lon, radius_m=surr_radius)
                surrounding_buildings_list = surr_fc.get("features", [])
            except Exception as e:
                print(f"Ошибка загрузки окружения для инсоляции: {e}")

    if site.geo_center:
        geo_lat, geo_lon = site.geo_center
        if abs(geo_lat) > 1.0 and abs(geo_lon) > 1.0:
            try:
                from shapely.geometry import shape as shapely_shape
                from src.core.geo_utils import transform_geometry_to_metric
                from src.geo.osm_surroundings import get_surrounding_roads

                roads_fc = get_surrounding_roads(geo_lat, geo_lon, radius_m=300.0)
                metric_lines = []
                for feat in (roads_fc or {}).get("features", []):
                    geom_dict = feat.get("geometry")
                    if not geom_dict or geom_dict.get("type") not in ("LineString", "MultiLineString"):
                        continue
                    shp = shapely_shape(geom_dict)
                    if shp and not shp.is_empty:
                        m_shp = transform_geometry_to_metric(shp, geo_lat, geo_lon)
                        if m_shp and not m_shp.is_empty:
                            metric_lines.append(m_shp)
                if metric_lines:
                    site.external_roads_metric = unary_union(metric_lines)
            except Exception as e:
                print(f"Ошибка загрузки внешних дорог OSM: {e}")

    from src.core.insolation import InsolationCalculator, InsolationReport

    insol_calc = InsolationCalculator(
        site_lat=site_lat,
        site_lon=site_lon,
        required_hours=norm_hours,
        grid_step_m=insol_grid_step,
        surrounding_buildings=surrounding_buildings_list if insol_include_surr else None,
        default_surrounding_height=insol_default_surr_h,
        surrounding_height_overrides=surr_height_overrides,
        allow_intermittent=insol_allow_interm,
        site_boundary=site.boundary,
    )

    def _calibrate_for_insolation(b_list: list[Building]) -> tuple[list[Building], InsolationReport]:
        """Проверить инсоляцию, заменить меридиональные секции с затененным фасадом и при необходимости каскадно понизить этажи."""
        if not b_list:
            rep = insol_calc.calculate_masterplan_insolation([], include_surroundings=insol_include_surr, compute_surrounding_heatmap=False)
            return b_list, rep

        rep = insol_calc.calculate_masterplan_insolation(b_list, include_surroundings=insol_include_surr, compute_surrounding_heatmap=False)
        if not insol_enabled:
            return b_list, rep

        # 1. СанПиН 1.2.3685-21 п. 164: Защита меридиональных секций (М-тип)
        # Меридиональная секция состоит из односторонних квартир и обязана инсолироваться с ОБОИХ продольных фасадов.
        # Если хотя бы один продольный фасад затенен стоящим рядом зданием OSM или корпусом (< 60% соответствия),
        # заменяем секцию на универсальную/широтную (Ш1 / Ш2), у которой сквозные двусторонние квартиры (распашонки).
        active_h_max = max_building_height_m if max_building_height_m > 0 else None
        universal_pool = [
            st for st in library.get_all()
            if (getattr(st, "is_latitudinal", False) or getattr(st, "is_universal", False) or not getattr(st, "is_meridian", False))
            and st.category.upper() in ("UNIVERSAL", "MIDDLE", "END")
            and is_section_compatible_with_height(st, active_h_max)
        ]

        sec_points_map: dict[tuple[str, int], list[Any]] = {}
        for p in rep.facade_points:
            sec_points_map.setdefault((p.building_id, p.section_index), []).append(p)

        m_modified = False
        rechecked_buildings = list(b_list)

        def _replace_sec_in_building(b_obj: Building, s_idx: int, chosen_pool: list[Any]) -> list[PlacedSection]:
            s_tgt = b_obj.sections[s_idx]
            w_old = s_tgt.section_type.width
            w_new = sum(c.width for c in chosen_pool)
            delta = w_new - w_old
            ang_r = math.radians(s_tgt.angle)
            ux, uy = math.cos(ang_r), math.sin(ang_r)
            delta_x = ux * delta
            delta_y = uy * delta

            start_x = s_tgt.x - ux * (w_old / 2.0)
            start_y = s_tgt.y - uy * (w_old / 2.0)

            corners_idx = [i for i, sec in enumerate(b_obj.sections) if getattr(sec.section_type, "category", "").upper() == "CORNER"]
            is_u_shape = len(corners_idx) >= 2 and corners_idx[0] == 0 and corners_idx[1] > 0

            res = []
            for i in range(s_idx):
                res.append(b_obj.sections[i])

            cur_x, cur_y = start_x, start_y
            for st_i in chosen_pool:
                nf = clamp_section_floors(st_i, s_tgt.floors, max_building_height_m=active_h_max)
                if is_section_compatible_with_height(st_i, active_h_max):
                    nf = max(st_i.min_floors, nf)
                cx = cur_x + ux * st_i.width / 2.0
                cy = cur_y + uy * st_i.width / 2.0
                res.append(PlacedSection(
                    section_type=st_i,
                    x=round(cx, 4),
                    y=round(cy, 4),
                    angle=s_tgt.angle,
                    floors=nf,
                    is_flipped=s_tgt.is_flipped,
                    floor_height=s_tgt.floor_height,
                    ground_floor_height=s_tgt.ground_floor_height,
                ))
                cur_x += ux * st_i.width
                cur_y += uy * st_i.width

            if is_u_shape:
                c2_idx = corners_idx[1]
                c2_sec = b_obj.sections[c2_idx]
                if s_idx < c2_idx:
                    for i in range(s_idx + 1, c2_idx):
                        sec = b_obj.sections[i]
                        res.append(PlacedSection(
                            section_type=sec.section_type,
                            x=round(sec.x + delta_x, 4),
                            y=round(sec.y + delta_y, 4),
                            angle=sec.angle,
                            floors=sec.floors,
                            is_flipped=sec.is_flipped,
                            floor_height=sec.floor_height,
                            ground_floor_height=sec.ground_floor_height,
                        ))
                    res.append(PlacedSection(
                        section_type=c2_sec.section_type,
                        x=round(c2_sec.x + delta_x, 4),
                        y=round(c2_sec.y + delta_y, 4),
                        angle=c2_sec.angle,
                        floors=c2_sec.floors,
                        is_flipped=c2_sec.is_flipped,
                        floor_height=c2_sec.floor_height,
                        ground_floor_height=c2_sec.ground_floor_height,
                    ))
                    for i in range(c2_idx + 1, len(b_obj.sections)):
                        sec = b_obj.sections[i]
                        d_c1 = (sec.x - b_obj.sections[0].x) * ux + (sec.y - b_obj.sections[0].y) * uy
                        d_c2 = (sec.x - c2_sec.x) * ux + (sec.y - c2_sec.y) * uy
                        shift = abs(d_c2) < abs(d_c1)
                        dx = delta_x if shift else 0.0
                        dy = delta_y if shift else 0.0
                        res.append(PlacedSection(
                            section_type=sec.section_type,
                            x=round(sec.x + dx, 4),
                            y=round(sec.y + dy, 4),
                            angle=sec.angle,
                            floors=sec.floors,
                            is_flipped=sec.is_flipped,
                            floor_height=sec.floor_height,
                            ground_floor_height=sec.ground_floor_height,
                        ))
                else:
                    for i in range(s_idx + 1, len(b_obj.sections)):
                        sec = b_obj.sections[i]
                        res.append(PlacedSection(
                            section_type=sec.section_type,
                            x=round(sec.x + delta_x, 4),
                            y=round(sec.y + delta_y, 4),
                            angle=sec.angle,
                            floors=sec.floors,
                            is_flipped=sec.is_flipped,
                            floor_height=sec.floor_height,
                            ground_floor_height=sec.ground_floor_height,
                        ))
            else:
                for i in range(s_idx + 1, len(b_obj.sections)):
                    sec = b_obj.sections[i]
                    res.append(PlacedSection(
                        section_type=sec.section_type,
                        x=round(sec.x + delta_x, 4),
                        y=round(sec.y + delta_y, 4),
                        angle=sec.angle,
                        floors=sec.floors,
                        is_flipped=sec.is_flipped,
                        floor_height=sec.floor_height,
                        ground_floor_height=sec.ground_floor_height,
                    ))
            return res

        def _validate_replacement_building(cand_b: Building, others: list[Building]) -> bool:
            fp = cand_b.footprint
            if fp is None or fp.is_empty:
                return False
            if getattr(site, "buildable_area", None) is not None and not site.buildable_area.is_empty:
                if not site.buildable_area.buffer(0.5).contains(fp):
                    return False
            for ob in others:
                if ob.footprint and not ob.footprint.is_empty and fp.intersects(ob.footprint):
                    return False
            return True

        def _choose_lat_replacement(s_tgt: PlacedSection) -> list[Any] | None:
            if not universal_pool:
                return None
            w_orig = s_tgt.section_type.width
            valid_cands = [
                c for c in universal_pool
                if c.min_floors <= s_tgt.floors <= c.max_floors
                and is_section_compatible_with_height(c, active_h_max)
            ]
            if not valid_cands:
                valid_cands = [c for c in universal_pool if is_section_compatible_with_height(c, active_h_max)]
            if not valid_cands:
                return None
            if w_orig >= 38.0:
                c_sh2 = [c for c in valid_cands if "sh2" in c.id]
                return (c_sh2 * 2)[:2] if c_sh2 else (valid_cands * 2)[:2]
            best_single = min(valid_cands, key=lambda c: abs(c.width - w_orig))
            if abs(best_single.width - w_orig) > 2.5:
                return None
            return [best_single]

        def _exclude_section_from_building(b_obj: Building, s_idx: int) -> list[Building]:
            left = b_obj.sections[:s_idx]
            right = b_obj.sections[s_idx + 1:]
            typ = getattr(b_obj, "typology", "STREET_FRONT")
            out: list[Building] = []
            if left:
                out.append(Building(sections=list(left), typology=typ))
            if right:
                out.append(Building(sections=list(right), typology=typ))
            return out

        def _fix_meridians_strict(curr_list: list[Building], curr_rep: InsolationReport) -> tuple[list[Building], InsolationReport]:
            from src.core.placement import angle_to_horizontal, MIN_MERIDIAN_INSOLATION_ANGLE_DEG

            work_list = list(curr_list)
            work_rep = curr_rep

            for _ in range(3):
                failing = insol_calc.check_meridian_long_facades(work_list, work_rep)
                if not failing:
                    break

                # Шаг 1: пробуем понизить этажность затеняющих соседей (для меридиональных секций)
                lowered_any = False
                sec_pts_map: dict[tuple[str, int], list[Any]] = {}
                for p in work_rep.facade_points:
                    sec_pts_map.setdefault((p.building_id, p.section_index), []).append(p)

                for b_i, s_i, r1, r2 in failing:
                    if b_i >= len(work_list) or s_i >= len(work_list[b_i].sections):
                        continue
                    s = work_list[b_i].sections[s_i]
                    if angle_to_horizontal(s.angle) <= MIN_MERIDIAN_INSOLATION_ANGLE_DEG:
                        continue
                    ang_rad = math.radians(s.angle)
                    n_long_x, n_long_y = -math.sin(ang_rad), math.cos(ang_rad)
                    if r1 < 1.0 and r2 < 1.0:
                        dirs = [(n_long_x, n_long_y), (-n_long_x, -n_long_y)]
                    elif r1 < 1.0:
                        dirs = [(n_long_x, n_long_y)]
                    else:
                        dirs = [(-n_long_x, -n_long_y)]

                    for fnx, fny in dirs:
                        for ob_i, ob in enumerate(work_list):
                            ob_secs = list(ob.sections)
                            ob_changed = False
                            for os_i, os_sec in enumerate(ob_secs):
                                if ob_i == b_i and os_i == s_i:
                                    continue
                                vx, vy = os_sec.x - s.x, os_sec.y - s.y
                                dist_sq = vx * vx + vy * vy
                                if dist_sq > 65.0 * 65.0 or dist_sq < 1.0:
                                    continue
                                along = vx * fnx + vy * fny
                                cross = abs(vx * (-fny) + vy * fnx)
                                if along <= 8.0 or cross > 28.0:
                                    continue
                                o_min_f = getattr(os_sec.section_type, "min_floors", 1) or 1
                                if os_sec.floors > o_min_f:
                                    drop = 4 if (os_sec.floors - o_min_f) >= 4 else (os_sec.floors - o_min_f)
                                    ob_secs[os_i] = PlacedSection(
                                        section_type=os_sec.section_type,
                                        x=os_sec.x, y=os_sec.y, angle=os_sec.angle,
                                        floors=max(o_min_f, os_sec.floors - drop),
                                        is_flipped=os_sec.is_flipped,
                                        floor_height=os_sec.floor_height,
                                        ground_floor_height=os_sec.ground_floor_height,
                                    )
                                    ob_changed = True
                                    lowered_any = True
                            if ob_changed:
                                work_list[ob_i] = Building(sections=ob_secs, typology=getattr(ob, "typology", "STREET_FRONT"))

                if lowered_any:
                    work_rep = insol_calc.calculate_masterplan_insolation(
                        work_list, include_surroundings=insol_include_surr, compute_surrounding_heatmap=False
                    )
                    failing = insol_calc.check_meridian_long_facades(work_list, work_rep)
                    if not failing:
                        break

                # Шаг 2: для оставшихся проблемных М-секций — замена на Ш/универсальную или исключение секции
                failing_by_b: dict[int, list[int]] = {}
                for b_i, s_i, _, _ in failing:
                    failing_by_b.setdefault(b_i, []).append(s_i)

                next_list: list[Building] = []
                modified_struct = False
                for b_i, b_obj in enumerate(work_list):
                    if b_i not in failing_by_b:
                        next_list.append(b_obj)
                        continue
                    curr_b = b_obj
                    # Обрабатываем с конца, чтобы сдвиг индексов не ломал предыдущие
                    for s_i in sorted(set(failing_by_b[b_i]), reverse=True):
                        if curr_b is None or s_i >= len(curr_b.sections):
                            continue
                        s_tgt = curr_b.sections[s_i]
                        chosen = _choose_lat_replacement(s_tgt)
                        replaced_ok = False
                        if chosen:
                            new_secs = _replace_sec_in_building(curr_b, s_i, chosen)
                            cand_b = Building(sections=new_secs, typology=getattr(curr_b, "typology", "STREET_FRONT"))
                            others = [x for idx_x, x in enumerate(work_list) if idx_x != b_i]
                            if _validate_replacement_building(cand_b, others):
                                curr_b = cand_b
                                replaced_ok = True
                                modified_struct = True
                        has_corner = any(
                            getattr(s.section_type, "category", "").upper() == "CORNER"
                            for s in curr_b.sections
                        )
                        is_urban_ct = bool(getattr(placement_cfg, "urban_courtyard", False))
                        if not replaced_ok and not has_corner and not is_urban_ct:
                            split_bs = _exclude_section_from_building(curr_b, s_i)
                            modified_struct = True
                            if len(split_bs) == 1:
                                curr_b = split_bs[0]
                            elif len(split_bs) > 1:
                                next_list.extend(split_bs[:-1])
                                curr_b = split_bs[-1]
                            else:
                                curr_b = None
                    if curr_b is not None and curr_b.sections:
                        next_list.append(curr_b)

                if not modified_struct:
                    break
                work_list = next_list
                if not work_list:
                    work_rep = insol_calc.calculate_masterplan_insolation(
                        [], include_surroundings=insol_include_surr, compute_surrounding_heatmap=False
                    )
                    break
                work_rep = insol_calc.calculate_masterplan_insolation(
                    work_list, include_surroundings=insol_include_surr, compute_surrounding_heatmap=False
                )

            return work_list, work_rep

        b_list, rep = _fix_meridians_strict(b_list, rep)
        if not b_list:
            return b_list, rep

        has_building_deficit = False
        for b_i, b in enumerate(b_list):
            b_id = f"b{b_i + 1}"
            b_pts = [p for p in rep.facade_points if p.building_id == b_id]
            if b_pts:
                b_ratio = sum(1 for p in b_pts if p.is_compliant) / len(b_pts)
                if b_ratio < 0.75:
                    has_building_deficit = True
                    break
        if not has_building_deficit and insol_calc.check_meridian_long_facades(b_list, rep):
            has_building_deficit = True

        if (rep.compliance_rate_percent >= 80.0 and not has_building_deficit) or not insol_auto_cascade:
            return b_list, rep

        curr_b = b_list
        best_b = b_list
        best_rep = rep

        for _ in range(2):
            shaded_sec_keys = set()
            for p in rep.facade_points:
                if not p.is_compliant:
                    shaded_sec_keys.add((p.building_id, p.section_index))

            shaded_coords = []
            for b_i, b in enumerate(curr_b):
                b_id = f"b{b_i + 1}"
                for s_i, s in enumerate(b.sections):
                    if (b_id, s_i) in shaded_sec_keys:
                        shaded_coords.append((s.x, s.y))

            modified = False
            calibrated_buildings = []
            for b_i, b in enumerate(curr_b):
                b_id = f"b{b_i + 1}"
                new_secs = []
                for s_i, s in enumerate(b.sections):
                    min_f = getattr(s.section_type, "min_floors", 1) or 1
                    is_shading = bool(shaded_coords) and (
                        (b_id, s_i) not in shaded_sec_keys
                        and any(
                            (s.y < (sc_y - 3.0) and abs(s.x - sc_x) < 55.0 and math.hypot(s.x - sc_x, s.y - sc_y) < 85.0)
                            for sc_x, sc_y in shaded_coords
                        )
                    )
                    if is_shading and s.floors > min_f:
                        drop = 2 if (s.floors - min_f) >= 2 else 1
                        new_f = max(min_f, s.floors - drop)
                        if new_f != s.floors:
                            modified = True
                        new_secs.append(PlacedSection(
                            section_type=s.section_type,
                            x=s.x, y=s.y, angle=s.angle,
                            floors=new_f,
                            is_flipped=s.is_flipped,
                            floor_height=s.floor_height,
                            ground_floor_height=s.ground_floor_height,
                        ))
                    else:
                        new_secs.append(s)
                calibrated_buildings.append(Building(sections=new_secs, typology=getattr(b, "typology", "LINEAR")))

            if not modified:
                break

            curr_b = calibrated_buildings
            new_rep = insol_calc.calculate_masterplan_insolation(curr_b, include_surroundings=insol_include_surr, compute_surrounding_heatmap=False)
            if new_rep.compliance_rate_percent > best_rep.compliance_rate_percent:
                best_b = curr_b
                best_rep = new_rep
                rep = new_rep
                if best_rep.compliance_rate_percent >= 75.0 and not insol_calc.check_meridian_long_facades(best_b, best_rep):
                    break

        best_b, best_rep = _fix_meridians_strict(best_b, best_rep)
        return best_b, best_rep

    def _calibrate_for_ground_parking(target_site: Site, b_list: list[Building], norm: Any) -> list[Building]:
        """Калибровка под наземную парковку отключена по требованиям MVP: корпуса не сокращаются."""
        return b_list

    def _generate_buildings_for_site(target_site: Site, p_cfg: PlacementConfig) -> list[Building]:
        eng = PlacementEngine(target_site, library, config)
        res = eng.generate(p_cfg)
        return _calibrate_for_ground_parking(target_site, res, selected_norm)

    set_optimization_progress({"percent": 15})
    if gen_mode == "fixed":
        buildings = _generate_buildings_for_site(site, placement_cfg)
        tep = calculate_tep(site, buildings, config)

    elif gen_mode == "target":
        target_metric = params.get("target_metric", "far")
        target_val = float(params.get("target_value", 1.5))
        target_tep = {}
        if target_metric == "far":
            target_tep["target_far"] = target_val
        elif target_metric == "apts":
            target_tep["target_apartments"] = int(target_val)
        else:
            target_tep["target_gfa"] = float(target_val)

        optimizer = Optimizer(site, library, config, base_placement_config=placement_cfg)
        result = optimizer.optimize_for_target(target_tep)
        buildings = _calibrate_for_ground_parking(site, result.buildings, selected_norm)
        tep = calculate_tep(site, buildings, config)

    elif gen_mode == "maximize":
        respect_norms = bool(params.get("respect_norms", True))
        explore_all_typs = bool(params.get("explore_all_typologies", False))
        explore_angles = bool(params.get("explore_angles", True))
        optimizer = Optimizer(site, library, config, base_placement_config=placement_cfg)

        set_optimization_progress({
            "active": True,
            "step": 0,
            "total": 24,
            "percent": 5,
            "message": "Запуск поиска лучшей расстановки по закону...",
            "best_gfa": 0.0,
            "best_floors": 0,
        })

        try:
            result = optimizer.optimize_maximize(
                respect_normatives=respect_norms,
                explore_typologies=explore_all_typs,
                explore_angles=explore_angles,
                progress_callback=set_optimization_progress,
            )
        finally:
            set_optimization_progress({"active": False, "percent": 100})

        buildings = _calibrate_for_ground_parking(site, result.buildings, selected_norm)
        tep = calculate_tep(site, buildings, config)
        opt_note = getattr(result, "note", "")
        if hasattr(result, "floors") and result.floors:
            target_floors = result.floors
        typology = "STREET_FRONT"
        if hasattr(result, "angle") and result.angle is not None:
            # result.angle - это оптимальный угол посадки корпусов (placement_angle).
            # Границы участка (site.rotation_deg) остаются нетронутыми!
            placement_cfg.placement_angle = result.angle

    else:
        engine = PlacementEngine(site, library, config)
        raw_b = engine.generate(placement_cfg)
        buildings = _calibrate_for_ground_parking(site, raw_b, selected_norm)
        tep = calculate_tep(site, buildings, config)

    def _run_insolation_and_surroundings(b_list: list[Building]) -> tuple[list[Building], InsolationReport]:
        """Откалибровать по инсоляции и рассчитать влияние на окружающую застройку."""
        calibrated_b, rep = _calibrate_for_insolation(b_list)
        if insol_enabled and insol_include_surr and rep and insol_calc.surrounding_raw_items:
            try:
                surr_impact = insol_calc.calculate_surrounding_impact(calibrated_b)
                rep.surrounding_impact = surr_impact
                rep.surrounding_facets = getattr(insol_calc, "_surrounding_facets", [])
                if surr_impact and surr_impact.get("critical_violations_count", 0) > 0:
                    rep.warnings.append(
                        f"Внимание: затенение проектом снизило инсоляцию ниже норм СанПиН в {surr_impact['critical_violations_count']} точках окружающей застройки."
                    )
            except Exception as e:
                logger.warning(f"Ошибка расчета влияния на окружение: {e}")
        return calibrated_b, rep

    # 6. Баланс территории и машиномест
    set_optimization_progress({"percent": 28})
    buildings, v1_insol = _run_insolation_and_surroundings(buildings)
    tep = calculate_tep(site, buildings, config)

    balance: TerritoryBalanceResult = calculate_territory_balance(
        site.area,
        tep.building_area,
        tep.population,
        tep.residential_area,
        tep.apartments_total,
        selected_norm,
        buildings=buildings,
        only_ground_parking=only_ground_parking,
        car_free_courtyard=car_free_courtyard,
    )
    checks = check_normatives(tep, config)

    # Вариант 1 (Квартальный среднеэтажный / Top-1 по закону)
    v1_name = "Максимум по закону (Top-1)" if gen_mode == "maximize" else "Квартальный среднеэтажный"
    v1_tag = "Победитель" if gen_mode == "maximize" else "Среднеэтажный"
    var1 = _package_single_variant(
        site, buildings, tep, balance, checks, selected_norm,
        parcel_region_name, parcel_district_name, parcel_address,
        opt_note, typology, v1_floors,
        variant_id="var_1", variant_name=v1_name, variant_tag=v1_tag,
        allow_parking_in_zouit=allow_parking_in_zouit,
        insolation_report=v1_insol,
        surrounding_height_overrides=surr_height_overrides,
        entry_points=entry_points,
        dom_rf_preset=dom_rf_preset,
        car_free_courtyard=car_free_courtyard,
    )

    # Вариант 2 (Квартальный с акцентами)
    set_optimization_progress({"percent": 42})
    v2_floors = min(9, max_f_from_h)
    v2_dom_floors = min(17, max_f_from_h)
    v2_cfg = PlacementConfig(
        target_floors=v2_floors,
        max_sections_per_building=max_sections,
        typology="STREET_FRONT",
        courtyard_orientation=courtyard_orientation,
        variable_insolation=True,
        cascade_floors=True,
        asymmetric_wings=asymmetric_wings,
        min_wing_floors=min(v2_floors, 6),
        floor_height=floor_height,
        max_building_height_m=max_building_height_m if max_building_height_m > 0 else None,
        allow_towers_in_mixed=True,
        preferred_section_ids=preferred_sections,
        urban_block_size=urban_block_size,
        internal_road_width=internal_road_width,
        perimeter_layout_style=perimeter_layout_style,
        max_bcr=max_bcr,
        max_far=max_far,
        fire_gap_end_to_end=fire_gap_end_to_end,
        fire_gap_parallel=fire_gap_parallel,
        only_ground_parking=False,
        dom_rf_preset=dom_rf_preset,
        enforce_street_wall=enforce_street_wall,
        enforce_facade_limits=enforce_facade_limits,
        enforce_skyline=enforce_skyline,
        car_free_courtyard=car_free_courtyard,
        urban_courtyard=True,
        courtyard_style="L_ACCENT",
        courtyard_base_floors_min=min(6, max_f_from_h),
        courtyard_base_floors_max=v2_floors,
        courtyard_dominant_floors=v2_dom_floors,
    )
    v2_insol = v1_insol
    try:
        v2_buildings = _generate_buildings_for_site(site, v2_cfg)
        set_optimization_progress({"percent": 55})
        v2_buildings, v2_insol = _run_insolation_and_surroundings(v2_buildings)
        set_optimization_progress({"percent": 68})
        v2_tep = calculate_tep(site, v2_buildings, config)
        v2_balance = calculate_territory_balance(
            site.area,
            v2_tep.building_area,
            v2_tep.population,
            v2_tep.residential_area,
            v2_tep.apartments_total,
            selected_norm,
            buildings=v2_buildings,
            only_ground_parking=only_ground_parking,
            car_free_courtyard=car_free_courtyard,
        )
        v2_checks = check_normatives(v2_tep, config)
        var2 = _package_single_variant(
            site, v2_buildings, v2_tep, v2_balance, v2_checks, selected_norm,
            parcel_region_name, parcel_district_name, parcel_address,
            "Квартальная застройка 6–9 эт. с угловыми акцентами до 17 эт.", "STREET_FRONT", v2_dom_floors,
            variant_id="var_2", variant_name="Квартальный с акцентами", variant_tag="С акцентами",
            allow_parking_in_zouit=allow_parking_in_zouit,
            insolation_report=v2_insol,
            surrounding_height_overrides=surr_height_overrides,
            entry_points=entry_points,
            dom_rf_preset=dom_rf_preset,
            car_free_courtyard=car_free_courtyard,
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"Ошибка расчета Варианта 2: {e}")
        v2_buildings, v2_tep, v2_balance = buildings, tep, balance
        var2 = dict(var1)
        var2["variant_id"] = "var_2"
        var2["variant_name"] = "Квартальный с акцентами"
        var2["variant_tag"] = "С акцентами"

    # Вариант 3 (Квартальный высотный)
    set_optimization_progress({"percent": 75})
    v3_floors = min(9, max_f_from_h)
    v3_dom_floors = max_f_from_h
    v3_cfg = PlacementConfig(
        target_floors=v3_floors,
        max_sections_per_building=max_sections,
        typology="STREET_FRONT",
        courtyard_orientation=courtyard_orientation,
        variable_insolation=True,
        cascade_floors=True,
        asymmetric_wings=asymmetric_wings,
        min_wing_floors=min(v3_floors, 7),
        floor_height=floor_height,
        max_building_height_m=max_building_height_m if max_building_height_m > 0 else None,
        allow_towers_in_mixed=True,
        preferred_section_ids=preferred_sections,
        urban_block_size=urban_block_size,
        internal_road_width=internal_road_width,
        perimeter_layout_style=perimeter_layout_style,
        max_bcr=max_bcr,
        max_far=max_far,
        fire_gap_end_to_end=fire_gap_end_to_end,
        fire_gap_parallel=fire_gap_parallel,
        only_ground_parking=False,
        dom_rf_preset=dom_rf_preset,
        enforce_street_wall=enforce_street_wall,
        enforce_facade_limits=enforce_facade_limits,
        enforce_skyline=enforce_skyline,
        car_free_courtyard=car_free_courtyard,
        urban_courtyard=True,
        courtyard_style="TOWER_FRONT",
        courtyard_base_floors_min=min(7, max_f_from_h),
        courtyard_base_floors_max=v3_floors,
        courtyard_dominant_floors=v3_dom_floors,
    )
    v3_insol = v1_insol
    try:
        v3_buildings = _generate_buildings_for_site(site, v3_cfg)
        set_optimization_progress({"percent": 84})
        v3_buildings, v3_insol = _run_insolation_and_surroundings(v3_buildings)
        set_optimization_progress({"percent": 94})
        v3_tep = calculate_tep(site, v3_buildings, config)
        v3_balance = calculate_territory_balance(
            site.area,
            v3_tep.building_area,
            v3_tep.population,
            v3_tep.residential_area,
            v3_tep.apartments_total,
            selected_norm,
            buildings=v3_buildings,
            only_ground_parking=only_ground_parking,
            car_free_courtyard=car_free_courtyard,
        )
        v3_checks = check_normatives(v3_tep, config)
        var3 = _package_single_variant(
            site, v3_buildings, v3_tep, v3_balance, v3_checks, selected_norm,
            parcel_region_name, parcel_district_name, parcel_address,
            "Квартальная застройка 7–9 эт. с высотными доминантами до H_max", "STREET_FRONT", v3_dom_floors,
            variant_id="var_3", variant_name="Квартальный высотный", variant_tag="Высотный",
            allow_parking_in_zouit=allow_parking_in_zouit,
            insolation_report=v3_insol,
            surrounding_height_overrides=surr_height_overrides,
            entry_points=entry_points,
            dom_rf_preset=dom_rf_preset,
            car_free_courtyard=car_free_courtyard,
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"Ошибка расчета Варианта 3: {e}")
        v3_buildings, v3_tep, v3_balance = buildings, tep, balance
        var3 = dict(var1)
        var3["variant_id"] = "var_3"
        var3["variant_name"] = "Квартальный высотный"
        var3["variant_tag"] = "Высотный"

    # Сохраняем состояние для экспорта
    set_optimization_progress({"active": False, "percent": 100})
    _LAST_STATE["site"] = site
    _LAST_STATE["buildings"] = buildings
    _LAST_STATE["tep"] = tep
    _LAST_STATE["config"] = config
    _LAST_STATE["balance"] = balance
    _LAST_STATE["insolation_report"] = v1_insol
    _LAST_STATE["_variants_cache"] = [
        {"site": site, "buildings": buildings, "tep": tep, "balance": balance, "insolation_report": v1_insol},
        {"site": site, "buildings": v2_buildings, "tep": v2_tep, "balance": v2_balance, "insolation_report": v2_insol},
        {"site": site, "buildings": v3_buildings, "tep": v3_tep, "balance": v3_balance, "insolation_report": v3_insol},
    ]
    _LAST_STATE["active_variant_index"] = 0

    var1["insolation_zone"] = insolation_zone_meta
    var2["insolation_zone"] = insolation_zone_meta
    var3["insolation_zone"] = insolation_zone_meta

    # Важно: создаем независимую копию var1 до добавления списка variants, чтобы исключить циклическую ссылку в JSON
    var1_clean = dict(var1)
    var1["variants"] = [var1_clean, var2, var3]
    var1["active_variant_index"] = 0
    _LAST_STATE["last_result"] = var1
    return var1


def _package_single_variant(
    site: Site,
    buildings: list[Building],
    tep: TEP,
    balance: TerritoryBalanceResult,
    checks: dict[str, Any],
    selected_norm: Any,
    parcel_region_name: str,
    parcel_district_name: str,
    parcel_address: str,
    opt_note: str,
    typology: str,
    target_floors: int,
    variant_id: str = "var_1",
    variant_name: str = "Сбалансированный",
    variant_tag: str = "Целевой",
    allow_parking_in_zouit: bool = False,
    insolation_report: Any | None = None,
    surrounding_height_overrides: dict[str, float] | None = None,
    entry_points: list[Any] | None = None,
    dom_rf_preset: str | None = None,
    car_free_courtyard: bool | None = None,
) -> dict[str, Any]:
    """Сформировать сериализуемый словарь данных для конкретного варианта застройки."""
    b_minx, b_miny, b_maxx, b_maxy = site.boundary.bounds
    pad_m = 15.0
    minx, miny, maxx, maxy = b_minx - pad_m, b_miny - pad_m, b_maxx + pad_m, b_maxy + pad_m
    svg_w, svg_h = 1000, 700

    dx = maxx - minx
    dy = maxy - miny
    pad_svg = 40.0  # Должен точно совпадать с pad=40 в geom_to_svg_path
    svg_scale = min((svg_w - 2 * pad_svg) / dx, (svg_h - 2 * pad_svg) / dy) if dx > 0 and dy > 0 else 1.0
    svg_ox = pad_svg + ((svg_w - 2 * pad_svg) - dx * svg_scale) / 2
    svg_oy = pad_svg + ((svg_h - 2 * pad_svg) - dy * svg_scale) / 2

    site_path = geom_to_svg_path(site.boundary, minx, miny, maxx, maxy, svg_w, svg_h)
    buildable_path = geom_to_svg_path(site.buildable_area, minx, miny, maxx, maxy, svg_w, svg_h) if site.buildable_area else ""
    red_lines = [geom_to_svg_path(rl, minx, miny, maxx, maxy, svg_w, svg_h) for rl in getattr(site, "red_lines", [])]
    zouit_paths = [
        geom_to_svg_path(zp, minx, miny, maxx, maxy, svg_w, svg_h)
        for zp in getattr(site, "zouit_polygons", [])
        if zp and not zp.is_empty
    ]

    # Дорожная сеть и под-блоки
    roads_result = getattr(site, "roads_result", None)
    roads_corridor_path = ""
    roads_buffer_path = ""
    user_corridor_path = ""
    user_buffer_path = ""
    roads_centerlines = []
    sub_blocks_paths = []
    roads_area_sqm = 0.0
    roads_buffer_area_sqm = 0.0
    roads_length_m = 0.0

    if roads_result:
        if roads_result.roads_polygon and not roads_result.roads_polygon.is_empty:
            roads_corridor_path = geom_to_svg_path(roads_result.roads_polygon, minx, miny, maxx, maxy, svg_w, svg_h)
        if getattr(roads_result, "buffer_polygon", None) and not roads_result.buffer_polygon.is_empty:
            roads_buffer_path = geom_to_svg_path(roads_result.buffer_polygon, minx, miny, maxx, maxy, svg_w, svg_h)
        user_roads_poly = getattr(roads_result, "user_roads_polygon", None)
        if user_roads_poly and not user_roads_poly.is_empty:
            user_corridor_path = geom_to_svg_path(user_roads_poly, minx, miny, maxx, maxy, svg_w, svg_h)
        user_buf_poly = getattr(roads_result, "user_buffer_polygon", None)
        if user_buf_poly and not user_buf_poly.is_empty:
            user_buffer_path = geom_to_svg_path(user_buf_poly, minx, miny, maxx, maxy, svg_w, svg_h)
        roads_centerlines = [
            geom_to_svg_path(cl, minx, miny, maxx, maxy, svg_w, svg_h)
            for cl in getattr(roads_result, "centerlines", [])
            if not cl.is_empty
        ]
        sub_blocks_data = [
            {
                "index": idx + 1,
                "area_sqm": round(sb.area, 1),
                "area_ha": round(sb.area / 10000.0, 2),
                "path": geom_to_svg_path(sb, minx, miny, maxx, maxy, svg_w, svg_h),
                "centroid_svg": list(geom_centroid_svg(sb, minx, miny, maxx, maxy, svg_w, svg_h)),
                "centroid": [round(sb.centroid.x, 2), round(sb.centroid.y, 2)],
            }
            for idx, sb in enumerate(getattr(roads_result, "sub_blocks", []))
            if not sb.is_empty
        ]
        sub_blocks_paths = [b["path"] for b in sub_blocks_data]
        roads_area_sqm = roads_result.roads_area_sqm
        roads_buffer_area_sqm = getattr(roads_result, "buffer_area_sqm", 0.0)
        roads_length_m = roads_result.roads_length_m

    # Автоматическая трассировка пожарных проездов по СП 4.13130.2020
    fire_roads_path = ""
    fire_turnarounds_path = ""
    fire_centerlines_paths = []
    fire_res = None
    try:
        from src.core.fire_safety import FireAccessEngine
        fire_engine = FireAccessEngine()
        fire_res = fire_engine.generate_fire_routes(
            site,
            buildings,
            include_turnarounds=True,
            entry_points=entry_points,
        )
        if fire_res.fire_lanes_polygon and not fire_res.fire_lanes_polygon.is_empty:
            fire_roads_path = geom_to_svg_path(fire_res.fire_lanes_polygon, minx, miny, maxx, maxy, svg_w, svg_h)
        if fire_res.turnarounds_polygon and not fire_res.turnarounds_polygon.is_empty:
            fire_turnarounds_path = geom_to_svg_path(fire_res.turnarounds_polygon, minx, miny, maxx, maxy, svg_w, svg_h)
        fire_centerlines_paths = [
            geom_to_svg_path(cl, minx, miny, maxx, maxy, svg_w, svg_h)
            for cl in fire_res.centerlines
            if not cl.is_empty
        ]
    except Exception as ex:
        print(f"Ошибка трассировки пожарных проездов: {ex}")

    # ── Трассировка парковочных пространств (СП 113.13330 / «Двор без машин») ──
    parking_bays_path = ""
    parking_slots_paths = []
    parking_res = None
    try:
        from src.core.parking_layout import generate_parking_layout
        ground_target = getattr(balance.parking, "ground_capacity", 0) if balance and balance.parking else 0
        is_car_free = getattr(balance.parking, "car_free_courtyard", True) if balance and balance.parking else True
        parking_res = generate_parking_layout(
            site=site,
            buildings=buildings,
            target_spaces=ground_target,
            car_free_courtyard=is_car_free,
            fire_lanes_poly=fire_res.fire_lanes_polygon if fire_res else None,
            allow_parking_in_zouit=allow_parking_in_zouit,
            roads_poly=roads_result.roads_polygon if roads_result else None,
            road_centerlines=roads_result.centerlines if roads_result else None,
            roads_buffer=roads_result.buffer_polygon if roads_result else None,
        )
        if parking_res.bays_polygon and not parking_res.bays_polygon.is_empty:
            parking_bays_path = geom_to_svg_path(parking_res.bays_polygon, minx, miny, maxx, maxy, svg_w, svg_h)
        for s in parking_res.slots:
            slot_p = geom_to_svg_path(s.polygon, minx, miny, maxx, maxy, svg_w, svg_h)
            if slot_p:
                parking_slots_paths.append(slot_p)
    except Exception as ex:
        print(f"Ошибка генерации парковок: {ex}")

    # ── Санитарные разрывы стоянок и площадки ТКО (СанПиН 2.2 и 2.1) ──────────
    waste_sites_data = []
    waste_radius_paths = []
    parking_buffer_10m_path = ""
    parking_buffer_15m_path = ""
    parking_impact_path = ""
    san_res = None
    try:
        from src.core.sanitary_norms import SanitaryNormsEngine
        san_engine = SanitaryNormsEngine()
        fire_poly = fire_res.fire_lanes_polygon if fire_res else None
        pop_num = getattr(tep, "population", 1000) or 1000
        san_res = san_engine.analyze_site(
            site=site,
            buildings=buildings,
            population=pop_num,
            fire_lanes=fire_poly,
            parking_bays_poly=parking_res.bays_polygon if parking_res else None,
        )
        for ws in san_res.waste_sites:
            ws_path = geom_to_svg_path(ws.polygon, minx, miny, maxx, maxy, svg_w, svg_h)
            rad_circle = ws.centroid.buffer(ws.service_radius_m)
            rad_path = geom_to_svg_path(rad_circle, minx, miny, maxx, maxy, svg_w, svg_h)
            waste_radius_paths.append(rad_path)
            waste_sites_data.append({
                "id": ws.id,
                "path": ws_path,
                "containers": ws.containers_count,
                "distance_to_windows": ws.distance_to_nearest_window_m,
                "is_compliant": ws.is_compliant,
                "note": ws.note,
            })
        if san_res.parking_forbidden_buffer_10m and not san_res.parking_forbidden_buffer_10m.is_empty:
            parking_buffer_10m_path = geom_to_svg_path(san_res.parking_forbidden_buffer_10m, minx, miny, maxx, maxy, svg_w, svg_h)
        if san_res.parking_forbidden_buffer_15m and not san_res.parking_forbidden_buffer_15m.is_empty:
            parking_buffer_15m_path = geom_to_svg_path(san_res.parking_forbidden_buffer_15m, minx, miny, maxx, maxy, svg_w, svg_h)
        if getattr(san_res, "parking_impact_buffer_10m", None) and not san_res.parking_impact_buffer_10m.is_empty:
            parking_impact_path = geom_to_svg_path(san_res.parking_impact_buffer_10m, minx, miny, maxx, maxy, svg_w, svg_h)
    except Exception as ex:
        print(f"Ошибка санитарного анализа: {ex}")

    category_labels = {
        "MIDDLE": "Рядовая",
        "CORNER": "Угловая",
        "END": "Торцевая",
        "TOWER": "Точечная (башня)",
        "UNIVERSAL": "Широтная",
    }
    category_colors = {
        "MIDDLE": "#538db2",
        "CORNER": "#c5a35b",
        "END": "#8d9f6b",
        "TOWER": "#924ff7",
        "UNIVERSAL": "#c5a35b",
    }

    buildings_data = []
    sections_data = []
    section_counter = 0

    for b_idx, b in enumerate(buildings):
        b_id = f"b{b_idx + 1}"
        b_name = f"Дом Д{b_idx + 1}"
        b_path = geom_to_svg_path(b.footprint, minx, miny, maxx, maxy, svg_w, svg_h)
        b_cx, b_cy = geom_centroid_svg(b.footprint, minx, miny, maxx, maxy, svg_w, svg_h)

        buildings_data.append({
            "id": b_id,
            "name": b_name,
            "typology": getattr(b, "typology", None),
            "floors": b.floors,
            "min_floors": b.min_floors,
            "max_floors": b.max_floors,
            "sections_count": len(b.sections),
            "total_gfa": round(b.total_gfa),
            "building_area": round(b.total_building_area),
            "apartments_total": sum(b.total_apartments.values()),
            "apartments": b.total_apartments,
            "path": b_path,
            "cx": b_cx,
            "cy": b_cy,
        })

        for s_idx, s in enumerate(b.sections):
            section_counter += 1
            s_id = f"sec_{section_counter}"
            s_label = f"Д{b_idx + 1} · С{s_idx + 1}"
            s_path = geom_to_svg_path(s.footprint, minx, miny, maxx, maxy, svg_w, svg_h)
            s_cx, s_cy = geom_centroid_svg(s.footprint, minx, miny, maxx, maxy, svg_w, svg_h)
            cat = s.section_type.category.upper()
            st_apts = s.get_apartments()

            sections_data.append({
                "id": s_id,
                "label": s_label,
                "building_id": b_id,
                "building_name": b_name,
                "section_index": s_idx + 1,
                "type_id": s.section_type.id,
                "type_name": s.section_type.name,
                "section_code": getattr(s.section_type, "section_code", "") or "",
                "has_bim": bool(getattr(s.section_type, "has_bim_model", getattr(s.section_type, "has_bim", False))),
                "category": cat,
                "category_label": category_labels.get(cat, cat),
                "category_color": category_colors.get(cat, "#798392"),
                "floors": s.floors,
                "height_m": round(s.height, 1),
                "width": s.section_type.width,
                "depth": s.section_type.depth,
                "footprint_area": round(s.footprint.area, 1),
                "gfa": round(s.gfa),
                "elevators": getattr(s.section_type, "elevators", 1),
                "commercial_ground": getattr(s.section_type, "has_commercial_ground", False),
                "apartments_total": sum(st_apts.values()),
                "apartments": st_apts,
                "path": s_path,
                "cx": s_cx,
                "cy": s_cy,
            })

    try:
        leaflet_html = generate_leaflet_map_html(site, buildings, tep, height=640, show_sections=True)
    except Exception as e:
        leaflet_html = f"<!-- Leaflet: {e} -->"

    try:
        viewer_3d_data = build_3d_geojson_data(
            site,
            buildings,
            tep,
            parking_slots=parking_res.slots if parking_res else None,
            insolation_report=insolation_report,
            surrounding_height_overrides=surrounding_height_overrides,
            fire_res=fire_res,
        )
        # Studio передает viewer_3d_data через postMessage в готовый viewer_3d.html (iframe)
        # Исключение дублирования 2.3 MB HTML-строки снижает размер JSON с 18 МБ до 1.2 МБ
        viewer_3d_html = ""
    except Exception as e:
        viewer_3d_data = None
        viewer_3d_html = f"<!-- 3D: {e} -->"

    geo_lat, geo_lon = site.geo_center if site.geo_center else (57.161069, 65.674079)
    yandex_maps_url = f"https://yandex.ru/maps/?pt={geo_lon:.6f},{geo_lat:.6f}&z=16&l=map"
    pkk_url = f"https://pkk.rosreestr.ru/#/search/{geo_lat:.6f},{geo_lon:.6f}/16"

    dom_rf_audit_data = None
    try:
        from src.standards.dom_rf import evaluate_dom_rf_compliance
        target_model = dom_rf_preset if dom_rf_preset else "medium_rise"
        is_cfc = car_free_courtyard if car_free_courtyard is not None else (
            getattr(balance.parking, "car_free_courtyard", True) if balance and balance.parking else True
        )
        audit_res = evaluate_dom_rf_compliance(
            site,
            buildings,
            tep,
            model_id=target_model,
            car_free_courtyard=is_cfc,
        )
        dom_rf_audit_data = {
            "model_id": audit_res.model_id,
            "model_name": audit_res.model_name,
            "score_percent": audit_res.overall_score_percent,
            "quality_index_percent": audit_res.quality_index_percent,
            "overall_score_percent": audit_res.overall_score_percent,
            "is_compliant": audit_res.is_compliant,
            "max_facade_length_m": audit_res.max_facade_length_m,
            "is_facade_length_compliant": audit_res.is_facade_length_compliant,
            "courtyard_ratio_dh": audit_res.courtyard_ratio_dh,
            "is_courtyard_ratio_compliant": audit_res.is_courtyard_ratio_compliant,
            "accent_share_percent": audit_res.accent_share_percent,
            "is_accent_share_compliant": audit_res.is_accent_share_compliant,
            "recommendations": audit_res.recommendations,
            **audit_res.to_dict(),
        }
    except Exception as ex:
        print(f"Ошибка аудита ДОМ.РФ: {ex}")

    return {
        "stage": 2,
        "site_locked": True,
        "variant_id": variant_id,
        "variant_name": variant_name,
        "variant_tag": variant_tag,
        "id": f"gen_{variant_id}_{int(math.floor(math.sin(target_floors) * 100000))}",
        "label": f"{parcel_region_name} · {variant_name}",
        "cadastral_number": site.cadastral_number,
        "region_name": parcel_region_name,
        "district_name": parcel_district_name,
        "address": parcel_address,
        "norm_name": selected_norm.name,
        "typology": typology,
        "floors": target_floors,
        "target_floors": target_floors,
        "site_rotation": round(site.rotation_deg, 1),
        "building_placement_angle": round(float(getattr(buildings[0].sections[0], "angle", 0.0) if buildings and buildings[0].sections else 0.0), 1),
        "site_area_sqm": round(site.area, 1),
        "site_area_ha": round(site.area / 10000.0, 2),
        "buildable_area_sqm": round(site.buildable_area.area, 1) if site.buildable_area else 0,
        "geo_center": {"lat": round(geo_lat, 6), "lon": round(geo_lon, 6)},
        "georef_source": getattr(site, "georef_source", ""),
        "base_offset": list(getattr(site, "base_offset", (0.0, 0.0))),
        "cad_info": getattr(site, "cad_info", None),
        "vertices_count": _get_geom_vertices_count(site.boundary),
        "site_dimensions": [
            round(site.boundary.bounds[2] - site.boundary.bounds[0], 1),
            round(site.boundary.bounds[3] - site.boundary.bounds[1], 1),
        ],
        "yandex_maps_url": yandex_maps_url,
        "pkk_url": pkk_url,
        "svg_viewbox": f"0 0 {svg_w} {svg_h}",
        "svg_meta": {
            "minx": minx,
            "miny": miny,
            "maxx": maxx,
            "maxy": maxy,
            "scale": svg_scale,
            "ox": svg_ox,
            "oy": svg_oy,
            "width": svg_w,
            "height": svg_h,
        },
        "site_path": site_path,
        "boundary_coords": list(site.boundary.exterior.coords) if hasattr(site.boundary, "exterior") else [],
        "buildable_path": buildable_path,
        "red_lines_paths": red_lines,
        "zouit_paths": zouit_paths,
        "zouit_info": getattr(site, "zouit_info", []),
        "roads": {
            "corridor_path": roads_corridor_path,
            "buffer_path": roads_buffer_path,
            "user_corridor_path": user_corridor_path,
            "user_buffer_path": user_buffer_path,
            "centerlines_paths": roads_centerlines,
            "sub_blocks_paths": sub_blocks_paths,
            "sub_blocks_data": sub_blocks_data if roads_result else [],
            "sub_blocks_count": len(sub_blocks_paths),
            "area_sqm": roads_area_sqm,
            "buffer_area_sqm": roads_buffer_area_sqm,
            "length_m": roads_length_m,
            "road_setback": getattr(roads_result, "road_setback", 4.0) if roads_result else 4.0,
            "roads_items": getattr(roads_result, "roads_items", []) if roads_result else [],
            "roads_geojson": getattr(roads_result, "roads_geojson", {"type": "FeatureCollection", "features": []}) if roads_result else {"type": "FeatureCollection", "features": []},
        },
        "fire_safety": {
            "fire_roads_path": fire_roads_path,
            "fire_turnarounds_path": fire_turnarounds_path,
            "fire_centerlines_paths": fire_centerlines_paths,
            "total_area_sqm": fire_res.total_area_sqm if fire_res else 0.0,
            "turnarounds_area_sqm": fire_res.turnarounds_area_sqm if fire_res else 0.0,
            "total_length_m": fire_res.total_length_m if fire_res else 0.0,
            "is_compliant": fire_res.is_compliant if fire_res else True,
            "issues": fire_res.issues if fire_res else [],
            "building_checks": fire_res.building_checks if fire_res else [],
        },
        "sanitary": {
            "waste_sites": waste_sites_data,
            "waste_radius_paths": waste_radius_paths,
            "parking_buffer_10m_path": parking_buffer_10m_path,
            "parking_buffer_15m_path": parking_buffer_15m_path,
            "parking_impact_path": parking_impact_path,
            "min_parking_distance_to_windows_m": getattr(san_res, "min_parking_distance_to_windows_m", 10.5) if san_res else 10.5,
            "total_containers": san_res.total_containers_count if san_res else 0,
            "waste_coverage_pct": san_res.waste_coverage_pct if san_res else 100.0,
            "waste_is_compliant": san_res.waste_is_compliant if san_res else True,
            "waste_issues": san_res.waste_issues if san_res else [],
            "parking_is_compliant": san_res.parking_is_compliant if san_res else True,
            "parking_issues": san_res.parking_issues if san_res else [],
            "summary_notes": san_res.summary_notes if san_res else [],
        },
        "parking_layout": {
            "bays_path": parking_bays_path,
            "slots_paths": parking_slots_paths,
            "slots_count": parking_res.slots_count if parking_res else 0,
            "car_free_courtyard": parking_res.car_free_courtyard if parking_res else True,
            "courtyard_slots_count": parking_res.courtyard_slots_count if parking_res else 0,
            "perimeter_slots_count": parking_res.perimeter_slots_count if parking_res else 0,
        },
        "optimization_note": opt_note,
        "viewer_3d_html": viewer_3d_html,
        "viewer_3d_data": viewer_3d_data,
        "tep": {
            "gfa": round(tep.total_gfa),
            "residential_area": round(tep.residential_area),
            "commercial_area": round(getattr(tep, "commercial_area", 0) or (tep.total_gfa - tep.residential_area)),
            "building_area": round(tep.building_area),
            "bcr": round(tep.bcr, 3),
            "far": round(tep.far, 2),
            "apartments_total": tep.apartments_total,
            "apartments_breakdown": {
                "studio": tep.apartments_studio,
                "1k": tep.apartments_1k,
                "2k": tep.apartments_2k,
                "3k": tep.apartments_3k,
                "4k": tep.apartments_4k,
            },
            "population": tep.population,
            "parking_required": balance.parking.required_total,
            "parking_required_guest": balance.parking.required_guest,
            "parking_required_resident": balance.parking.required_resident,
            "parking_ground": balance.parking.ground_capacity,
            "parking_guest_ground": balance.parking.guest_ground_placed,
            "parking_resident_ground": balance.parking.resident_ground_placed,
            "parking_ground_area": round(balance.parking.ground_area),
            "parking_underground": balance.parking.underground_deficit,
            "parking_underground_area_est": round(balance.parking.underground_area_est),
            "underground_levels": getattr(balance.parking, "underground_levels", 1),
            "only_ground_parking": getattr(balance.parking, "only_ground_parking", False),
            "car_free_courtyard": getattr(balance.parking, "car_free_courtyard", True),
            "parking_norm_met": getattr(balance.parking, "parking_norm_met", True),
            "stylobate_area": round(getattr(balance, "stylobate_area", 0.0)),
            "green_roof_area": round(getattr(balance, "green_roof_area", 0.0)),
            "effective_green_area": round(getattr(balance, "effective_green_area", 0.0)),
            "effective_green_ratio": round(getattr(balance, "effective_green_ratio", 0.0), 3),
            "playgrounds_total": round(balance.playgrounds.total),
            "playgrounds_children": round(balance.playgrounds.children),
            "playgrounds_sport": round(balance.playgrounds.sport),
            "playgrounds_relax": round(balance.playgrounds.relax),
            "playgrounds_utility": round(balance.playgrounds.utility + balance.playgrounds.waste),
            "green_area": round(getattr(tep, "green_area", site.area * 0.25)),
            "dom_rf_audit": dom_rf_audit_data,
        },
        "regional_norm_details": selected_norm.to_dict() if hasattr(selected_norm, "to_dict") else None,
        "balance_shares": {k: round(v, 1) for k, v in balance.get_structure_shares().items()},
        "warnings": balance.warnings,
        "norm_checks": {
            k: {
                "name": v["name"],
                "value": round(v["value"], 2) if isinstance(v["value"], float) else v["value"],
                "limit": round(v["limit"], 2) if isinstance(v["limit"], float) else v["limit"],
                "ok": v["ok"],
                "unit": v.get("unit", ""),
            }
            for k, v in checks.items()
        } | ({
            "insolation": {
                "name": "Инсоляция (СанПиН 1.2.3685-21)",
                "value": f"{insolation_report.compliance_rate_percent:.1f}%",
                "limit": f"≥ 75.0% ({insolation_report.required_hours:.1f} ч)",
                "ok": insolation_report.sanpin_compliant,
                "unit": "%",
            }
        } if insolation_report else {}),
        "insolation": (
            (insolation_report.to_dict() | {"surrounding_count": getattr(insolation_report, "surrounding_buildings_count", 0)})
            if insolation_report and hasattr(insolation_report, "to_dict")
            else None
        ),
        "buildings": buildings_data,
        "sections": sections_data,
        "leaflet_html": leaflet_html,
        "viewer_3d_html": viewer_3d_html,
        "dom_rf_audit": dom_rf_audit_data,
    }


def set_active_variant(index: int) -> dict[str, Any]:
    """Активировать один из 3-х рассчитанных вариантов для последующего экспорта."""
    global _LAST_STATE
    cache_list = _LAST_STATE.get("_variants_cache") or []
    if 0 <= index < len(cache_list):
        item = cache_list[index]
        _LAST_STATE["site"] = item["site"]
        _LAST_STATE["buildings"] = item["buildings"]
        _LAST_STATE["tep"] = item["tep"]
        _LAST_STATE["balance"] = item["balance"]
        _LAST_STATE["insolation_report"] = item.get("insolation_report")
        _LAST_STATE["active_variant_index"] = index
        if isinstance(_LAST_STATE.get("last_result"), dict):
            _LAST_STATE["last_result"]["active_variant_index"] = index
        return {"status": "ok", "active_variant_index": index}
    return {"status": "error", "message": "Variant not found"}


def compute_variants_matrix(params: dict[str, Any]) -> list[dict[str, Any]]:
    """Рассчитать матрицу вариантов этажности."""
    config = get_config()
    library = get_library()

    section_overrides = params.get("section_overrides") or {}
    if section_overrides and isinstance(section_overrides, dict):
        for s_id, s_ovr in section_overrides.items():
            s_obj = library.get_by_id(s_id)
            if s_obj and isinstance(s_ovr, dict):
                if "min_floors" in s_ovr:
                    val = int(s_ovr["min_floors"])
                    s_obj.min_floors = max(1, val)
                if "max_floors" in s_ovr:
                    val = int(s_ovr["max_floors"])
                    s_obj.max_floors = max(s_obj.min_floors, val)

    site, selected_norm, _, _, _, config = _create_site_from_params(params, config)

    target_floors = int(params.get("target_floors", 14))
    floor_height = float(params.get("floor_height", config.get("floor_height", 3.0)))
    max_building_height_m = float(params.get("max_building_height_m", config.get("max_building_height_m", 0.0) or 0.0))

    placement_cfg = PlacementConfig(
        target_floors=target_floors,
        floor_height=floor_height,
        max_building_height_m=max_building_height_m if max_building_height_m > 0 else None,
        typology="LINEAR" if params.get("typology") == "SECTIONAL" else params.get("typology", "AUTO"),
        courtyard_orientation=params.get("courtyard_orientation", "STREET"),
        cascade_floors=bool(params.get("cascade_floors", True)),
        asymmetric_wings=bool(params.get("asymmetric_wings", True)),
        max_sections_per_building=int(params.get("max_sections", 8)),
        urban_block_size=float(params.get("urban_block_size", 100.0)),
        internal_road_width=float(params.get("internal_road_width", 16.0)),
        perimeter_layout_style=params.get("perimeter_layout_style", "U_SHAPE"),
        max_bcr=config.get("max_bcr"),
        max_far=config.get("max_far"),
        fire_gap_end_to_end=float(params.get("fire_gap_end_to_end", config.get("fire_gap_end_to_end", 10.0))),
        fire_gap_parallel=float(params.get("fire_gap_parallel", config.get("fire_gap_parallel", 18.0))),
    )

    optimizer = Optimizer(site, library, config, base_placement_config=placement_cfg)
    cr = optimizer._get_floors_range(placement_cfg.typology)
    step = 2 if len(cr) >= 8 else 1
    f_list = list(cr)[::step]
    if cr and cr[-1] not in f_list:
        f_list.append(cr[-1])
    variants = optimizer.generate_variants(floors_range=f_list)

    matrix = []
    for v in variants:
        matrix.append({
            "floors": v.floors,
            "buildings_count": v.tep.building_count,
            "gfa": round(v.tep.total_gfa),
            "residential_area": round(v.tep.residential_area),
            "apartments_total": v.tep.apartments_total,
            "bcr": round(v.tep.bcr * 100, 1),
            "far": round(v.tep.far, 2),
            "normative_ok": v.normative_ok,
        })
    matrix.sort(key=lambda m: m["floors"])
    return matrix


def export_file_dxf(output_path: Path | str | dict[str, Any] | None = None) -> Path:
    """Экспорт DXF чертежа на основе последнего расчета или словаря варианта (var_data)."""
    global _LAST_STATE
    var_dict = None
    if isinstance(output_path, dict):
        var_dict = output_path
        output_path = None

    if var_dict is not None:
        v_id = var_dict.get("variant_id")
        cache_list = _LAST_STATE.get("_variants_cache") or []
        for idx, item in enumerate(cache_list):
            if (idx == 0 and v_id == "var_1") or (idx == 1 and v_id == "var_2") or (idx == 2 and v_id == "var_3"):
                set_active_variant(idx)
                break

    if output_path is None:
        output_path = Path("export_output.dxf")
    elif isinstance(output_path, str):
        output_path = Path(output_path)

    site = _LAST_STATE["site"]
    buildings = _LAST_STATE["buildings"]
    tep = _LAST_STATE["tep"]
    if not site or not buildings:
        raise ValueError("Сначала выполните генерацию застройки")
    return export_dxf(site, buildings, tep, output_path, restore_cad_coords=True)


def export_file_3d_html(output_path: Path | str | dict[str, Any] | None = None) -> Path:
    """Экспорт автономного 3D HTML файла."""
    global _LAST_STATE
    var_dict = None
    if isinstance(output_path, dict):
        var_dict = output_path
        output_path = None

    if var_dict is not None:
        v_id = var_dict.get("variant_id")
        cache_list = _LAST_STATE.get("_variants_cache") or []
        for idx, item in enumerate(cache_list):
            if (idx == 0 and v_id == "var_1") or (idx == 1 and v_id == "var_2") or (idx == 2 and v_id == "var_3"):
                set_active_variant(idx)
                break

    if output_path is None:
        output_path = Path("export_3d.html")
    elif isinstance(output_path, str):
        output_path = Path(output_path)

    site = _LAST_STATE["site"]
    buildings = _LAST_STATE["buildings"]
    tep = _LAST_STATE["tep"]
    insolation_report = _LAST_STATE.get("insolation_report")
    if not site or not buildings:
        raise ValueError("Сначала выполните генерацию застройки")
    return export_3d_html(
        site, buildings, tep, output_path,
        title=f"3D-застройка: {site.cadastral_number or 'Участок'}",
        default_basemap="osm",
        insolation_report=insolation_report,
    )


def export_file_geojson(output_path: Path | str | dict[str, Any] | None = None) -> Path:
    """Экспорт GeoJSON файла на основе последнего расчета или словаря варианта (var_data)."""
    global _LAST_STATE
    var_dict = None
    if isinstance(output_path, dict):
        var_dict = output_path
        output_path = None

    if var_dict is not None:
        v_id = var_dict.get("variant_id")
        cache_list = _LAST_STATE.get("_variants_cache") or []
        for idx, item in enumerate(cache_list):
            if (idx == 0 and v_id == "var_1") or (idx == 1 and v_id == "var_2") or (idx == 2 and v_id == "var_3"):
                set_active_variant(idx)
                break

    if output_path is None:
        output_path = Path("export_output.geojson")
    elif isinstance(output_path, str):
        output_path = Path(output_path)

    site = _LAST_STATE["site"]
    buildings = _LAST_STATE["buildings"]
    tep = _LAST_STATE["tep"]
    if not site or not buildings:
        raise ValueError("Сначала выполните генерацию застройки")
    export_geojson(site, buildings, tep, output_path, as_wgs84=True)
    return output_path


def generate_3d_viewer_html(
    site_or_var: Any = None,
    buildings: list[Building] | None = None,
    tep: TEP | None = None,
    **kwargs: Any,
) -> str:
    """Сгенерировать HTML-код интерактивного 3D-вьюера (поддерживает Site или var_data)."""
    if isinstance(site_or_var, dict):
        v_html = site_or_var.get("viewer_3d_html")
        if v_html and not str(v_html).startswith("<!-- 3D Preview Error"):
            return v_html
        v_id = site_or_var.get("variant_id")
        cache_list = _LAST_STATE.get("_variants_cache") or []
        for idx, item in enumerate(cache_list):
            if (idx == 0 and v_id == "var_1") or (idx == 1 and v_id == "var_2") or (idx == 2 and v_id == "var_3"):
                return _raw_generate_3d_viewer_html(item["site"], item["buildings"], item["tep"], **kwargs)
        site = _LAST_STATE.get("site")
        buildings = _LAST_STATE.get("buildings")
        tep = _LAST_STATE.get("tep")
        if site:
            return _raw_generate_3d_viewer_html(site, buildings, tep, **kwargs)
        return ""
    if site_or_var is None:
        site = _LAST_STATE.get("site")
        buildings = _LAST_STATE.get("buildings")
        tep = _LAST_STATE.get("tep")
        return _raw_generate_3d_viewer_html(site, buildings, tep, **kwargs) if site else ""
    return _raw_generate_3d_viewer_html(site_or_var, buildings, tep, **kwargs)


def export_file_report(output_path: Path | None = None) -> str:
    """Экспорт текстового отчета по ТЭП."""
    site = _LAST_STATE["site"]
    buildings = _LAST_STATE["buildings"]
    tep = _LAST_STATE["tep"]
    config = _LAST_STATE["config"] or get_config()
    balance = _LAST_STATE["balance"]
    insolation_report = _LAST_STATE.get("insolation_report")
    if not site or not buildings or not tep:
        raise ValueError("Сначала выполните генерацию застройки")
    return generate_report(
        site,
        buildings,
        tep,
        config,
        filepath=output_path,
        balance=balance,
        insolation_report=insolation_report,
    )


def export_html_report(
    output_path: Path | None = None,
    active_variant_id: str | None = None,
) -> str:
    """Экспорт автономного HTML/PDF-отчета по ТЭП и вариантам застройки."""
    last_result = _LAST_STATE.get("last_result")
    if not last_result:
        raise ValueError("Сначала выполните генерацию застройки")
    return generate_html_report(
        last_result,
        active_variant_id=active_variant_id,
        filepath=output_path,
    )


def lookup_pkk_parcel(cad_number: str) -> dict[str, Any]:
    """Запросить публичные кадастровые данные по номеру (с кешированием и умным фоллбэком)."""
    clean = (cad_number or "").strip()
    if not clean:
        return {"success": False, "error": "Не указан кадастровый номер"}

    # 1. Попытка запроса из локального кеша либо публичного слоя ПКК / НСПД
    pkk = fetch_pkk_parcel_data(clean)
    if pkk and pkk.get("coordinates_wgs84"):
        return {
            "success": True,
            "cadastral_number": pkk.get("cadastral_number") or clean,
            "points_count": pkk.get("points_count", 0),
            "area_sqm": pkk.get("area_sqm"),
            "address": pkk.get("address"),
            "coordinates_wgs84": pkk.get("coordinates_wgs84"),
            "source": "pkk_rosreestr",
            "is_pkk": True,
        }

    # 2. Проверка через get_cadastral_parcel без синтетического фоллбэка (допускаются только реальные/пресетные контуры)
    try:
        from src.core.cadastre import get_cadastral_parcel, smart_resolve_location
        from src.core.geo_utils import metric_to_wgs84_coords

        parcel = get_cadastral_parcel(clean, allow_synthetic_fallback=False)
        if parcel is None:
            return {"success": False, "error": PKK_NOT_FOUND_ERROR}

        reg_name, dist_name, norm_id, def_lat, def_lon = smart_resolve_location(clean)
        metric_pts = list(parcel.boundary_metric.exterior.coords)
        wgs_pts = metric_to_wgs84_coords(metric_pts, parcel.center_lat, parcel.center_lon).tolist()

        addr = parcel.address or f"{reg_name}, {dist_name} ({clean})"
        return {
            "success": True,
            "cadastral_number": clean,
            "points_count": len(wgs_pts),
            "area_sqm": round(parcel.area_sqm, 1),
            "address": addr,
            "coordinates_wgs84": wgs_pts,
            "source": parcel.source,
            "is_pkk": parcel.source == "pkk_rosreestr",
        }
    except Exception as ex:
        return {"success": False, "error": f"Ошибка определения кадастрового участка: {ex}"}


def parse_gpzu_table(
    text: str,
    msk_zone: str | None = None,
    expected_center: tuple[float, float] | None = None,
    region_hint: str | None = None,
    cad_num: str | None = None,
) -> dict[str, Any]:
    """Разобрать и провалидировать каталог координат ГПЗУ (поддерживает разделение на зоны)."""
    try:
        from src.core.gpzu_parser import extract_all_coordinate_tables
        zones = extract_all_coordinate_tables(text)
        coords_to_use = text
        if zones:
            boundary_candidates = [z for z in zones if z["type"] == "boundary"]
            primary_zone = max(boundary_candidates, key=lambda z: z["area_sqm"]) if boundary_candidates else max(zones, key=lambda z: z["area_sqm"])
            coords_to_use = primary_zone["coordinates_text"]

        if not region_hint and cad_num and ":" in cad_num:
            region_hint = cad_num.split(":")[0]
        if not expected_center and cad_num:
            try:
                _, _, _, c_lat, c_lon = smart_resolve_location(cad_num)
                if c_lat != 0.0 and c_lon != 0.0:
                    expected_center = (c_lat, c_lon)
            except Exception:
                pass

        site, meta = create_site_from_coordinate_table(
            coords_to_use,
            msk_zone=msk_zone,
            expected_center=expected_center,
            region_hint=region_hint,
            cad_num=cad_num,
        )
        return {
            "success": True,
            "points_count": meta["points_count"],
            "coordinates_text": coords_to_use,
            "area_sqm": meta["area_sqm"],
            "area_ha": meta["area_ha"],
            "coordinate_system": meta["coordinate_system"],
            "center": {
                "lat": round(meta["center"][0], 6),
                "lon": round(meta["center"][1], 6),
            },
            "calibrated_pkk": meta.get("calibrated_pkk", False),
            "pkk_shift_m": meta.get("pkk_shift_m", 0.0),
            "zones": zones or [],
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def process_gpzu_upload(
    file_bytes: bytes,
    filename: str,
    msk_zone: str | None = None,
) -> dict[str, Any]:
    """Разобрать загруженный файл ГПЗУ (.pdf, .xlsx, .docx, .txt) и извлечь координаты, ЗОУИТ и отступы."""
    return parse_gpzu_file(file_bytes, filename, msk_zone_override=msk_zone)
