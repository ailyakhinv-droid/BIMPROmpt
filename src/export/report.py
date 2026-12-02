"""Генерация текстового отчёта ТЭП.

Формирует подробный текстовый отчёт с ТЭП и квартирографией.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from datetime import datetime

from src.models.building import Building
from src.models.site import Site
from src.models.tep import TEP
from src.core.tep_calculator import check_normatives, format_normative_check
from src.core.territory_balance import TerritoryBalanceResult


def generate_report(
    site: Site,
    buildings: list[Building],
    tep: TEP,
    config: dict[str, Any],
    filepath: str | Path | None = None,
    balance: TerritoryBalanceResult | None = None,
    insolation_report: Any | None = None,
) -> str:
    """Сгенерировать текстовый отчёт.

    Args:
        site: Участок.
        buildings: Здания.
        tep: ТЭП.
        config: Конфигурация.
        filepath: Путь для сохранения (опционально).

    Returns:
        Текст отчёта.
    """
    lines: list[str] = []

    # Шапка
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    lines.append("╔" + "═" * 58 + "╗")
    lines.append("║  ОТЧЁТ: ГЕНЕРАТОР ЗАСТРОЙКИ ПО ТЭП" + " " * 21 + "║")
    lines.append("║  Дата: " + now + " " * (50 - len(now)) + "║")
    lines.append("╚" + "═" * 58 + "╝")
    lines.append("")

    # ТЭП
    lines.append(tep.to_table_str())
    lines.append("")

    # Проверка нормативов
    checks = check_normatives(tep, config)
    lines.append(format_normative_check(checks))
    lines.append("")

    # Инсоляция (если рассчитана)
    if insolation_report is not None:
        lines.append("=" * 60)
        lines.append("  ИНСОЛЯЦИЯ (СанПиН 1.2.3685-21)")
        lines.append("=" * 60)
        calc_date = getattr(insolation_report, "calculation_date", "—")
        req_hours = getattr(insolation_report, "required_hours", None)
        total_pts = getattr(insolation_report, "total_facade_points", 0)
        comp_pts = getattr(insolation_report, "compliant_points", 0)
        rate = getattr(insolation_report, "compliance_rate_percent", 0.0)
        compliant = getattr(insolation_report, "sanpin_compliant", None)
        lines.append(f"  Дата расчёта:                 {calc_date}")
        if req_hours is not None:
            lines.append(f"  Норматив длительности:        {req_hours:.1f} ч")
        lines.append(f"  Обеспеченность фасадов:       {rate:.1f}% ({comp_pts} из {total_pts} точек)")
        if compliant is not None:
            status_str = "СОБЛЮДЕНО" if compliant else "НАРУШЕНИЕ"
            lines.append(f"  Статус инсоляции:             {status_str}")
        insol_warnings = getattr(insolation_report, "warnings", None) or []
        if insol_warnings:
            lines.append("  Замечания по инсоляции:")
            for w in insol_warnings:
                lines.append(f"    • {w}")
        lines.append("")

    # Баланс территории (если рассчитан)
    if balance is not None:
        lines.append("=" * 60)
        lines.append(f"  БАЛАНС ТЕРРИТОРИИ И ПАРКОВОК ({balance.regional_norm_name})")
        lines.append("=" * 60)
        for k, v in balance.to_dict().items():
            lines.append(f"  {k:<38}: {v}")
        if balance.warnings:
            lines.append("\n  Особые отметки и дефициты:")
            for w in balance.warnings:
                lines.append(f"    • {w}")
        lines.append("")

    # Квартирография по зданиям
    lines.append("=" * 60)
    lines.append("  КВАРТИРОГРАФИЯ ПО ЗДАНИЯМ")
    lines.append("=" * 60)

    for i, building in enumerate(buildings):
        apts = building.total_apartments
        total = sum(apts.values())
        fl_str = f"{building.floors}" if building.min_floors == building.floors else f"{building.min_floors}–{building.floors}"
        lines.append(f"\n  Дом {i + 1}: {fl_str} эт., "
                     f"{len(building.sections)} секций, "
                     f"{total} кв.")
        lines.append(f"    Пятно застройки: {building.total_building_area:.0f} м²")
        lines.append(f"    Общая площадь:   {building.total_gfa:.0f} м²")

        for apt_type, count in sorted(apts.items()):
            if count > 0:
                lines.append(f"    {apt_type}: {count} кв.")

        lines.append(f"    Секции:")
        for j, section in enumerate(building.sections):
            lines.append(
                f"      [{j + 1}] {section.section_type.name} "
                f"({section.floors} эт., {section.section_type.elevators} лифт., "
                f"{section.section_type.category})"
            )

    lines.append("")
    lines.append("=" * 60)

    report_text = "\n".join(lines)

    # Сохранение
    if filepath is not None:
        path = Path(filepath)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            f.write(report_text)

    return report_text
