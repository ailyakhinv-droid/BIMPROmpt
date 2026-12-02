"""Оцифрованный Стандарт комплексного развития территорий (КРТ) Минстроя РФ и ДОМ.РФ.

Реализует числовые параметры и правила проверки 3 целевых моделей городской среды:
1. Малоэтажная модель (Low-Rise): урбан-виллы, таунхаусы 2-4 эт., свободная парковая посадка.
2. Среднеэтажная модель (Medium-Rise): комфортная сомасштабная среда 5-9 эт., акценты до 12-14 эт.,
   длина фасада <= 80 м, пропорции двора D/H >= 1.2.
3. Центральная модель (Central): плотная квартальная застройка 7-9 эт., доминанты 16-25 эт. на углах,
   дворы без машин, активный уличный фронт.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Sequence

from shapely.geometry import MultiPolygon, Polygon


class DomRfTargetModel(str, Enum):
    """Целевые модели городской среды по Стандарту КРТ ДОМ.РФ."""
    LOW_RISE = "low_rise"        # Малоэтажная модель
    MEDIUM_RISE = "medium_rise"  # Среднеэтажная модель (основная)
    CENTRAL = "central"          # Центральная модель


@dataclass(frozen=True)
class DomRfModelConfig:
    """Параметры целевой модели городской среды ДОМ.РФ."""

    id: str
    name: str
    description: str
    model_type: DomRfTargetModel

    # Этажность
    base_floors_min: int = 5
    base_floors_max: int = 9
    accent_floors_max: int = 14
    max_accent_share: float = 0.15  # Доля площади застройки под акцентами (до 15%)

    # Габариты фасадов и проницаемость
    max_facade_length_m: float = 80.0     # Максимальная длина сплошного фасада без разрыва
    pedestrian_gap_width_m: float = 12.0  # Минимальная ширина пешеходного разрыва между корпусами

    # Пропорции дворовых пространств
    min_courtyard_ratio_dh: float = 1.2   # Отношение ширины двора к высоте зданий D/H >= 1.2

    # Функциональное разнообразие и уличный фронт
    min_active_front_share: float = 0.20  # Доля активных первых этажей (коммерция)
    car_free_courtyard: bool = True       # 100% «Двор без машин»

    # Плотность и землепользование
    target_bcr_max: float = 0.35          # Предельный коэффициент застройки (Кз / BCR)
    target_far_max: float = 1.8           # Предельный коэффициент плотности застройки (Кпз / FAR)
    min_green_ratio: float = 0.25         # Минимальная доля озеленения на грунте


# Справочник утвержденных целевых моделей Стандарта ДОМ.РФ
DOM_RF_MODELS: dict[str, DomRfModelConfig] = {
    "medium_rise": DomRfModelConfig(
        id="medium_rise",
        name="Среднеэтажная модель (ДОМ.РФ)",
        description="Сомасштабная человеку комфортная среда: базовый фронт 5–9 эт., акценты до 14 эт. на углах, фасады <= 80 м, двор D/H >= 1.2",
        model_type=DomRfTargetModel.MEDIUM_RISE,
        base_floors_min=5,
        base_floors_max=9,
        accent_floors_max=14,
        max_accent_share=0.15,
        max_facade_length_m=80.0,
        pedestrian_gap_width_m=12.0,
        min_courtyard_ratio_dh=1.2,
        min_active_front_share=0.20,
        car_free_courtyard=True,
        target_bcr_max=0.35,
        target_far_max=1.8,
        min_green_ratio=0.25,
    ),
    "central": DomRfModelConfig(
        id="central",
        name="Центральная модель (ДОМ.РФ)",
        description="Плотная многофункциональная квартальная среда: фронт 7–9 эт., башни-доминанты 16–25 эт., непрерывный фронт витрин",
        model_type=DomRfTargetModel.CENTRAL,
        base_floors_min=7,
        base_floors_max=9,
        accent_floors_max=25,
        max_accent_share=0.25,
        max_facade_length_m=90.0,
        pedestrian_gap_width_m=10.0,
        min_courtyard_ratio_dh=1.0,
        min_active_front_share=0.50,
        car_free_courtyard=True,
        target_bcr_max=0.45,
        target_far_max=3.2,
        min_green_ratio=0.20,
    ),
    "low_rise": DomRfModelConfig(
        id="low_rise",
        name="Малоэтажная модель (ДОМ.РФ)",
        description="Природно-интегрированная среда: урбан-виллы и таунхаусы 2–4 эт., развитые парковые пространства",
        model_type=DomRfTargetModel.LOW_RISE,
        base_floors_min=2,
        base_floors_max=4,
        accent_floors_max=5,
        max_accent_share=0.05,
        max_facade_length_m=45.0,
        pedestrian_gap_width_m=15.0,
        min_courtyard_ratio_dh=2.0,
        min_active_front_share=0.05,
        car_free_courtyard=True,
        target_bcr_max=0.25,
        target_far_max=0.8,
        min_green_ratio=0.40,
    ),
}


def get_dom_rf_model(model_id: str | None = None) -> DomRfModelConfig:
    """Получить конфигурацию модели ДОМ.РФ по идентификатору."""
    if not model_id:
        return DOM_RF_MODELS["medium_rise"]
    key = str(model_id).lower().strip()
    return DOM_RF_MODELS.get(key, DOM_RF_MODELS["medium_rise"])


@dataclass
class DomRfAuditResult:
    """Результат аудита проекта на соответствие Стандарту КРТ ДОМ.РФ."""

    model_id: str
    model_name: str
    overall_score_percent: float  # Итоговый индекс соответствия (0 - 100%)
    is_compliant: bool

    # Метрики проверки
    max_facade_length_m: float
    is_facade_length_compliant: bool

    courtyard_ratio_dh: float
    is_courtyard_ratio_compliant: bool

    accent_share_percent: float
    is_accent_share_compliant: bool

    bcr_actual: float
    is_bcr_compliant: bool

    far_actual: float
    is_far_compliant: bool

    green_ratio_actual: float
    is_green_ratio_compliant: bool

    active_front_share_percent: float
    is_active_front_compliant: bool

    recommendations: list[str] = field(default_factory=list)

    # Расширенные показатели Стандарта ДОМ.РФ и Индекса качества среды
    quality_index_percent: float = 0.0
    car_free_courtyard_actual: bool = True
    is_car_free_courtyard_compliant: bool = True
    is_courtyard_dh_compliant: bool | None = None

    def __post_init__(self) -> None:
        if self.is_courtyard_dh_compliant is None:
            self.is_courtyard_dh_compliant = self.is_courtyard_ratio_compliant
        elif not self.is_courtyard_ratio_compliant:
            self.is_courtyard_ratio_compliant = self.is_courtyard_dh_compliant

        if self.quality_index_percent == 0.0 and self.overall_score_percent > 0.0:
            self.quality_index_percent = self.overall_score_percent
        elif self.overall_score_percent == 0.0 and self.quality_index_percent > 0.0:
            self.overall_score_percent = self.quality_index_percent

    def to_dict(self) -> dict[str, Any]:
        """Сериализация результатов аудита в словарь."""
        return {
            "model_id": self.model_id,
            "model_name": self.model_name,
            "quality_index_percent": self.quality_index_percent,
            "overall_score_percent": self.overall_score_percent,
            "is_compliant": self.is_compliant,
            "max_facade_length_m": self.max_facade_length_m,
            "is_facade_length_compliant": self.is_facade_length_compliant,
            "courtyard_ratio_dh": self.courtyard_ratio_dh,
            "is_courtyard_ratio_compliant": self.is_courtyard_ratio_compliant,
            "is_courtyard_dh_compliant": self.is_courtyard_dh_compliant,
            "accent_share_percent": self.accent_share_percent,
            "is_accent_share_compliant": self.is_accent_share_compliant,
            "active_front_share_percent": self.active_front_share_percent,
            "is_active_front_compliant": self.is_active_front_compliant,
            "green_ratio_actual": self.green_ratio_actual,
            "is_green_ratio_compliant": self.is_green_ratio_compliant,
            "car_free_courtyard_actual": self.car_free_courtyard_actual,
            "is_car_free_courtyard_compliant": self.is_car_free_courtyard_compliant,
            "bcr_actual": self.bcr_actual,
            "is_bcr_compliant": self.is_bcr_compliant,
            "far_actual": self.far_actual,
            "is_far_compliant": self.is_far_compliant,
            "recommendations": self.recommendations,
        }


def evaluate_dom_rf_compliance(
    site: Any,
    buildings: Sequence[Any],
    tep: Any | None = None,
    model_id: str = "medium_rise",
    *,
    car_free_courtyard: bool | None = None,
    active_front_share: float | None = None,
    green_ratio: float | None = None,
    **kwargs: Any,
) -> DomRfAuditResult:
    """Выполнить аудит расстановки зданий на соответствие целевой модели ДОМ.РФ.

    Композитный Индекс качества среды (quality_index_percent) вычисляется по 6 ключевым критериям:
    1) Лимит длины фасада (вес 20%)
    2) Пропорции двора D/H (вес 20%)
    3) Доля акцентов 80/20 (вес 15%)
    4) Активный фронт первых этажей (вес 15%)
    5) Баланс озеленения на грунте (вес 15%)
    6) Концепция «Двор без машин» (вес 15%)
    """
    cfg = get_dom_rf_model(model_id)

    if not buildings or not site:
        return DomRfAuditResult(
            model_id=cfg.id,
            model_name=cfg.name,
            overall_score_percent=0.0,
            is_compliant=False,
            max_facade_length_m=0.0,
            is_facade_length_compliant=True,
            courtyard_ratio_dh=0.0,
            is_courtyard_ratio_compliant=True,
            accent_share_percent=0.0,
            is_accent_share_compliant=True,
            bcr_actual=0.0,
            is_bcr_compliant=True,
            far_actual=0.0,
            is_far_compliant=True,
            green_ratio_actual=0.0,
            is_green_ratio_compliant=True,
            active_front_share_percent=0.0,
            is_active_front_compliant=True,
            recommendations=["Нет данных о застройке"],
            quality_index_percent=0.0,
            car_free_courtyard_actual=True,
            is_car_free_courtyard_compliant=True,
        )

    recommendations: list[str] = []

    # 1. Лимит длины фасада (вес 20%)
    max_len = 0.0
    for b in buildings:
        fp = getattr(b, "footprint", None)
        if fp and not fp.is_empty:
            mrr = getattr(fp, "minimum_rotated_rectangle", None)
            if mrr and not mrr.is_empty and hasattr(mrr, "exterior"):
                coords = list(mrr.exterior.coords)
                side1 = math.hypot(coords[1][0] - coords[0][0], coords[1][1] - coords[0][1])
                side2 = math.hypot(coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
                b_len = max(side1, side2)
            else:
                bounds = fp.bounds
                b_len = max(bounds[2] - bounds[0], bounds[3] - bounds[1])
            max_len = max(max_len, b_len)

    is_facade_ok = max_len <= cfg.max_facade_length_m * 1.05
    if not is_facade_ok:
        recommendations.append(
            f"Длина сплошного фасада ({max_len:.1f} м) превышает лимит ДОМ.РФ ({cfg.max_facade_length_m:.0f} м). "
            f"Разделите корпус пешеходным разрывом шириной от {cfg.pedestrian_gap_width_m:.0f} м."
        )

    # 2. Пропорции дворовых пространств D/H (вес 20%)
    avg_h = sum(getattr(b, "height", 30.0) for b in buildings) / len(buildings) if buildings else 30.0
    if len(buildings) >= 2:
        dists = []
        for i in range(len(buildings)):
            for j in range(i + 1, len(buildings)):
                dists.append(buildings[i].footprint.distance(buildings[j].footprint))
        avg_d = min(dists) if dists else 30.0
    else:
        avg_d = 40.0

    observed_dh = avg_d / max(1.0, avg_h)
    is_dh_ok = observed_dh >= cfg.min_courtyard_ratio_dh * 0.90
    if not is_dh_ok:
        recommendations.append(
            f"Отношение ширины двора к высоте зданий D/H ({observed_dh:.2f}) ниже целевого {cfg.min_courtyard_ratio_dh:.1f} "
            f"(эффект тесного двора-колодца). Увеличьте дистанцию между корпусами или снизьте этажность."
        )

    # 3. Доля высотных акцентов (правило 80/20) (вес 15%)
    accent_area = 0.0
    total_area = 0.0
    for b in buildings:
        secs = getattr(b, "sections", None)
        if secs:
            for s in secs:
                s_area = getattr(getattr(s, "footprint", None), "area", 0.0)
                total_area += s_area
                if getattr(s, "floors", 0) > cfg.base_floors_max:
                    accent_area += s_area
        else:
            b_area = getattr(b, "total_building_area", 0.0) or getattr(getattr(b, "footprint", None), "area", 0.0)
            total_area += b_area
            if getattr(b, "floors", 0) > cfg.base_floors_max:
                accent_area += b_area

    accent_share = (accent_area / total_area) if total_area > 0 else 0.0
    is_accent_ok = accent_share <= cfg.max_accent_share * 1.10
    if not is_accent_ok:
        recommendations.append(
            f"Доля высотных акцентов ({accent_share * 100:.1f}%) превышает допустимые {cfg.max_accent_share * 100:.0f}% "
            f"по Стандарту ДОМ.РФ (правило сомасштабности 80/20). Снизьте этажность части секций до базовой "
            f"({cfg.base_floors_min}–{cfg.base_floors_max} эт.)."
        )

    # 4. Активный фронт первых этажей (вес 15%)
    if active_front_share is not None:
        af_share = float(active_front_share)
    elif tep and getattr(tep, "active_front_share", None) is not None:
        af_share = float(tep.active_front_share)
    elif tep and getattr(tep, "active_front_share_percent", None) is not None:
        af_share = float(tep.active_front_share_percent) / 100.0
    elif tep and getattr(tep, "commercial_area", None) is not None and getattr(tep, "building_area", 0.0) > 0:
        af_share = min(1.0, float(tep.commercial_area) / float(tep.building_area))
    else:
        comm_fp = 0.0
        tot_fp = 0.0
        for b in buildings:
            secs = getattr(b, "sections", None)
            if secs:
                for s in secs:
                    st = getattr(s, "section_type", None)
                    s_area = getattr(getattr(s, "footprint", None), "area", 0.0)
                    tot_fp += s_area
                    if getattr(st, "has_commercial_ground", False) or getattr(st, "commercial_area_ground", 0.0) > 0:
                        comm_fp += s_area
        af_share = (comm_fp / tot_fp) if tot_fp > 0 else 0.0

    is_active_front_ok = af_share >= cfg.min_active_front_share * 0.90
    if not is_active_front_ok:
        recommendations.append(
            f"Доля активного фронта первых этажей ({af_share * 100:.1f}%) ниже норматива ДОМ.РФ ({cfg.min_active_front_share * 100:.0f}%). "
            f"Предусмотрите встроенно-пристроенные коммерческие помещения на 1-х этажах вдоль основных пешеходных направлений."
        )

    # 5. Баланс озеленения на грунте (вес 15%)
    site_area = getattr(site, "area", 1.0) or 1.0
    if green_ratio is not None:
        green_ratio_actual = float(green_ratio)
    elif tep and getattr(tep, "green_ratio", None) is not None:
        green_ratio_actual = float(tep.green_ratio)
    elif tep and getattr(tep, "green_area", None) is not None and site_area > 0:
        green_ratio_actual = float(tep.green_area) / site_area
    else:
        green_ratio_actual = 0.30

    is_green_ok = green_ratio_actual >= cfg.min_green_ratio * 0.90
    if not is_green_ok:
        recommendations.append(
            f"Доля озеленения на грунте ({green_ratio_actual * 100:.1f}%) ниже стандарта ДОМ.РФ ({cfg.min_green_ratio * 100:.0f}%). "
            f"Увеличьте площадь дворовых скверов, защитных полос и посадок на открытом грунте."
        )

    # 6. Концепция «Двор без машин» (вес 15%)
    if car_free_courtyard is not None:
        car_free_actual = bool(car_free_courtyard)
    elif tep and getattr(tep, "car_free_courtyard", None) is not None:
        car_free_actual = bool(tep.car_free_courtyard)
    elif tep and getattr(tep, "territory_balance", None) is not None:
        tb = tep.territory_balance
        if getattr(tb, "courtyard_slots_count", None) is not None:
            car_free_actual = (getattr(tb, "courtyard_slots_count", 0) == 0)
        elif getattr(tb, "car_free_courtyard", None) is not None:
            car_free_actual = bool(tb.car_free_courtyard)
        else:
            car_free_actual = True
    elif getattr(site, "car_free_courtyard", None) is not None:
        car_free_actual = bool(site.car_free_courtyard)
    else:
        car_free_actual = True

    is_car_free_ok = car_free_actual if cfg.car_free_courtyard else True
    if not is_car_free_ok:
        recommendations.append(
            "Концепция «Двор без машин» нарушена: во внутреннем дворе обнаружена парковка личного автотранспорта. "
            "Перенесите парковочные места на внешний периметр или во внеуличный паркинг."
        )

    # Композитный индекс качества городской среды ДОМ.РФ (0 - 100%)
    quality_score = 0.0
    if is_facade_ok:
        quality_score += 20.0
    if is_dh_ok:
        quality_score += 20.0
    if is_accent_ok:
        quality_score += 15.0
    if is_active_front_ok:
        quality_score += 15.0
    if is_green_ok:
        quality_score += 15.0
    if is_car_free_ok:
        quality_score += 15.0

    quality_score = round(min(100.0, max(0.0, quality_score)), 1)
    is_compliant = quality_score >= 80.0

    # Дополнительные метрики плотности (BCR и FAR)
    total_fp = sum(getattr(b, "total_building_area", 0.0) or getattr(getattr(b, "footprint", None), "area", 0.0) for b in buildings)
    bcr = total_fp / site_area if site_area > 0 else 0.0
    is_bcr_ok = bcr <= cfg.target_bcr_max * 1.05
    if not is_bcr_ok:
        recommendations.append(
            f"Коэффициент застройки ({bcr:.2f}) превышает целевой ориентир ДОМ.РФ ({cfg.target_bcr_max:.2f})."
        )

    total_gfa = sum(getattr(b, "total_gfa", 0.0) for b in buildings)
    far = total_gfa / site_area if site_area > 0 else 0.0
    is_far_ok = far <= cfg.target_far_max * 1.05
    if not is_far_ok:
        recommendations.append(
            f"Коэффициент плотности FAR ({far:.2f}) превышает целевой ориентир ДОМ.РФ ({cfg.target_far_max:.2f})."
        )

    return DomRfAuditResult(
        model_id=cfg.id,
        model_name=cfg.name,
        overall_score_percent=quality_score,
        is_compliant=is_compliant,
        max_facade_length_m=round(max_len, 1),
        is_facade_length_compliant=is_facade_ok,
        courtyard_ratio_dh=round(observed_dh, 2),
        is_courtyard_ratio_compliant=is_dh_ok,
        accent_share_percent=round(accent_share * 100.0, 1),
        is_accent_share_compliant=is_accent_ok,
        bcr_actual=round(bcr, 2),
        is_bcr_compliant=is_bcr_ok,
        far_actual=round(far, 2),
        is_far_compliant=is_far_ok,
        green_ratio_actual=round(green_ratio_actual, 2),
        is_green_ratio_compliant=is_green_ok,
        active_front_share_percent=round(af_share * 100.0, 1),
        is_active_front_compliant=is_active_front_ok,
        recommendations=recommendations,
        quality_index_percent=quality_score,
        car_free_courtyard_actual=car_free_actual,
        is_car_free_courtyard_compliant=is_car_free_ok,
    )
