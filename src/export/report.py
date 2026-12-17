"""Генерация текстового отчёта ТЭП.

Формирует подробный текстовый отчёт с ТЭП и квартирографией.
"""

from __future__ import annotations

import base64
import html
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


# ══════════════════════════════════════════════════════════════════════════════
# АВТОНОМНЫЙ HTML / PDF-ОТЧЁТ (SiteEval MVP)
# ══════════════════════════════════════════════════════════════════════════════

def _esc(val: Any, default: str = "—") -> str:
    if val is None or val == "":
        return default
    return html.escape(str(val), quote=True)


def _fmt_int(val: Any, default: str = "0") -> str:
    try:
        return f"{int(round(float(val))):,}".replace(",", " ")
    except (TypeError, ValueError):
        return default


def _fmt_float(val: Any, digits: int = 2, default: str = "—") -> str:
    try:
        return f"{float(val):.{digits}f}"
    except (TypeError, ValueError):
        return default


def _badge(ok: bool | None, ok_text: str = "Норма", fail_text: str = "Дефицит") -> str:
    if ok is True:
        return f'<span class="badge badge-ok">{_esc(ok_text)}</span>'
    if ok is False:
        return f'<span class="badge badge-fail">{_esc(fail_text)}</span>'
    return '<span class="badge badge-muted">Н/Д</span>'


def _floor_color(floors: int) -> str:
    if floors <= 6:
        return "#2a9d8f"
    if floors <= 12:
        return "#3b82f6"
    if floors <= 18:
        return "#6366f1"
    return "#8b5cf6"


def _select_variants(
    pipeline_result: dict[str, Any],
    active_variant_id: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_variants = pipeline_result.get("variants")
    if isinstance(raw_variants, list) and raw_variants:
        variants = [v for v in raw_variants if isinstance(v, dict)]
    else:
        variants = [pipeline_result]

    if not variants:
        return [], pipeline_result

    if active_variant_id:
        for v in variants:
            if v.get("variant_id") == active_variant_id:
                return variants, v

    idx = pipeline_result.get("active_variant_index", 0)
    if isinstance(idx, int) and 0 <= idx < len(variants):
        return variants, variants[idx]

    return variants, variants[0]


def _build_2d_svg(variant: dict[str, Any]) -> str:
    viewbox = _esc(variant.get("svg_viewbox") or "0 0 1000 700", "0 0 1000 700")
    parts: list[str] = [
        f'<svg class="plan-svg" viewBox="{viewbox}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Схема застройки">'
        '<rect x="0" y="0" width="100%" height="100%" fill="#f8fafc"/>'
    ]

    roads = variant.get("roads") or {}
    for sb_path in roads.get("sub_blocks_paths") or []:
        if sb_path:
            parts.append(f'<path d="{_esc(sb_path)}" fill="#f1f5f9" stroke="#cbd5e1" stroke-width="1"/>')

    site_path = variant.get("site_path")
    if site_path:
        parts.append(
            f'<path d="{_esc(site_path)}" fill="#ffffff" stroke="#0f172a" stroke-width="2.5" stroke-linejoin="round"/>'
        )

    buildable_path = variant.get("buildable_path")
    if buildable_path:
        parts.append(
            f'<path d="{_esc(buildable_path)}" fill="#ecfdf5" fill-opacity="0.55" '
            'stroke="#10b981" stroke-width="1.5" stroke-dasharray="6,4"/>'
        )

    if roads.get("buffer_path"):
        parts.append(f'<path d="{_esc(roads["buffer_path"])}" fill="#e2e8f0" fill-opacity="0.65"/>')
    if roads.get("corridor_path"):
        parts.append(f'<path d="{_esc(roads["corridor_path"])}" fill="#cbd5e1" stroke="#94a3b8" stroke-width="1"/>')
    if roads.get("user_corridor_path"):
        parts.append(f'<path d="{_esc(roads["user_corridor_path"])}" fill="#cbd5e1" stroke="#64748b" stroke-width="1"/>')
    for cl in roads.get("centerlines_paths") or []:
        if cl:
            parts.append(f'<path d="{_esc(cl)}" fill="none" stroke="#64748b" stroke-width="1.2" stroke-dasharray="5,4"/>')

    fire_safety = variant.get("fire_safety") or {}
    if fire_safety.get("fire_roads_path"):
        parts.append(
            f'<path d="{_esc(fire_safety["fire_roads_path"])}" fill="#fed7aa" fill-opacity="0.35" '
            'stroke="#ea580c" stroke-width="1" stroke-dasharray="3,3"/>'
        )

    for rl in variant.get("red_lines_paths") or []:
        if rl:
            parts.append(
                f'<path d="{_esc(rl)}" fill="none" stroke="#dc2626" stroke-width="2" stroke-dasharray="8,4"/>'
            )

    sections = variant.get("sections") or []
    buildings = variant.get("buildings") or []
    if sections:
        for sec in sections:
            sp = sec.get("path")
            if not sp:
                continue
            fl = int(sec.get("floors") or 9)
            fill = _floor_color(fl)
            parts.append(
                f'<path d="{_esc(sp)}" fill="{fill}" fill-opacity="0.88" '
                'stroke="#0f172a" stroke-width="1.3" stroke-linejoin="round"/>'
            )
    else:
        for b in buildings:
            bp = b.get("path")
            if not bp:
                continue
            fl = int(b.get("floors") or 9)
            fill = _floor_color(fl)
            parts.append(
                f'<path d="{_esc(bp)}" fill="{fill}" fill-opacity="0.88" '
                'stroke="#0f172a" stroke-width="1.5" stroke-linejoin="round"/>'
            )

    for idx, b in enumerate(buildings):
        cx = b.get("cx")
        cy = b.get("cy")
        if cx is not None and cy is not None:
            fl = b.get("floors")
            label = f"Д{idx + 1}" + (f" ({fl}э)" if fl else "")
            parts.append(
                f'<g transform="translate({float(cx):.1f},{float(cy):.1f})">'
                '<rect x="-24" y="-10" width="48" height="20" rx="4" fill="#0f172a" fill-opacity="0.78"/>'
                f'<text x="0" y="4" text-anchor="middle" font-size="10.5" font-weight="700" fill="#ffffff">{_esc(label)}</text>'
                '</g>'
            )

    parts.append("</svg>")
    return "\n".join(parts)


def _build_balance_donut_svg(balance_shares: dict[str, Any]) -> str:
    if not balance_shares:
        return '<p class="muted">Данные баланса территории отсутствуют.</p>'

    palette = ["#3b82f6", "#64748b", "#f59e0b", "#10b981", "#8b5cf6", "#ec4899"]
    items = [(str(k), max(0.0, float(v or 0.0))) for k, v in balance_shares.items()]
    total = sum(v for _, v in items)
    if total <= 0:
        return '<p class="muted">Нулевой баланс территории.</p>'

    r = 64.0
    circ = 2.0 * 3.141592653589793 * r
    offset = 0.0
    circles: list[str] = []
    legend: list[str] = []

    for idx, (label, val) in enumerate(items):
        color = palette[idx % len(palette)]
        pct = (val / total) * 100.0
        seg_len = (val / total) * circ
        if val > 0:
            circles.append(
                f'<circle cx="90" cy="90" r="{r}" fill="none" stroke="{color}" stroke-width="26" '
                f'stroke-dasharray="{seg_len:.2f} {circ:.2f}" stroke-dashoffset="{-offset:.2f}" '
                'transform="rotate(-90 90 90)"/>'
            )
            offset += seg_len
        legend.append(
            f'<div class="legend-row">'
            f'<span class="swatch" style="background:{color}"></span>'
            f'<span class="legend-label">{_esc(label)}</span>'
            f'<span class="legend-val">{val:.1f}% <span class="muted">({pct:.0f}%)</span></span>'
            f'</div>'
        )

    svg = (
        '<div class="chart-wrap">'
        '<svg class="donut-svg" viewBox="0 0 180 180" width="165" height="165" xmlns="http://www.w3.org/2000/svg">'
        '<circle cx="90" cy="90" r="64" fill="none" stroke="#e2e8f0" stroke-width="26"/>'
        + "".join(circles)
        + f'<text x="90" y="86" text-anchor="middle" font-size="18" font-weight="700" fill="#0f172a">{total:.0f}%</text>'
        + '<text x="90" y="104" text-anchor="middle" font-size="10" fill="#64748b">Баланс</text>'
        + '</svg>'
        + f'<div class="legend-list">{"".join(legend)}</div>'
        + '</div>'
    )
    return svg


def _pct_str(part: Any, whole: Any, digits: int = 1) -> str:
    try:
        p = float(part)
        w = float(whole)
        if w <= 0:
            return "—"
        return f"{(p / w) * 100.0:.{digits}f}%"
    except (TypeError, ValueError):
        return "—"


def _build_apartments_section(breakdown: dict[str, Any], buildings_count: int) -> str:
    mapping = [
        ("studio", "Студии", "#6366f1"),
        ("1k", "1-комн.", "#3b82f6"),
        ("2k", "2-комн.", "#10b981"),
        ("3k", "3-комн.", "#f59e0b"),
        ("4k", "4-комн.+", "#ec4899"),
    ]
    rows = [(key, label, int(breakdown.get(key) or 0), color) for key, label, color in mapping]
    total = sum(cnt for _, _, cnt, _ in rows)
    max_cnt = max((cnt for _, _, cnt, _ in rows), default=1) or 1

    if total <= 0:
        return '<p class="muted">Нет данных по квартирографии.</p>'

    svg_h = len(rows) * 32 + 10
    bars: list[str] = [
        f'<svg class="bars-svg" viewBox="0 0 420 {svg_h}" width="100%" xmlns="http://www.w3.org/2000/svg">'
    ]
    for i, (_, label, cnt, color) in enumerate(rows):
        y = 8 + i * 32
        pct = (cnt / total) * 100.0
        bar_w = (cnt / max_cnt) * 210.0
        bars.append(
            f'<text x="0" y="{y + 16}" font-size="12" font-weight="600" fill="#334155">{_esc(label)}</text>'
            f'<rect x="78" y="{y + 3}" width="210" height="18" rx="4" fill="#f1f5f9"/>'
            f'<rect x="78" y="{y + 3}" width="{bar_w:.1f}" height="18" rx="4" fill="{color}"/>'
            f'<text x="296" y="{y + 16}" font-size="11.5" font-weight="600" fill="#0f172a">{_fmt_int(cnt)} кв. ({pct:.1f}%)</text>'
        )
    bars.append("</svg>")

    t_rows = []
    for key, label, cnt, color in rows:
        pct = (cnt / total) * 100.0
        t_rows.append(
            f'<tr>'
            f'<td><span class="swatch" style="background:{color}; vertical-align:middle; margin-right:6px;"></span>{_esc(label)}</td>'
            f'<td><strong>{_fmt_int(cnt)}</strong></td>'
            f'<td>{pct:.1f}%</td>'
            f'</tr>'
        )

    table_html = (
        '<table class="data-table" style="margin-top:10px;">'
        '<thead><tr><th>Тип</th><th>Кол-во, шт.</th><th>Доля, %</th></tr></thead>'
        f'<tbody>{"".join(t_rows)}</tbody>'
        '<tfoot><tr class="total-row">'
        f'<th>Итого</th><th>{_fmt_int(total)}</th><th>100.0%</th>'
        '</tr></tfoot>'
        '</table>'
    )
    return "\n".join(bars) + table_html


def _actual_floors_str(variant: dict[str, Any]) -> str:
    """Фактический диапазон этажности по построенным корпусам/секциям."""
    floors_vals: list[int] = []
    for b in variant.get("buildings") or []:
        for k in ("min_floors", "max_floors", "floors"):
            val = b.get(k)
            if isinstance(val, (int, float)) and val > 0:
                floors_vals.append(int(val))
    if not floors_vals:
        for s in variant.get("sections") or []:
            val = s.get("floors")
            if isinstance(val, (int, float)) and val > 0:
                floors_vals.append(int(val))
    if floors_vals:
        lo, hi = min(floors_vals), max(floors_vals)
        return f"{lo}–{hi} эт." if lo != hi else f"{hi} эт."
    fallback = variant.get("floors")
    return f"{_esc(fallback)} эт." if fallback else "—"


def _build_tep_percentages_table(variant: dict[str, Any]) -> str:
    tep = variant.get("tep") or {}
    norm_checks = variant.get("norm_checks") or {}
    balance_shares = variant.get("balance_shares") or {}
    site_area = float(variant.get("site_area_sqm") or 0.0)
    site_ha = float(variant.get("site_area_ha") or (site_area / 10000.0 if site_area > 0 else 0.0))
    gfa = float(tep.get("gfa") or 0.0)
    res_area = float(tep.get("residential_area") or 0.0)
    comm_area = float(tep.get("commercial_area") or 0.0)
    bldg_area = float(tep.get("building_area") or 0.0)
    apts = float(tep.get("apartments_total") or 0.0)

    bcr_chk = norm_checks.get("bcr") or {}
    far_chk = norm_checks.get("far") or {}
    green_chk = norm_checks.get("green_ratio") or {}

    bcr_pct = float(tep.get("bcr") or 0.0) * 100.0
    bcr_lim = float(bcr_chk.get("limit")) * 100.0 if bcr_chk.get("limit") is not None else None
    far_lim = far_chk.get("limit")
    far_norm_str = (
        f"≤ {_fmt_float(far_lim, 2)} {_badge(far_chk.get('ok'), 'Норма', 'Превышение')}"
        if far_lim is not None and float(far_lim) < 99.0
        else "—"
    )

    bal_green_pct = balance_shares.get("Озеленение")
    if bal_green_pct is not None and site_area > 0:
        green_pct_val = float(bal_green_pct)
        green_area_val = site_area * green_pct_val / 100.0
    else:
        green_area_val = float(tep.get("green_area") or 0.0)
        green_pct_val = (green_area_val / site_area * 100.0) if site_area > 0 else 0.0
    green_lim = float(green_chk.get("limit")) * 100.0 if green_chk.get("limit") is not None else None
    green_ok = (green_pct_val >= green_lim) if green_lim is not None else green_chk.get("ok")

    rows = [
        (
            "Площадь застройки (Кз)",
            f"{_fmt_int(bldg_area)} м²",
            f"{bcr_pct:.1f}%",
            f"≤ {bcr_lim:.1f}% {_badge(bcr_chk.get('ok'), 'Норма', 'Превышение')}" if bcr_lim is not None else "—",
        ),
        (
            "Плотность застройки (КИТ / FAR)",
            f"{_fmt_float(tep.get('far'), 2)}",
            f"{_fmt_float(gfa / site_ha / 1000.0 if site_ha > 0 else None, 1)} тыс. м²/га",
            far_norm_str,
        ),
        ("Общая площадь зданий (GFA)", f"{_fmt_int(gfa)} м²", "100.0%", "—"),
        ("Жилая площадь (продаваемая)", f"{_fmt_int(res_area)} м²", f"{_pct_str(res_area, gfa)} от GFA", "—"),
        ("Коммерческая площадь (1-е этажи)", f"{_fmt_int(comm_area)} м²", f"{_pct_str(comm_area, gfa)} от GFA", "—"),
        ("Продаваемая площадь (жильё + комм.)", f"{_fmt_int(res_area + comm_area)} м²", f"{_pct_str(res_area + comm_area, gfa)} от GFA", "—"),
        (
            "Коэффициент продаваемой площади к общей",
            f"{_fmt_float((res_area + comm_area) / gfa if gfa > 0 else None, 2)}",
            f"{_pct_str(res_area + comm_area, gfa)}",
            "—",
        ),
        (
            "Озеленение",
            f"{_fmt_int(green_area_val)} м²",
            f"{green_pct_val:.1f}%",
            f"≥ {green_lim:.1f}% {_badge(green_ok, 'Норма', 'Дефицит')}" if green_lim is not None else "—",
        ),
        (
            "Средняя площадь квартиры",
            f"{_fmt_float(res_area / apts if apts > 0 else None, 1)} м²/кв.",
            "—",
            "—",
        ),
    ]

    body = "".join(
        f"<tr><td>{_esc(name)}</td><td><strong>{val}</strong></td><td>{pct}</td><td>{norm}</td></tr>"
        for name, val, pct, norm in rows
    )
    return (
        '<table class="data-table">'
        '<thead><tr><th>Показатель</th><th>Значение</th><th>Доля / Удельный показатель</th><th>Норматив</th></tr></thead>'
        f'<tbody>{body}</tbody>'
        '</table>'
    )


def _build_comparison_table(variants: list[dict[str, Any]], active_id: str | None) -> str:
    headers = []
    for idx, v in enumerate(variants):
        is_active = v.get("variant_id") == active_id or (active_id is None and idx == 0)
        cls = "active-col" if is_active else ""
        tag = f'<span class="tag">{_esc(v.get("variant_tag") or "")}</span>' if v.get("variant_tag") else ""
        act_pill = ' <span class="badge badge-info">Активный</span>' if is_active else ""
        headers.append(
            f'<th class="{cls}">{_esc(v.get("variant_name") or f"Вариант {idx + 1}")}{act_pill}<br>{tag}</th>'
        )

    def _row(title: str, fn: Any) -> str:
        cells = []
        for idx, v in enumerate(variants):
            is_active = v.get("variant_id") == active_id or (active_id is None and idx == 0)
            cls = "active-col" if is_active else ""
            cells.append(f'<td class="{cls}">{fn(v)}</td>')
        return f"<tr><th>{_esc(title)}</th>{''.join(cells)}</tr>"

    def _bcr_cell(v: dict[str, Any]) -> str:
        tep = v.get("tep") or {}
        chk = (v.get("norm_checks") or {}).get("bcr") or {}
        bcr_val = tep.get("bcr")
        pct = f"{float(bcr_val) * 100:.1f}%" if bcr_val is not None else "—"
        return f"{pct} {_badge(chk.get('ok'), 'Норма', 'Превышение')}"

    def _far_cell(v: dict[str, Any]) -> str:
        tep = v.get("tep") or {}
        chk = (v.get("norm_checks") or {}).get("far") or {}
        lim = chk.get("limit")
        if lim is not None and float(lim) < 99.0:
            return f"{_fmt_float(tep.get('far'), 2)} {_badge(chk.get('ok'), 'Норма', 'Превышение')}"
        return f"{_fmt_float(tep.get('far'), 2)}"

    def _insol_cell(v: dict[str, Any]) -> str:
        ins = v.get("insolation") or {}
        chk = (v.get("norm_checks") or {}).get("insolation") or {}
        if not ins and not chk:
            return '<span class="muted">Н/Д</span>'
        rate = ins.get("compliance_rate_percent")
        rate_str = f"{float(rate):.1f}%" if rate is not None else _esc(chk.get("value"))
        ok = ins.get("sanpin_compliant") if "sanpin_compliant" in ins else chk.get("ok")
        return f"{rate_str} {_badge(ok, 'Норма', 'Дефицит')}"

    rows_html = [
        _row("Этажность (факт)", _actual_floors_str),
        _row("Кз (% застройки)", _bcr_cell),
        _row("КИТ (FAR)", _far_cell),
        _row("Общая площадь (GFA)", lambda v: f"{_fmt_int((v.get('tep') or {}).get('gfa'))} м²"),
        _row("Жилая / Коммерч. (м²)", lambda v: f"{_fmt_int((v.get('tep') or {}).get('residential_area'))} / {_fmt_int((v.get('tep') or {}).get('commercial_area'))}"),
        _row("Квартиры", lambda v: f"{_fmt_int((v.get('tep') or {}).get('apartments_total'))} кв."),
        _row("Инсоляция (СанПиН)", _insol_cell),
    ]

    return (
        '<table class="data-table compare-table">'
        f'<thead><tr><th>Показатель</th>{"".join(headers)}</tr></thead>'
        f'<tbody>{"".join(rows_html)}</tbody>'
        '</table>'
    )


def _build_buildings_table(variant: dict[str, Any]) -> str:
    buildings = variant.get("buildings") or []
    sections = variant.get("sections") or []
    if not buildings:
        return '<p class="muted">Корпуса не сформированы.</p>'

    sec_by_bldg: dict[str, list[dict[str, Any]]] = {}
    for s in sections:
        bid = str(s.get("building_id") or "")
        sec_by_bldg.setdefault(bid, []).append(s)

    total_area_all = sum(float(b.get("building_area") or 0) for b in buildings)
    total_gfa_all = sum(float(b.get("total_gfa") or 0) for b in buildings)
    total_apts_all = sum(int(b.get("apartments_total") or 0) for b in buildings)

    sum_secs = 0
    sum_elev = 0
    sum_comm = 0
    sum_st = sum_1k = sum_2k = sum_3k = sum_4k = 0

    rows: list[str] = []
    for idx, b in enumerate(buildings):
        bid = str(b.get("id") or "")
        b_secs = sec_by_bldg.get(bid, [])
        min_fl = b.get("min_floors")
        max_fl = b.get("max_floors") or b.get("floors")
        fl_str = f"{max_fl}" if not min_fl or min_fl == max_fl else f"{min_fl}–{max_fl}"
        max_h = max((float(s.get("height_m") or 0) for s in b_secs), default=0.0)
        h_str = f" / {max_h:.1f} м" if max_h > 0 else ""

        secs_cnt = int(b.get("sections_count") or len(b_secs))
        elev_cnt = sum(int(s.get("elevators") or 0) for s in b_secs)
        comm_secs = sum(1 for s in b_secs if s.get("commercial_ground"))
        cats = sorted({str(s.get("category_label") or s.get("category") or "") for s in b_secs if s.get("category_label") or s.get("category")})
        cats_str = ", ".join(cats) if cats else "—"

        b_area = float(b.get("building_area") or 0)
        b_gfa = float(b.get("total_gfa") or 0)
        b_apts = int(b.get("apartments_total") or 0)

        apts = b.get("apartments") or {}
        st = int(apts.get("studio") or 0)
        k1 = int(apts.get("1k") or 0)
        k2 = int(apts.get("2k") or 0)
        k3 = int(apts.get("3k") or 0)
        k4 = int(apts.get("4k") or 0)

        sum_secs += secs_cnt
        sum_elev += elev_cnt
        sum_comm += comm_secs
        sum_st += st
        sum_1k += k1
        sum_2k += k2
        sum_3k += k3
        sum_4k += k4

        rows.append(
            "<tr>"
            f"<td><strong>{_esc(b.get('name') or f'Дом Д{idx + 1}')}</strong></td>"
            f"<td>{secs_cnt} / {elev_cnt}</td>"
            f"<td>{_esc(fl_str)} эт.{h_str}</td>"
            f"<td class=\"muted\">{_esc(cats_str)}</td>"
            f"<td>{_fmt_int(b_area)} м² <span class=\"muted\">({_pct_str(b_area, total_area_all)})</span></td>"
            f"<td>{_fmt_int(b_gfa)} м² <span class=\"muted\">({_pct_str(b_gfa, total_gfa_all)})</span></td>"
            f"<td>{f'{comm_secs} секц.' if comm_secs else '—'}</td>"
            f"<td><strong>{_fmt_int(b_apts)}</strong> <span class=\"muted\">({_pct_str(b_apts, total_apts_all)})</span></td>"
            f"<td>{st}</td><td>{k1}</td><td>{k2}</td><td>{k3}</td><td>{k4}</td>"
            "</tr>"
        )

    bldg_table = (
        '<table class="data-table">'
        '<thead><tr>'
        '<th>Корпус</th><th>Секц./Лифт.</th><th>Этажи / Высота</th><th>Типы секций</th>'
        '<th>Пятно застройки</th><th>GFA (доля)</th><th>1-й эт. комм.</th>'
        '<th>Всего кв.</th><th>Ст</th><th>1к</th><th>2к</th><th>3к</th><th>4к+</th>'
        '</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody>'
        '<tfoot><tr class="total-row">'
        f'<th>Итого ({len(buildings)} корп.)</th><th>{sum_secs} / {sum_elev}</th><th>—</th><th>—</th>'
        f'<th>{_fmt_int(total_area_all)} м²</th><th>{_fmt_int(total_gfa_all)} м²</th>'
        f'<th>{sum_comm} секц.</th><th>{_fmt_int(total_apts_all)}</th>'
        f'<th>{sum_st}</th><th>{sum_1k}</th><th>{sum_2k}</th><th>{sum_3k}</th><th>{sum_4k}</th>'
        '</tr></tfoot>'
        '</table>'
    )

    if not sections:
        return bldg_table

    sec_rows: list[str] = []
    for s in sections:
        s_apts = s.get("apartments") or {}
        s_mix = "/".join(
            str(int(s_apts.get(k) or 0)) for k in ("studio", "1k", "2k", "3k", "4k")
        )
        dims = f"{_fmt_float(s.get('width'), 1)}×{_fmt_float(s.get('depth'), 1)} м"
        sec_rows.append(
            "<tr>"
            f"<td><strong>{_esc(s.get('label'))}</strong></td>"
            f"<td>{_esc(s.get('type_name'))}</td>"
            f"<td class=\"muted\">{_esc(s.get('category_label'))}</td>"
            f"<td>{dims}</td>"
            f"<td>{_esc(s.get('floors'))} эт. / {_fmt_float(s.get('height_m'), 1)} м</td>"
            f"<td>{_fmt_int(s.get('elevators'))}</td>"
            f"<td>{'Комм.' if s.get('commercial_ground') else 'Жилой'}</td>"
            f"<td>{_fmt_int(s.get('footprint_area'))} м²</td>"
            f"<td>{_fmt_int(s.get('gfa'))} м²</td>"
            f"<td><strong>{_fmt_int(s.get('apartments_total'))}</strong> <span class=\"muted\">({s_mix})</span></td>"
            "</tr>"
        )

    sec_table = (
        '<details class="sec-details">'
        f'<summary>Посекционная детализация ({len(sections)} секц., Ст/1к/2к/3к/4к+) — нажмите, чтобы развернуть</summary>'
        '<table class="data-table compact-table" style="margin-top:10px;">'
        '<thead><tr>'
        '<th>Секция</th><th>Тип</th><th>Категория</th><th>Габариты</th>'
        '<th>Этажи / Высота</th><th>Лифты</th><th>1-й эт.</th>'
        '<th>Пятно</th><th>GFA</th><th>Квартиры</th>'
        '</tr></thead>'
        f'<tbody>{"".join(sec_rows)}</tbody>'
        '</table>'
        '</details>'
    )
    return bldg_table + sec_table


def generate_html_report(
    pipeline_result: dict[str, Any],
    active_variant_id: str | None = None,
    filepath: str | Path | None = None,
) -> str:
    """Сгенерировать автономный HTML/PDF-отчёт по результатам генерации застройки."""
    variants, active = _select_variants(pipeline_result, active_variant_id)
    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")

    tep = active.get("tep") or {}
    insol = active.get("insolation") or {}
    geo = active.get("geo_center") or {}
    dims = active.get("site_dimensions") or []
    dims_str = f"{dims[0]} × {dims[1]} м" if len(dims) == 2 else "—"
    red_lines = active.get("red_lines_paths") or []
    buildings_cnt = len(active.get("buildings") or [])
    sections_cnt = len(active.get("sections") or [])

    svg_plan = _build_2d_svg(active)
    donut_svg = _build_balance_donut_svg(active.get("balance_shares") or {})
    apts_html = _build_apartments_section(tep.get("apartments_breakdown") or {}, buildings_cnt)
    tep_pct_html = _build_tep_percentages_table(active)
    compare_html = _build_comparison_table(variants, active.get("variant_id"))
    buildings_html = _build_buildings_table(active)

    if insol:
        insol_block = f"""
        <div class="subcard">
          <h3>Инсоляция (СанПиН 1.2.3685-21) {_badge(insol.get('sanpin_compliant'), 'Норма', 'Нарушение')}</h3>
          <div class="kv-grid">
            <div><span class="kv-k">Дата расчёта:</span> <span class="kv-v">{_esc(insol.get('calculation_date'))}</span></div>
            <div><span class="kv-k">Норматив:</span> <span class="kv-v">{_fmt_float(insol.get('required_hours'), 1)} ч</span></div>
            <div><span class="kv-k">Обеспеченность:</span> <span class="kv-v">{_fmt_float(insol.get('compliance_rate_percent'), 1)}% ({_fmt_int(insol.get('compliant_points'))} из {_fmt_int(insol.get('total_facade_points'))} точек)</span></div>
            <div><span class="kv-k">Окружение:</span> <span class="kv-v">{_fmt_int(insol.get('surrounding_buildings_count'))} зд.</span></div>
          </div>
        </div>
        """
    else:
        insol_block = '<div class="subcard"><h3>Инсоляция (СанПиН 1.2.3685-21)</h3><p class="muted">Не рассчитывалась.</p></div>'

    logo_path = Path(__file__).resolve().parents[2] / "dashboard_studio" / "assets" / "logo_mpt_dark.png"
    if logo_path.is_file():
        b64_logo = base64.b64encode(logo_path.read_bytes()).decode("ascii")
        report_brand_html = (
            f'<div class="bp-report-brand">'
            f'<img src="data:image/png;base64,{b64_logo}" alt="BIMPRO МПТ" style="height:40px; width:auto; display:block;" />'
            f'</div>'
        )
    else:
        report_brand_html = (
            '<div class="bp-report-brand">'
            '<div class="bp-report-lockup">'
            '<svg width="132" height="26" viewBox="0 0 2555.8 505.2" xmlns="http://www.w3.org/2000/svg" aria-label="bimpro">'
            '<path fill="#E64214" d="M103.5,414.4H0v-259h103.6L103.5,414.4L103.5,414.4z M0,103.6V0h517.9v51.8v310.7v51.9H155.4V310.8h259V259h-259V155.4h259v-51.8H0z"/>'
            '<path fill="#FFFFFF" d="M958.9,333.5L958.9,333.5V171.7H756.7v161.8L958.9,333.5L958.9,333.5z M675.8,414.4V0h80.9v90.9h283.1v323.5H675.8z"/>'
            '<path fill="#FFFFFF" d="M1080.2,414.4L1080.2,414.4V90.9h80.9v323.5H1080.2z M1080.2,0h80.9v70.6h-80.9L1080.2,0L1080.2,0z"/>'
            '<polygon fill="#FFFFFF" points="1201.6,414.4 1201.6,90.9 1565.5,90.9 1565.5,414.4 1484.7,414.4 1484.7,171.7 1424,171.7 1424,414.4 1343.1,414.4 1343.1,171.7 1282.4,171.7 1282.4,414.4"/>'
            '<path fill="#FFFFFF" d="M1889.1,333.5L1889.1,333.5V171.7h-202.2v161.8H1889.1z M1606,505.2V90.9h364v323.5h-283.1v90.9H1606z"/>'
            '<polygon fill="#FFFFFF" points="2091.3,171.7 2091.3,414.4 2010.4,414.4 2010.4,90.9 2151.8,90.9 2151.8,171.7"/>'
            '<path fill="#FFFFFF" d="M2475,333.5L2475,333.5V171.7h-202.2v161.8H2475z M2191.9,90.9h364v323.5h-364V90.9z"/>'
            '</svg>'
            '<span class="bp-report-dir">МПТ</span>'
            '</div>'
            '<span class="bp-report-tag">МОДУЛЬНОЕ ПРОЕКТИРОВАНИЕ ЗДАНИЙ</span>'
            '</div>'
        )

    fonts_dir = Path(__file__).resolve().parents[2] / "dashboard_studio" / "fonts"
    font_faces: list[str] = []
    for fname, family, weight in (
        ("BebasNeue-Bold.ttf", "Bebas Neue", 700),
        ("Onest-Regular.ttf", "Onest", 400),
        ("Onest-Medium.ttf", "Onest", 500),
        ("Onest-SemiBold.ttf", "Onest", 600),
    ):
        fpath = fonts_dir / fname
        if fpath.is_file():
            b64_f = base64.b64encode(fpath.read_bytes()).decode("ascii")
            font_faces.append(
                f"@font-face {{ font-family: '{family}'; src: url('data:font/ttf;base64,{b64_f}') format('truetype'); font-weight: {weight}; font-style: normal; font-display: swap; }}"
            )
    font_faces_css = "\n    ".join(font_faces)

    html_doc = f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>BIMPRO МПТ — Отчёт ({_esc(active.get('variant_name'))})</title>
  <style>
    {font_faces_css}
    :root {{
      --bg: #F8F8F8;
      --card: #FFFFFF;
      --text: #1B1B1B;
      --muted: #7A7A7A;
      --border: #CFCECE;
      --accent: #E64317;
      --ok-bg: rgba(22, 163, 74, 0.10);
      --ok-fg: #16A34A;
      --fail-bg: rgba(220, 38, 38, 0.10);
      --fail-fg: #DC2626;
      --info-bg: rgba(230, 67, 23, 0.10);
      --info-fg: #931913;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px;
      background: var(--bg);
      color: var(--text);
      font-family: 'Onest', sans-serif;
      font-size: 13.5px;
      line-height: 1.45;
    }}
    .container {{
      max-width: 1160px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 16px;
    }}
    .header {{
      background: #1B1B1B;
      color: #FFFFFF;
      border-bottom: 3px solid #E64317;
      border-radius: 8px;
      padding: 18px 24px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 16px;
      flex-wrap: wrap;
    }}
    .bp-report-brand {{
      display: inline-flex;
      flex-direction: column;
      width: max-content;
      margin-bottom: 8px;
    }}
    .bp-report-lockup {{
      position: relative;
      display: inline-flex;
      align-items: flex-end;
      padding-top: 11px;
      width: fit-content;
    }}
    .bp-report-dir {{
      position: absolute;
      top: 0;
      right: 0;
      font-family: 'Bebas Neue', Arial, sans-serif;
      font-weight: 700;
      font-size: 13px;
      line-height: 0.85;
      letter-spacing: 0.04em;
      color: #E64317;
      text-transform: uppercase;
    }}
    .bp-report-tag {{
      display: block;
      margin-top: 3px;
      font-size: 6.1px;
      font-weight: 600;
      letter-spacing: 0.015em;
      color: #CFCECE;
      text-transform: uppercase;
      white-space: nowrap;
    }}
    .header h1 {{
      margin: 0 0 4px;
      font-family: 'Bebas Neue', 'Onest', Arial, sans-serif;
      font-size: 22px;
      font-weight: 700;
      letter-spacing: 0.04em;
      text-transform: uppercase;
    }}
    .header .meta {{ font-size: 12px; color: #CFCECE; }}
    .btn-print {{
      background: #E64317;
      color: #FFFFFF;
      border: none;
      border-radius: 6px;
      padding: 10px 18px;
      font-family: 'Bebas Neue', 'Onest', Arial, sans-serif;
      font-size: 15px;
      font-weight: 700;
      letter-spacing: 0.05em;
      text-transform: uppercase;
      cursor: pointer;
    }}
    .btn-print:hover {{ background: #C83610; }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 18px 20px;
      box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
      break-inside: avoid;
      page-break-inside: avoid;
    }}
    .card h2 {{
      margin: 0 0 12px;
      font-size: 16px;
      font-weight: 700;
      color: #0f172a;
      border-bottom: 1px solid var(--border);
      padding-bottom: 7px;
    }}
    .subcard {{
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px 16px;
      background: #f8fafc;
      break-inside: avoid;
      page-break-inside: avoid;
    }}
    .subcard h3 {{ margin: 0 0 10px; font-size: 14px; font-weight: 700; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
    .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
    .grid-4 {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }}
    .kpi {{
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 11px 13px;
    }}
    .kpi-label {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.03em; }}
    .kpi-val {{ font-size: 19px; font-weight: 700; margin-top: 2px; color: #0f172a; }}
    .kv-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 7px 16px; }}
    .kv-k {{ color: var(--muted); font-size: 12.5px; }}
    .kv-v {{ color: var(--text); font-weight: 600; font-size: 12.5px; }}
    .badge {{
      display: inline-block;
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 10.5px;
      font-weight: 700;
      vertical-align: middle;
    }}
    .badge-ok {{ background: var(--ok-bg); color: var(--ok-fg); }}
    .badge-fail {{ background: var(--fail-bg); color: var(--fail-fg); }}
    .badge-info {{ background: var(--info-bg); color: var(--info-fg); }}
    .badge-muted {{ background: #e2e8f0; color: #475569; }}
    .tag {{ font-size: 11px; font-weight: 500; color: var(--muted); }}
    .muted {{ color: var(--muted); font-size: 12px; }}
    .data-table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
    .data-table th, .data-table td {{
      padding: 7px 8px;
      border-bottom: 1px solid var(--border);
      text-align: left;
      vertical-align: middle;
    }}
    .data-table thead th {{ background: #f8fafc; font-weight: 700; color: #334155; }}
    .data-table tfoot .total-row th {{ background: #f1f5f9; font-weight: 700; color: #0f172a; border-top: 2px solid #cbd5e1; }}
    .compact-table th, .compact-table td {{ padding: 5px 7px; font-size: 11.5px; }}
    .sec-details {{
      margin-top: 16px;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 14px;
      background: #fafafa;
    }}
    .sec-details summary {{
      cursor: pointer;
      font-weight: 600;
      font-size: 13px;
      color: var(--text);
      user-select: none;
    }}
    .compare-table .active-col {{ background: #eff6ff; }}
    .plan-wrap {{
      border: 1px solid var(--border);
      border-radius: 10px;
      overflow: hidden;
      background: #f8fafc;
    }}
    .plan-svg {{ width: 100%; height: auto; max-height: 440px; display: block; }}
    .plan-legend {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px 16px;
      padding: 9px 14px;
      background: #ffffff;
      border-top: 1px solid var(--border);
      font-size: 11.5px;
      color: #334155;
    }}
    .legend-item {{ display: inline-flex; align-items: center; gap: 6px; }}
    .swatch {{ display: inline-block; width: 11px; height: 11px; border-radius: 3px; flex-shrink: 0; }}
    .chart-wrap {{ display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }}
    .legend-list {{ flex: 1; min-width: 180px; display: flex; flex-direction: column; gap: 6px; }}
    .legend-row {{ display: flex; align-items: center; gap: 8px; font-size: 12px; }}
    .legend-label {{ flex: 1; color: #334155; }}
    .legend-val {{ font-weight: 600; color: #0f172a; }}
    @media (max-width: 820px) {{
      .grid-2, .grid-4, .kv-grid {{ grid-template-columns: 1fr; }}
    }}
    @media print {{
      @page {{ size: A4; margin: 10mm; }}
      body {{ background: #ffffff; padding: 0; font-size: 11.5px; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
      .no-print {{ display: none !important; }}
      .container {{ max-width: 100%; gap: 10px; }}
      .card {{ box-shadow: none; padding: 12px 14px; }}
      .plan-svg {{ max-height: 340px; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header class="header">
      <div>
        {report_brand_html}
        <h1>Отчёт по застройке и ТЭП</h1>
        <div class="meta">
          {_esc(now_str)} · Сценарий: <strong>{_esc(active.get('variant_name'))}</strong>
          ({ _esc(active.get('region_name')) }) · SiteEval MVP
        </div>
      </div>
      <button type="button" class="btn-print no-print" onclick="window.print()">Печать / Сохранить в PDF</button>
    </header>

    <section class="card">
      <h2>Паспорт участка</h2>
      <div class="grid-4" style="margin-bottom: 12px;">
        <div class="kpi"><div class="kpi-label">Площадь участка</div><div class="kpi-val">{_fmt_int(active.get('site_area_sqm'))} м²</div><div class="muted">{_fmt_float(active.get('site_area_ha'), 2)} га</div></div>
        <div class="kpi"><div class="kpi-label">Застраиваемая площадь</div><div class="kpi-val">{_fmt_int(active.get('buildable_area_sqm'))} м²</div><div class="muted">{_pct_str(active.get('buildable_area_sqm'), active.get('site_area_sqm'))} · {_esc(dims_str)}</div></div>
        <div class="kpi"><div class="kpi-label">Общая площадь (GFA)</div><div class="kpi-val">{_fmt_int(tep.get('gfa'))} м²</div><div class="muted">Кз {_fmt_float(float(tep.get('bcr') or 0) * 100, 1)}% · КИТ {_fmt_float(tep.get('far'), 2)}</div></div>
        <div class="kpi"><div class="kpi-label">Квартиры / Объём</div><div class="kpi-val">{_fmt_int(tep.get('apartments_total'))} кв.</div><div class="muted">{buildings_cnt} корп. · {sections_cnt} секц.</div></div>
      </div>
      <div class="kv-grid">
        <div><span class="kv-k">Кадастровый номер:</span> <span class="kv-v">{_esc(active.get('cadastral_number') or 'Концептуальный участок')}</span></div>
        <div><span class="kv-k">Регион / Норматив:</span> <span class="kv-v">{_esc(active.get('region_name'))} ({_esc(active.get('norm_name'))})</span></div>
        <div><span class="kv-k">Адрес:</span> <span class="kv-v">{_esc(active.get('address'))}</span></div>
        <div><span class="kv-k">Координаты центра:</span> <span class="kv-v">{_fmt_float(geo.get('lat'), 5)}, {_fmt_float(geo.get('lon'), 5)}</span></div>
        <div><span class="kv-k">Красные линии:</span> <span class="kv-v">{f'Контуров: {len(red_lines)}' if red_lines else 'Не заданы'}</span></div>
      </div>
    </section>

    <section class="card">
      <h2>ТЭП и процентные показатели</h2>
      {tep_pct_html}
    </section>

    <section class="card">
      <h2>Сравнение вариантов застройки</h2>
      {compare_html}
    </section>

    <section class="card">
      <h2>Схема участка — {_esc(active.get('variant_name'))}</h2>
      <div class="plan-wrap">
        {svg_plan}
        <div class="plan-legend">
          <span class="legend-item"><span class="swatch" style="background:#2a9d8f"></span>1–6 эт.</span>
          <span class="legend-item"><span class="swatch" style="background:#3b82f6"></span>7–12 эт.</span>
          <span class="legend-item"><span class="swatch" style="background:#6366f1"></span>13–18 эт.</span>
          <span class="legend-item"><span class="swatch" style="background:#8b5cf6"></span>19+ эт.</span>
          <span class="legend-item"><span class="swatch" style="background:#ecfdf5; border:1px dashed #10b981;"></span>Пятно застройки</span>
          <span class="legend-item"><span class="swatch" style="background:#ffffff; border:2px dashed #dc2626;"></span>Красные линии</span>
          <span class="legend-item"><span class="swatch" style="background:#cbd5e1"></span>Проезды</span>
        </div>
      </div>
    </section>

    <div class="grid-2">
      <section class="card">
        <h2>Баланс территории</h2>
        {donut_svg}
      </section>
      <section class="card">
        <h2>Квартирография</h2>
        {apts_html}
      </section>
    </div>

    <section class="card">
      <h2>Инсоляция (СанПиН 1.2.3685-21)</h2>
      {insol_block}
    </section>

    <section class="card">
      <h2>Покорпусная ведомость застройки</h2>
      {buildings_html}
    </section>
  </div>
</body>
</html>
"""

    if filepath is not None:
        path = Path(filepath)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html_doc, encoding="utf-8")

    return html_doc
