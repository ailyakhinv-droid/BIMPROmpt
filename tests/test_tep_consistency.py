import math
import unittest
from unittest.mock import patch

from shapely.geometry import box

from src.models.building import Building, PlacedSection
from src.models.section import SectionType
from src.models.site import Site
from src.models.tep import TEP


class TestTEPConsistency(unittest.TestCase):
    """Тесты согласованности расчёта ТЭП (высота секций и парковки)."""

    def _make_sample_building(self, floors: int = 10, has_commercial_ground: bool = True) -> Building:
        sec_type = SectionType(
            id="test_sec",
            name="Тестовая секция",
            category="MIDDLE",
            width=20.0,
            depth=14.0,
            min_floors=5,
            max_floors=18,
            default_floors=floors,
            floor_area=280.0,
            apartments_per_floor={"1k": 2, "2k": 2},
            apt_areas={"1k": 40.0, "2k": 60.0},
            has_commercial_ground=has_commercial_ground,
            floor_height=3.15,
            ground_floor_height=4.20,
        )
        section = PlacedSection(
            section_type=sec_type,
            x=20.0,
            y=20.0,
            angle=0.0,
            floors=floors,
        )
        return Building(sections=[section])

    def test_max_height_uses_actual_section_height(self):
        """max_height_m должен брать реальную высоту PlacedSection.height, а не floors * 3.0."""
        building = self._make_sample_building(floors=10, has_commercial_ground=True)
        site = Site(boundary=box(0, 0, 100, 100))

        tep = TEP.from_placement(site=site, buildings=[building], config={"parking_ratio": 0.5})

        expected_height = round(4.20 + 9 * 3.15, 2)  # 32.55 м (> 10 * 3.0 = 30.0 м)
        self.assertEqual(tep.max_floors, 10)
        self.assertAlmostEqual(tep.max_height_m, expected_height, places=2)
        self.assertGreater(tep.max_height_m, tep.max_floors * 3.0)

    def test_parking_spaces_synced_with_territory_balance(self):
        """TEP.parking_spaces должен совпадать с tb_result.parking.required_total при расчёте баланса."""
        building = self._make_sample_building(floors=10, has_commercial_ground=True)
        site = Site(boundary=box(0, 0, 120, 120))

        # Задаём отличный от норматива parking_ratio, чтобы убедиться, что побеждает tb_result
        tep = TEP.from_placement(
            site=site,
            buildings=[building],
            config={"regional_norm_id": "russia_sp42", "parking_ratio": 0.1},
        )

        self.assertIsNotNone(tep.territory_balance)
        self.assertEqual(tep.parking_spaces, tep.territory_balance.parking.required_total)

    def test_parking_spaces_fallback_when_territory_balance_none(self):
        """При отсутствии регионального норматива (tb_result is None) используется fallback."""
        building = self._make_sample_building(floors=10, has_commercial_ground=True)
        site = Site(boundary=box(0, 0, 100, 100))

        with patch("src.core.regional_norms.get_regional_norm", return_value=None):
            tep = TEP.from_placement(
                site=site,
                buildings=[building],
                config={"regional_norm_id": "russia_sp42", "parking_ratio": 0.5},
            )

        self.assertIsNone(tep.territory_balance)
        self.assertEqual(tep.parking_spaces, math.ceil(tep.apartments_total * 0.5))


if __name__ == "__main__":
    unittest.main()
