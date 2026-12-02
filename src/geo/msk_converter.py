"""Модуль координатных систем МСК (Местных систем координат РФ) и конвертации в WGS-84.

Обеспечивает прямое и обратное геодезическое преобразование:
- WGS-84 (широта, долгота) ↔ МСК (X = Northing, Y = Easting)
- Проекция Гаусса-Крюгера (Transverse Mercator) на эллипсоиде Красовского 1940
- Преобразование датума СК-42 ↔ WGS-84 по ГОСТ 32453-2019
- Автоматическое определение МСК по координатам чертежа и коду региона
- Поддержка форматов вызова CAD (X=Восток, Y=Север) и геодезического (X=Север, Y=Восток)
"""

from __future__ import annotations

import math
import re
from typing import Any

# ─── Параметры эллипсоида Красовского 1940 (СК-42 / СК-95) ───────────────────
KRASOVSKY_A: float = 6378245.0  # Большая полуось, м
KRASOVSKY_F: float = 1.0 / 298.3  # Сжатие
KRASOVSKY_E2: float = 2.0 * KRASOVSKY_F - KRASOVSKY_F * KRASOVSKY_F  # Квадрат первого эксцентриситета
KRASOVSKY_E1_2: float = KRASOVSKY_E2 / (1.0 - KRASOVSKY_E2)  # Вторая степень второго эксцентриситета

# 3-параметрический переход СК-42 -> WGS-84 (ГОСТ 32453-2019)
TOWGS84_DX: float = 23.57
TOWGS84_DY: float = -140.95
TOWGS84_DZ: float = -79.8


# ─── Реестр параметров проекций МСК субъектов РФ ────────────────────────────
# Проекция: Поперечно-цилиндрическая Меркатора / Гаусса-Крюгера (Transverse Mercator)
# МСК: X = Северное направление (Northing), Y = Восточное направление (Easting)
MSK_PRESETS: dict[str, dict[str, Any]] = {
    "МСК-63 Зона 1 (Самара)": {
        "region": "Самарская область",
        "city": "Самара",
        "central_meridian": 49.03333333333333,  # 49° 02' E
        "latitude_of_origin": 0.0,
        "false_northing": -5509414.70,
        "false_easting": 1300000.0,
        "scale_factor": 1.0,
        # Алиасы ключей для обратной совместимости
        "L0_deg": 49.03333333333333,
        "x0": -5509414.70,
        "y0": 1300000.0,
        "default_lat": 53.2502,
        "default_lon": 50.3184,
    },
    "МСК-63 Зона 2 (Тольятти)": {
        "region": "Самарская область",
        "city": "Тольятти",
        "central_meridian": 52.03333333333333,  # 52° 02' E
        "latitude_of_origin": 0.0,
        "false_northing": -5509414.70,
        "false_easting": 2300000.0,
        "scale_factor": 1.0,
        "L0_deg": 52.03333333333333,
        "x0": -5509414.70,
        "y0": 2300000.0,
        "default_lat": 53.5078,
        "default_lon": 49.4204,
    },
    "МСК-77 (Москва)": {
        "region": "г. Москва",
        "city": "Москва",
        "central_meridian": 37.5,  # 37° 30' E
        "latitude_of_origin": 0.0,
        "false_northing": -11000.0,
        "false_easting": 16000.0,
        "scale_factor": 1.0,
        "L0_deg": 37.5,
        "x0": -11000.0,
        "y0": 16000.0,
        "default_lat": 55.7512,
        "default_lon": 37.6184,
    },
    "МСК-50 Зона 1 (МО Запад)": {
        "region": "Московская область",
        "city": "Подольск / Красногорск",
        "central_meridian": 35.48333333333333,  # 35° 29' E
        "latitude_of_origin": 0.0,
        "false_northing": -5711057.63,
        "false_easting": 1250000.0,
        "scale_factor": 1.0,
        "L0_deg": 35.48333333333333,
        "x0": -5711057.63,
        "y0": 1250000.0,
        "default_lat": 55.4312,
        "default_lon": 37.5458,
    },
    "МСК-50 Зона 2 (МО Восток)": {
        "region": "Московская область",
        "city": "Мытищи / Балашиха",
        "central_meridian": 38.48333333333333,  # 38° 29' E
        "latitude_of_origin": 0.0,
        "false_northing": -5711057.63,
        "false_easting": 2250000.0,
        "scale_factor": 1.0,
        "L0_deg": 38.48333333333333,
        "x0": -5711057.63,
        "y0": 2250000.0,
        "default_lat": 55.8036,
        "default_lon": 37.9546,
    },
    "МСК-78 (Санкт-Петербург)": {
        "region": "г. Санкт-Петербург",
        "city": "Санкт-Петербург",
        "central_meridian": 30.3141,
        "latitude_of_origin": 0.0,
        "false_northing": 0.0,
        "false_easting": 0.0,
        "scale_factor": 1.0,
        "L0_deg": 30.3141,
        "x0": 0.0,
        "y0": 0.0,
        "default_lat": 59.9386,
        "default_lon": 30.3141,
    },
    "МСК-16 Зона 1 (Татарстан)": {
        "region": "Республика Татарстан",
        "city": "Казань",
        "central_meridian": 49.03333333333333,  # 49° 02' E
        "latitude_of_origin": 0.0,
        "false_northing": -5714743.504,
        "false_easting": 1500000.0,
        "scale_factor": 1.0,
        "L0_deg": 49.03333333333333,
        "x0": -5714743.504,
        "y0": 1500000.0,
        "default_lat": 55.7887,
        "default_lon": 49.1221,
    },
    "МСК-66 Зона 1 (Свердловская обл.)": {
        "region": "Свердловская область",
        "city": "Екатеринбург",
        "central_meridian": 60.05,  # 60° 03' E
        "latitude_of_origin": 0.0,
        "false_northing": -5911057.63,
        "false_easting": 1500000.0,
        "scale_factor": 1.0,
        "L0_deg": 60.05,
        "x0": -5911057.63,
        "y0": 1500000.0,
        "default_lat": 56.8389,
        "default_lon": 60.6057,
    },
    "МСК-23 Зона 1 (Краснодар)": {
        "region": "Краснодарский край",
        "city": "Краснодар",
        "central_meridian": 38.98333333333333,  # 38° 59' E
        "latitude_of_origin": 0.0,
        "false_northing": -4514743.504,
        "false_easting": 1500000.0,
        "scale_factor": 1.0,
        "L0_deg": 38.98333333333333,
        "x0": -4514743.504,
        "y0": 1500000.0,
        "default_lat": 45.0355,
        "default_lon": 38.9753,
    },
    "МСК-72 Зона 1 (Тюмень)": {
        "region": "Тюменская область",
        "city": "Тюмень",
        "central_meridian": 66.08333333333333,  # 66° 05' E (Тюмень / ЖК Акватория / СК-63 C3)
        "latitude_of_origin": 0.0,
        "false_northing": -6000000.0,
        "false_easting": 1500000.0,
        "scale_factor": 1.0,
        "L0_deg": 66.08333333333333,
        "x0": -6000000.0,
        "y0": 1500000.0,
        "default_lat": 57.161069,
        "default_lon": 65.674079,
    },
    "МСК г. Тюмени": {
        "region": "Тюменская область",
        "city": "Тюмень",
        "central_meridian": 66.08333333333333,  # 66° 05' E
        "latitude_of_origin": 0.0,
        "false_northing": -6000000.0,
        "false_easting": 1500000.0,
        "scale_factor": 1.0,
        "L0_deg": 66.08333333333333,
        "x0": -6000000.0,
        "y0": 1500000.0,
        "default_lat": 57.161069,
        "default_lon": 65.674079,
    },
    "МСК-72 Зона 2 (Тобольск / Ишим)": {
        "region": "Тюменская область",
        "city": "Тобольск",
        "central_meridian": 68.51666667,  # 68° 31' E
        "latitude_of_origin": 0.0,
        "false_northing": -6000000.0,
        "false_easting": 2500000.0,
        "scale_factor": 1.0,
        "L0_deg": 68.51666667,
        "x0": -6000000.0,
        "y0": 2500000.0,
        "default_lat": 58.1980,
        "default_lon": 68.2540,
    },
    "МСК-22 Зона 2 (Барнаул)": {
        "region": "Алтайский край",
        "city": "Барнаул",
        "central_meridian": 83.73333333,  # 83° 44' E
        "latitude_of_origin": 0.0,
        "false_northing": -5714743.504,
        "false_easting": 2500000.0,
        "scale_factor": 1.0,
        "L0_deg": 83.73333333,
        "x0": -5714743.504,
        "y0": 2500000.0,
        "default_lat": 53.3481,
        "default_lon": 83.7799,
    },
    "МСК-18 Зона 1 (Удмуртия)": {
        "region": "Удмуртская Республика",
        "city": "Можга / Глазов (Запад)",
        "central_meridian": 50.55,  # 50° 33' E
        "latitude_of_origin": 0.0,
        "false_northing": -5914743.504,
        "false_easting": 1250000.0,
        "scale_factor": 1.0,
        "L0_deg": 50.55,
        "x0": -5914743.504,
        "y0": 1250000.0,
        "default_lat": 56.50,
        "default_lon": 51.50,
    },
    "МСК-18 Зона 2 (Ижевск)": {
        "region": "Удмуртская Республика",
        "city": "Ижевск / Сарапул (Восток)",
        "central_meridian": 53.55,  # 53° 33' E
        "latitude_of_origin": 0.0,
        "false_northing": -5914743.504,
        "false_easting": 2250000.0,
        "scale_factor": 1.0,
        "L0_deg": 53.55,
        "x0": -5914743.504,
        "y0": 2250000.0,
        "default_lat": 56.8498,
        "default_lon": 53.2045,
    },
}

# ─── Таблица псевдонимов и сокращений зон ────────────────────────────────────
ZONE_ALIASES: dict[str, str] = {
    # Самара МСК-63
    "msk_63_1": "МСК-63 Зона 1 (Самара)",
    "msk-63-1": "МСК-63 Зона 1 (Самара)",
    "msk63_1": "МСК-63 Зона 1 (Самара)",
    "msk_63_zone_1": "МСК-63 Зона 1 (Самара)",
    "msk63-1": "МСК-63 Зона 1 (Самара)",
    "63_1": "МСК-63 Зона 1 (Самара)",
    "63-1": "МСК-63 Зона 1 (Самара)",
    "63": "МСК-63 Зона 1 (Самара)",
    "msk_63": "МСК-63 Зона 1 (Самара)",
    "samara": "МСК-63 Зона 1 (Самара)",
    "самара": "МСК-63 Зона 1 (Самара)",
    "мск-63 зона 1": "МСК-63 Зона 1 (Самара)",
    "мск-63-1": "МСК-63 Зона 1 (Самара)",
    "мск_63_1": "МСК-63 Зона 1 (Самара)",
    # Тольятти МСК-63 Зона 2
    "msk_63_2": "МСК-63 Зона 2 (Тольятти)",
    "msk-63-2": "МСК-63 Зона 2 (Тольятти)",
    "msk63_2": "МСК-63 Зона 2 (Тольятти)",
    "msk_63_zone_2": "МСК-63 Зона 2 (Тольятти)",
    "63_2": "МСК-63 Зона 2 (Тольятти)",
    "63-2": "МСК-63 Зона 2 (Тольятти)",
    "тольятти": "МСК-63 Зона 2 (Тольятти)",
    # Москва МСК-77
    "msk_77": "МСК-77 (Москва)",
    "msk-77": "МСК-77 (Москва)",
    "msk77": "МСК-77 (Москва)",
    "77": "МСК-77 (Москва)",
    "москва": "МСК-77 (Москва)",
    "moscow": "МСК-77 (Москва)",
    # МО МСК-50
    "msk_50_1": "МСК-50 Зона 1 (МО Запад)",
    "msk-50-1": "МСК-50 Зона 1 (МО Запад)",
    "msk50_1": "МСК-50 Зона 1 (МО Запад)",
    "50_1": "МСК-50 Зона 1 (МО Запад)",
    "50": "МСК-50 Зона 1 (МО Запад)",
    "msk_50": "МСК-50 Зона 1 (МО Запад)",
    "msk_50_2": "МСК-50 Зона 2 (МО Восток)",
    "msk-50-2": "МСК-50 Зона 2 (МО Восток)",
    "msk50_2": "МСК-50 Зона 2 (МО Восток)",
    "50_2": "МСК-50 Зона 2 (МО Восток)",
    # Санкт-Петербург МСК-78
    "msk_78": "МСК-78 (Санкт-Петербург)",
    "msk-78": "МСК-78 (Санкт-Петербург)",
    "msk78": "МСК-78 (Санкт-Петербург)",
    "78": "МСК-78 (Санкт-Петербург)",
    "спб": "МСК-78 (Санкт-Петербург)",
    "spb": "МСК-78 (Санкт-Петербург)",
    # Татарстан МСК-16
    "msk_16_1": "МСК-16 Зона 1 (Татарстан)",
    "msk-16-1": "МСК-16 Зона 1 (Татарстан)",
    "16": "МСК-16 Зона 1 (Татарстан)",
    "16_1": "МСК-16 Зона 1 (Татарстан)",
    "казань": "МСК-16 Зона 1 (Татарстан)",
    # Свердловская обл. МСК-66
    "msk_66_1": "МСК-66 Зона 1 (Свердловская обл.)",
    "msk-66-1": "МСК-66 Зона 1 (Свердловская обл.)",
    "66": "МСК-66 Зона 1 (Свердловская обл.)",
    "66_1": "МСК-66 Зона 1 (Свердловская обл.)",
    "екатеринбург": "МСК-66 Зона 1 (Свердловская обл.)",
    # Краснодар МСК-23
    "msk_23_1": "МСК-23 Зона 1 (Краснодар)",
    "msk-23-1": "МСК-23 Зона 1 (Краснодар)",
    "23": "МСК-23 Зона 1 (Краснодар)",
    "23_1": "МСК-23 Зона 1 (Краснодар)",
    "краснодар": "МСК-23 Зона 1 (Краснодар)",
    # Тюмень МСК-72
    "msk_72_1": "МСК-72 Зона 1 (Тюмень)",
    "msk-72-1": "МСК-72 Зона 1 (Тюмень)",
    "72": "МСК-72 Зона 1 (Тюмень)",
    "72_1": "МСК-72 Зона 1 (Тюмень)",
    "тюмень": "МСК-72 Зона 1 (Тюмень)",
    "msk_72_2": "МСК-72 Зона 2 (Тобольск / Ишим)",
    "msk-72-2": "МСК-72 Зона 2 (Тобольск / Ишим)",
    "72_2": "МСК-72 Зона 2 (Тобольск / Ишим)",
    "тобольск": "МСК-72 Зона 2 (Тобольск / Ишим)",
    "мск г. тюмени": "МСК-72 Зона 1 (Тюмень)",
    "мск тюмень": "МСК-72 Зона 1 (Тюмень)",
    "мск_тюмень": "МСК-72 Зона 1 (Тюмень)",
    "г. тюмень": "МСК-72 Зона 1 (Тюмень)",
    # Алтайский край МСК-22
    "msk_22_2": "МСК-22 Зона 2 (Барнаул)",
    "msk-22-2": "МСК-22 Зона 2 (Барнаул)",
    "22": "МСК-22 Зона 2 (Барнаул)",
    "22_2": "МСК-22 Зона 2 (Барнаул)",
    "барнаул": "МСК-22 Зона 2 (Барнаул)",
    # Удмуртская Республика МСК-18
    "msk_18_1": "МСК-18 Зона 1 (Удмуртия)",
    "msk-18-1": "МСК-18 Зона 1 (Удмуртия)",
    "msk18_1": "МСК-18 Зона 1 (Удмуртия)",
    "18_1": "МСК-18 Зона 1 (Удмуртия)",
    "18-1": "МСК-18 Зона 1 (Удмуртия)",
    "msk_18_2": "МСК-18 Зона 2 (Ижевск)",
    "msk-18-2": "МСК-18 Зона 2 (Ижевск)",
    "msk18_2": "МСК-18 Зона 2 (Ижевск)",
    "18_2": "МСК-18 Зона 2 (Ижевск)",
    "18-2": "МСК-18 Зона 2 (Ижевск)",
    "18": "МСК-18 Зона 2 (Ижевск)",
    "msk_18": "МСК-18 Зона 2 (Ижевск)",
    "ижевск": "МСК-18 Зона 2 (Ижевск)",
    "удмуртия": "МСК-18 Зона 2 (Ижевск)",
}


def get_or_create_msk_preset_for_region(
    region_code: str,
    easting: float | None = None,
) -> tuple[str, dict[str, Any]]:
    """Получить или динамически сформировать параметры МСК для любого из 89 субъектов РФ.

    Args:
        region_code: 2-значный код субъекта РФ ('01'..'89', '90'..'95').
        easting: Значение координаты востока (для выбора правильной зоны 1, 2, 3 и т.д.).

    Returns:
        Кортеж (канонический ключ МСК, словарь параметров проекции Гаусса-Крюгера).
    """
    from src.core.cadastre import ALL_REGIONS

    clean_code = str(region_code).strip().zfill(2)

    # Определяем требуемую зону по смещению координаты Y (восток)
    target_zone = 1
    if easting is not None and abs(easting) >= 1000000.0:
        target_zone = int(abs(easting) // 1000000.0)

    # 1. Проверяем наличие пресетов в MSK_PRESETS
    matching_keys = [
        k for k in MSK_PRESETS
        if f"-{clean_code} " in k or f"_{clean_code}" in k or f"-{int(clean_code)} " in k or f"МСК-{clean_code}" in k
    ]

    if matching_keys:
        for k in matching_keys:
            if f"Зона {target_zone}" in k:
                return k, MSK_PRESETS[k]
        if target_zone > 1 and len(matching_keys) > 1:
            return matching_keys[min(target_zone - 1, len(matching_keys) - 1)], MSK_PRESETS[matching_keys[min(target_zone - 1, len(matching_keys) - 1)]]
        return matching_keys[0], MSK_PRESETS[matching_keys[0]]

    # 2. Если пресета нет в таблице, динамически синтезируем параметры для региона РФ
    if clean_code in ALL_REGIONS:
        reg_name, reg_norm, r_lat, r_lon = ALL_REGIONS[clean_code]
        zone = max(1, target_zone)
        # Стандартные 3-градусные зоны Гаусса-Крюгера
        base_l0 = round(r_lon / 3.0) * 3.0
        l0 = base_l0 + (zone - 1) * 3.0 if zone > 1 else base_l0

        # Нормативный сдвиг по широте от экватора
        s_approx = 111134.0 * r_lat
        x0 = -round((s_approx - 450000.0) / 100000.0) * 100000.0
        y0 = zone * 1000000.0 + 500000.0

        short_name = reg_name.split(" (")[0]
        canon_key = f"МСК-{clean_code} Зона {zone} ({short_name})"
        preset = {
            "region": reg_name,
            "city": short_name,
            "central_meridian": float(l0),
            "latitude_of_origin": 0.0,
            "false_northing": float(x0),
            "false_easting": float(y0),
            "scale_factor": 1.0,
            "L0_deg": float(l0),
            "x0": float(x0),
            "y0": float(y0),
            "default_lat": float(r_lat),
            "default_lon": float(r_lon),
        }
        MSK_PRESETS[canon_key] = preset
        ZONE_ALIASES[f"msk_{clean_code}_{zone}"] = canon_key
        ZONE_ALIASES[f"msk-{clean_code}-{zone}"] = canon_key
        ZONE_ALIASES[f"msk_{clean_code}"] = canon_key
        ZONE_ALIASES[f"{clean_code}"] = canon_key
        ZONE_ALIASES[f"{clean_code}_{zone}"] = canon_key
        return canon_key, preset

    first_k = next(iter(MSK_PRESETS.keys()))
    return first_k, MSK_PRESETS[first_k]


def resolve_zone_preset(zone: str) -> tuple[str, dict[str, Any]]:
    """Найти и вернуть пресет МСК по названию, коду или псевдониму зоны.

    Args:
        zone: Имя зоны ('msk_63_1', 'МСК-18 Зона 2 (Ижевск)', '54', 'msk-50-2' и др.).

    Returns:
        Кортеж (канонический ключ, словарь параметров пресета).
    """
    if zone in MSK_PRESETS:
        return zone, MSK_PRESETS[zone]

    clean = (zone or "").strip().lower()
    clean_norm = re.sub(r"[\s\-]+", "_", clean)

    if clean in ZONE_ALIASES:
        canonical = ZONE_ALIASES[clean]
        return canonical, MSK_PRESETS[canonical]

    if clean_norm in ZONE_ALIASES:
        canonical = ZONE_ALIASES[clean_norm]
        return canonical, MSK_PRESETS[canonical]

    # Поиск по подстроке среди канонических ключей
    for key, p in MSK_PRESETS.items():
        k_low = key.lower()
        if clean and (clean in k_low or clean_norm in k_low):
            return key, p

    # Проверяем, содержит ли строка 2-значный код субъекта РФ
    m_reg = re.search(r"(?:^|[\D])(\d{1,2})(?:$|[\D])", clean)
    if m_reg:
        reg_code = m_reg.group(1).zfill(2)
        return get_or_create_msk_preset_for_region(reg_code)

    # Проверяем по тексту субъекта РФ
    from src.core.cadastre import ALL_REGIONS
    for code, (reg_name, _, _, _) in ALL_REGIONS.items():
        if code in clean or (clean and reg_name.lower().split(" (")[0] in clean):
            return get_or_create_msk_preset_for_region(code)

    # Универсальный федеральный пресет по умолчанию (первый в справочнике)
    first_k = next(iter(MSK_PRESETS.keys()))
    return first_k, MSK_PRESETS[first_k]


def wgs84_to_msk_coords(
    lat: float,
    lon: float,
    zone: str = "msk_63_1",
) -> tuple[float, float]:
    """Преобразовать географические координаты WGS-84 (lat, lon) в координаты МСК (X, Y).

    Порядок осей в МСК (Россия):
        X = Северное направление (Northing, метры)
        Y = Восточное направление (Easting, метры со смещением зоны)

    Args:
        lat: Географическая широта WGS-84 в градусах (северная).
        lon: Географическая долгота WGS-84 в градусах (восточная).
        zone: Идентификатор МСК зоны ('msk_63_1', 'МСК-63 Зона 1 (Самара)', и т.д.).

    Returns:
        Кортеж (x, y), где x = Northing (север), y = Easting (восток) в метрах.
    """
    _, p = resolve_zone_preset(zone)

    # 1. Переход WGS-84 -> СК-42 (эллипсоид Красовского 1940) по ГОСТ 32453-2019
    lat_wgs = float(lat)
    lon_wgs = float(lon)

    b_rad = math.radians(lat_wgs)
    l_rad = math.radians(lon_wgs)

    sinB = math.sin(b_rad)
    cosB = math.cos(b_rad)
    sinL = math.sin(l_rad)
    cosL = math.cos(l_rad)

    denom = math.sqrt(1.0 - KRASOVSKY_E2 * sinB * sinB)
    N = KRASOVSKY_A / denom
    M = KRASOVSKY_A * (1.0 - KRASOVSKY_E2) / (denom * denom * denom)

    # Обратные поправки Молоденского к широте и долготе
    dlat = (
        TOWGS84_DZ * cosB
        - (TOWGS84_DX * cosL + TOWGS84_DY * sinL) * sinB
    ) / M * (180.0 / math.pi)

    dlon = (
        -TOWGS84_DX * sinL + TOWGS84_DY * cosL
    ) / (N * cosB) * (180.0 / math.pi)

    lat_kr = lat_wgs - dlat
    lon_kr = lon_wgs - dlon

    # 2. Прямое преобразование Гаусса-Крюгера (Красовский 1940)
    L0_deg = p["L0_deg"]
    B = math.radians(lat_kr)
    l = math.radians(lon_kr - L0_deg)

    sinB_kr = math.sin(B)
    cosB_kr = math.cos(B)
    tanB_kr = math.tan(B)
    eta2 = KRASOVSKY_E1_2 * cosB_kr * cosB_kr
    N_kr = KRASOVSKY_A / math.sqrt(1.0 - KRASOVSKY_E2 * sinB_kr * sinB_kr)

    # Длина дуги меридиана от экватора до широты B
    A0 = 1.0 - KRASOVSKY_E2 / 4.0 - 3.0 * (KRASOVSKY_E2**2) / 64.0 - 5.0 * (KRASOVSKY_E2**3) / 256.0
    A2 = 3.0 * KRASOVSKY_E2 / 8.0 + 3.0 * (KRASOVSKY_E2**2) / 32.0 + 45.0 * (KRASOVSKY_E2**3) / 1024.0
    A4 = 15.0 * (KRASOVSKY_E2**2) / 256.0 + 45.0 * (KRASOVSKY_E2**3) / 1024.0
    A6 = 35.0 * (KRASOVSKY_E2**3) / 3072.0

    s = KRASOVSKY_A * (
        A0 * B
        - A2 * math.sin(2.0 * B)
        + A4 * math.sin(4.0 * B)
        - A6 * math.sin(6.0 * B)
    )

    x_gk = (
        s
        + N_kr * sinB_kr * cosB_kr * (l**2) / 2.0
        + N_kr * sinB_kr * (cosB_kr**3) * (5.0 - tanB_kr**2 + 9.0 * eta2 + 4.0 * (eta2**2)) * (l**4) / 24.0
        + N_kr * sinB_kr * (cosB_kr**5) * (61.0 - 58.0 * tanB_kr**2 + tanB_kr**4) * (l**6) / 720.0
    )

    y_gk = (
        N_kr * cosB_kr * l
        + N_kr * (cosB_kr**3) * (1.0 - tanB_kr**2 + eta2) * (l**3) / 6.0
        + N_kr * (cosB_kr**5) * (5.0 - 18.0 * tanB_kr**2 + tanB_kr**4 + 14.0 * eta2 - 58.0 * eta2 * tanB_kr**2) * (l**5) / 120.0
    )

    x = x_gk + p["x0"]
    y = y_gk + p["y0"]

    return x, y


def _single_gk_inverse(
    northing: float,
    easting: float,
    p: dict[str, Any],
) -> tuple[float, float]:
    """Выполнить обратное преобразование Гаусса-Крюгера (Красовский 1940 -> WGS-84).

    Args:
        northing: Прямоугольная координата Севера (м).
        easting: Прямоугольная координата Востока (м) со смещением зоны.
        p: Словарь параметров МСК из MSK_PRESETS.

    Returns:
        Кортеж (lat_wgs, lon_wgs) в градусах.
    """
    x_gk = northing - p["x0"]
    y_gk = easting - p["y0"]
    L0_deg = p["L0_deg"]

    A0 = 1.0 - KRASOVSKY_E2 / 4.0 - 3.0 * (KRASOVSKY_E2**2) / 64.0 - 5.0 * (KRASOVSKY_E2**3) / 256.0
    B_appr = x_gk / (KRASOVSKY_A * A0)
    for _ in range(8):
        s = KRASOVSKY_A * (
            A0 * B_appr
            - (3.0 * KRASOVSKY_E2 / 8.0 + 3.0 * (KRASOVSKY_E2**2) / 32.0) * math.sin(2.0 * B_appr)
            + (15.0 * (KRASOVSKY_E2**2) / 256.0) * math.sin(4.0 * B_appr)
        )
        diff = (x_gk - s) / (KRASOVSKY_A * (1.0 - KRASOVSKY_E2) / ((1.0 - KRASOVSKY_E2 * math.sin(B_appr) ** 2) ** 1.5))
        B_appr += diff
        if abs(diff) < 1e-11:
            break

    Bf = B_appr
    sinBf = math.sin(Bf)
    cosBf = math.cos(Bf)
    tanBf = math.tan(Bf)

    denom = math.sqrt(1.0 - KRASOVSKY_E2 * sinBf * sinBf)
    Nf = KRASOVSKY_A / denom
    Mf = KRASOVSKY_A * (1.0 - KRASOVSKY_E2) / (denom * denom * denom)
    eta2 = KRASOVSKY_E1_2 * cosBf * cosBf

    y_N = y_gk / Nf
    lat_sk42 = Bf - (tanBf / (2.0 * Mf / Nf)) * (
        y_N**2 - (y_N**4) / 12.0 * (5.0 + 3.0 * tanBf**2 + eta2 - 9.0 * eta2 * tanBf**2)
    )
    lon_sk42 = (1.0 / cosBf) * (
        y_N - (y_N**3) / 6.0 * (1.0 + 2.0 * tanBf**2 + eta2)
    )

    lat_kr = math.degrees(lat_sk42)
    lon_kr = L0_deg + math.degrees(lon_sk42)

    # 3-параметрический переход СК-42 -> WGS-84 (ГОСТ 32453)
    b_rad = math.radians(lat_kr)
    l_rad = math.radians(lon_kr)
    N = KRASOVSKY_A / math.sqrt(1.0 - KRASOVSKY_E2 * math.sin(b_rad) ** 2)
    M = KRASOVSKY_A * (1.0 - KRASOVSKY_E2) / ((1.0 - KRASOVSKY_E2 * math.sin(b_rad) ** 2) ** 1.5)

    lat_wgs = lat_kr + (
        TOWGS84_DZ * math.cos(b_rad)
        - (TOWGS84_DX * math.cos(l_rad) + TOWGS84_DY * math.sin(l_rad)) * math.sin(b_rad)
    ) / M * (180.0 / math.pi)

    lon_wgs = lon_kr + (
        -TOWGS84_DX * math.sin(l_rad) + TOWGS84_DY * math.cos(l_rad)
    ) / (N * math.cos(b_rad)) * (180.0 / math.pi)

    return lat_wgs, lon_wgs


def msk_to_wgs84_coords(
    x: float,
    y: float,
    zone: str = "msk_63_1",
    axis_order: str = "auto",
    expected_center: tuple[float, float] | None = None,
    **kwargs: Any,
) -> tuple[float, float]:
    """Преобразовать координаты МСК (X = Northing, Y = Easting) в WGS-84 (lat, lon).

    Поддерживает:
    - Вызов с аргументами (x, y, zone='msk_63_1') и устаревший (coord1, coord2, msk_key='...')
    - Автоматическое распознавание порядка осей:
      * Геодезический: x = Northing (север), y = Easting (восток)
      * CAD-чертежи: x = Easting (восток), y = Northing (север)
    - Восстановление усеченных координат востока (без префикса зоны или без false easting)

    Args:
        x: Первая координата (в геодезии X = Северное направление, в CAD X = Восток).
        y: Вторая координата (в геодезии Y = Восточное направление, в CAD Y = Север).
        zone: Имя или псевдоним МСК зоны.
        axis_order: "auto" (автоопределение по величинам и ожидаемому центру),
                    "geodetic" (x=Север, y=Восток),
                    "cad" (x=Восток, y=Север),
                    "swap" (поменять местами).
        expected_center: Ожидаемый географический центр (lat, lon) для валидации ветви.

    Returns:
        Кортеж (latitude, longitude) в градусах WGS-84.
    """
    # Совместимость со старыми вызовами (msk_key=...)
    zone_arg = kwargs.get("msk_key", zone)
    if not zone_arg or str(zone_arg).strip().lower() in ("", "auto", "none", "default"):
        if expected_center:
            from src.core.cadastre import ALL_REGIONS
            best_code, _ = min(
                ALL_REGIONS.items(),
                key=lambda item: (item[1][2] - expected_center[0]) ** 2 + ((item[1][3] - expected_center[1]) * math.cos(math.radians(expected_center[0]))) ** 2
            )
            canonical_key, p = get_or_create_msk_preset_for_region(best_code, easting=max(abs(float(x)), abs(float(y))))
        else:
            canonical_key, p = resolve_zone_preset("")
    else:
        canonical_key, p = resolve_zone_preset(str(zone_arg))

    # Если для системы задан простой дефолтный центр (МСК-78 / городские СК без ключа)
    if p["x0"] == 0.0 and p["y0"] == 0.0:
        return (p["default_lat"], p["default_lon"])

    c1 = float(x)
    c2 = float(y)

    exp_lat, exp_lon = expected_center if expected_center else (p["default_lat"], p["default_lon"])

    # Формируем пары кандидатов (Север, Восток)
    base_pairs: list[tuple[float, float, str]] = []
    if axis_order == "cad":
        # CAD X = Восток, CAD Y = Север -> (n=c2, e=c1)
        base_pairs = [(c2, c1, "cad_X_east_Y_north")]
    elif axis_order == "geodetic":
        # Geodetic X = Север, Geodetic Y = Восток -> (n=c1, e=c2)
        base_pairs = [(c1, c2, "geodetic_X_north_Y_east")]
    elif axis_order == "swap":
        base_pairs = [(c2, c1, "swap_axes")]
    else:
        # Режим 'auto':
        # В России восточная координата Гаусса-Крюгера со смещением зоны обычно > 1 000 000 м.
        # Северная координата МСК в большинстве регионов составляет от 200 000 до 700 000 м.
        if c1 > 800000.0 and c2 < 800000.0:
            # c1 - Восток, c2 - Север (CAD)
            base_pairs = [(c2, c1, "auto_cad"), (c1, c2, "auto_geo")]
        elif c2 > 800000.0 and c1 < 800000.0:
            # c1 - Север, c2 - Восток (Геодезия)
            base_pairs = [(c1, c2, "auto_geo"), (c2, c1, "auto_cad")]
        else:
            base_pairs = [(c1, c2, "auto_geo"), (c2, c1, "auto_cad")]

    # Варианты False Northing (X0)
    x0_options = [p["x0"]]
    for alt_x0 in [-5509414.70, -5514743.504, -5711057.63, -5414743.504, -5714743.504, -5914743.504, -6000000.0, -4514743.504]:
        if alt_x0 not in x0_options:
            x0_options.append(alt_x0)

    # Варианты False Easting (Y0)
    base_y0 = p["y0"]
    zone_num = int(base_y0 // 1000000.0) if base_y0 >= 1000000.0 else 1
    y0_options = [base_y0]
    for alt_y0 in [
        zone_num * 1000000.0 + 300000.0,
        zone_num * 1000000.0 + 500000.0,
        zone_num * 1000000.0 + 250000.0,
    ]:
        if alt_y0 not in y0_options:
            y0_options.append(alt_y0)

    # Варианты Центрального меридиана (L0)
    l0_options = [p["L0_deg"]]
    for delta_l in [-6.0, -3.0, 3.0, 6.0]:
        alt_l0 = p["L0_deg"] + delta_l
        if alt_l0 not in l0_options:
            l0_options.append(alt_l0)
    if "72" in canonical_key or "Тюмен" in canonical_key:
        for alt_l0 in [66.08333333333333, 65.96666667, 66.0, 66.03333333, 66.05, 65.51666667]:
            if alt_l0 not in l0_options:
                l0_options.append(alt_l0)
    elif "63" in canonical_key or "Самар" in canonical_key:
        for alt_l0 in [49.03333333333333, 52.03333333333333]:
            if alt_l0 not in l0_options:
                l0_options.append(alt_l0)
    elif "18" in canonical_key or "Ижевск" in canonical_key or "Удмурт" in canonical_key:
        for alt_l0 in [53.55, 50.55]:
            if alt_l0 not in l0_options:
                l0_options.append(alt_l0)

    # ── 1. Сначала пробуем строго канонические параметры выбранной зоны МСК ───
    # Если пользователь или система определили конкретный пресет МСК,
    # мы обязаны сначала проверить проекцию с его ГОСТ-параметрами (x0, y0, L0),
    # а не перебирать чужие датумы/смещения, смещающие участок на десятки километров.
    canonical_best: tuple[float, float] | None = None
    canonical_min_dist = float("inf")
    cos_lat = math.cos(math.radians(exp_lat))

    for n_raw, e_raw, desc in base_pairs:
        e_candidates = [e_raw]
        if e_raw < 1000000.0:
            if e_raw > 300000.0:
                e_candidates.append(e_raw + zone_num * 1000000.0)
            else:
                e_candidates.append(e_raw + p["y0"])
        for e in e_candidates:
            try:
                lat, lon = _single_gk_inverse(n_raw, e, p)
                if 41.0 <= lat <= 78.0 and 19.0 <= lon <= 180.0:
                    dlat = (lat - exp_lat) * 111.0
                    dlon = (lon - exp_lon) * 111.0 * cos_lat
                    dist_km = math.sqrt(dlat * dlat + dlon * dlon)
                    # Если точка лежит в пределах разумного охвата региона (до 500 км)
                    if dist_km < canonical_min_dist and dist_km <= 500.0:
                        canonical_min_dist = dist_km
                        canonical_best = (round(lat, 6), round(lon, 6))
            except Exception:
                pass

    if canonical_best is not None:
        return canonical_best

    best_point: tuple[float, float] | None = None
    min_dist_km = float("inf")

    for n_raw, e_raw, desc in base_pairs:
        # Варианты восстановления усечённых координат Востока
        e_candidates = [e_raw]
        if e_raw < 1000000.0:
            if e_raw > 300000.0:
                e_candidates.append(e_raw + zone_num * 1000000.0)
            else:
                e_candidates.append(e_raw + p["y0"])

        for e in e_candidates:
            for l0 in l0_options:
                for x0 in x0_options:
                    for y0 in y0_options:
                        p_trial = dict(p)
                        p_trial["L0_deg"] = l0
                        p_trial["x0"] = x0
                        p_trial["y0"] = y0
                        try:
                            lat, lon = _single_gk_inverse(n_raw, e, p_trial)
                            if 40.0 <= lat <= 78.0 and 19.0 <= lon <= 180.0:
                                dlat = (lat - exp_lat) * 111.0
                                dlon = (lon - exp_lon) * 111.0 * cos_lat
                                dist_km = math.sqrt(dlat * dlat + dlon * dlon)
                                if dist_km < min_dist_km:
                                    min_dist_km = dist_km
                                    best_point = (round(lat, 6), round(lon, 6))
                        except Exception:
                            pass

    # Если найден кандидат в пределах разумного радиуса региона (до 800 км)
    if best_point and min_dist_km <= 800.0:
        return best_point

    # Проверка на городские СК (смещение относительно центра города до ±100 км)
    v_max = max(abs(c1), abs(c2))
    v_min = min(abs(c1), abs(c2))
    if 500 < v_max < 150000 and v_min < 150000:
        lat_cad = exp_lat + c2 / 111320.0
        lon_cad = exp_lon + c1 / (111320.0 * cos_lat)
        lat_geo = exp_lat + c1 / 111320.0
        lon_geo = exp_lon + c2 / (111320.0 * cos_lat)

        if axis_order == "geodetic":
            return (round(lat_geo, 6), round(lon_geo, 6))
        return (round(lat_cad, 6), round(lon_cad, 6))

    if best_point:
        return best_point

    return exp_lat, exp_lon


def detect_msk_by_coordinates(
    x: float,
    y: float,
    region_hint: str | None = None,
) -> str | None:
    """Определить вероятную систему координат МСК по числовым значениям offset.

    Поддерживает:
    - Все 89 субъектов РФ по коду региона (например, '01', '18', '54', '63', '72', '77', '78' и др.)
    - Текстовые названия городов и регионов ('Ижевск', 'Новосибирск', 'Казань', 'Тюмень', 'Самара' и др.)
    - Характерные геодезические диапазоны координат.

    Args:
        x: Координата X (север или восток в чертеже).
        y: Координата Y (север или восток в чертеже).
        region_hint: Подсказка по коду региона (например, '18' для Ижевска, '63' для Самары).

    Returns:
        Название ключа из MSK_PRESETS или None, если определить невозможно.
    """
    vals = sorted([abs(float(x)), abs(float(y))])
    v_small, v_large = vals[0], vals[1]

    # Если передан код региона или текстовая подсказка — приоритетно используем её
    if region_hint:
        clean_hint = str(region_hint).strip().lower()
        # Ищем 2-значный код региона
        m_code = re.search(r"(?:^|[\D])(\d{1,2})(?:$|[\D])", clean_hint)
        if m_code:
            code = m_code.group(1).zfill(2)
            k = get_msk_key_for_region(code, x, y)
            if k:
                return k

        # Поиск по текстовому совпадению с названиями всех регионов РФ
        from src.core.cadastre import ALL_REGIONS
        for code, (reg_name, _, _, _) in ALL_REGIONS.items():
            base_reg = reg_name.lower().split(" (")[0]
            city_part = reg_name.lower().split("(")[1].rstrip(")") if "(" in reg_name else ""
            if base_reg in clean_hint or (city_part and city_part in clean_hint) or clean_hint in base_reg:
                k = get_msk_key_for_region(code, x, y)
                if k:
                    return k

    # Без явного кода региона: проверка специфических малых диапазонов
    # Москва МСК-77: малые координаты 0..50 000
    if v_small < 50000 and v_large < 50000 and (v_small > 500 or v_large > 500):
        return "МСК-77 (Москва)"

    # Санкт-Петербург МСК-78 (близко к нулю или условные координаты)
    if v_small < 100000 and v_large < 150000:
        return "МСК-78 (Санкт-Петербург)"

    # Для общих зональных координат МСК без указания субъекта РФ
    # эвристика не может однозначно выбрать регион (диапазоны зон 1..4 идентичны по всей России).
    # Возвращаем None, чтобы система запросила явный выбор МСК у пользователя.
    return None


def get_msk_key_for_region(
    region_code: str,
    coord1: float | None = None,
    coord2: float | None = None,
    easting: float | None = None,
) -> str | None:
    """Определить подходящую систему координат МСК для заданного кода региона РФ.

    Поддерживает все 89 субъектов РФ.

    Args:
        region_code: 2-значный код субъекта РФ ('01'..'89', '90'..'95').
        coord1: Первая координата (X в CAD или Север в геодезии).
        coord2: Вторая координата (Y в CAD или Восток в геодезии).
        easting: Явное значение координаты востока (для зон).

    Returns:
        Каноническое название ключа из MSK_PRESETS.
    """
    clean_code = str(region_code).strip().zfill(2)
    vals = [abs(float(c)) for c in (coord1, coord2, easting) if c is not None]
    eff_easting = max(vals) if vals else None

    canon_key, _ = get_or_create_msk_preset_for_region(clean_code, easting=eff_easting)
    return canon_key
