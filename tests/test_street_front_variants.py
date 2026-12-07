import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from shapely.geometry import Polygon

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


class TestStreetFrontVariants(unittest.TestCase):
    def test_strict_h_max_filters_incompatible_sections(self):
        from dashboard_prototype.generator_service import get_config, get_library
        from src.core.placement import PlacementConfig, PlacementEngine
        from src.models.site import Site
        from src.placement.normative_limits import (
            is_section_compatible_with_height,
            section_min_height_m,
        )

        lib = get_library()
        cfg = get_config()

        # Verify section_min_height_m excludes mid_m2_24, mid_m5_15, tower_b1 at H_max=24.0
        for excluded_id in ("mid_m2_24", "mid_m5_15", "tower_b1"):
            sec = lib.get_by_id(excluded_id)
            self.assertIsNotNone(sec, f"Section {excluded_id} missing from library")
            self.assertGreater(section_min_height_m(sec), 24.0)
            self.assertFalse(is_section_compatible_with_height(sec, 24.0))

        site = Site(boundary=Polygon([(0, 0), (160, 0), (160, 140), (0, 140)]))
        site.compute_buildable_area(boundary_setback=6.0, red_line_setback=0.0)

        p_cfg = PlacementConfig(
            target_floors=12,
            max_sections_per_building=6,
            typology="STREET_FRONT",
            max_building_height_m=24.0,
            max_bcr=0.40,
            max_far=None,
        )
        engine = PlacementEngine(site, lib, cfg)
        buildings = engine.generate(p_cfg)
        self.assertGreater(len(buildings), 0, "Expected at least one building placed under H_max=24.0")

        placed_ids = set()
        for b in buildings:
            for s in b.sections:
                placed_ids.add(s.section_type.id)
                fh = getattr(s, "floor_height", None) or 3.0
                gfh = getattr(s, "ground_floor_height", None) or fh
                has_comm = getattr(s.section_type, "has_commercial_ground", False)
                first_h = gfh if has_comm else fh
                sec_h = first_h + (s.floors - 1) * fh
                self.assertLessEqual(sec_h, 24.0 + 1e-6, f"Section {s.section_type.id} height {sec_h} > 24.0m")

        self.assertNotIn("mid_m2_24", placed_ids)
        self.assertNotIn("mid_m5_15", placed_ids)
        self.assertNotIn("tower_b1", placed_ids)

    def test_meridian_sections_allowed_on_steep_edges_and_insolated(self):
        from dashboard_prototype.generator_service import get_config, get_library
        from src.core.insolation import InsolationCalculator, InsolationReport
        from src.core.placement import PlacementConfig, PlacementEngine
        from src.models.site import Site

        lib = get_library()
        cfg = get_config()

        # Tall meridional block (N-S long edges ~90 deg to horizontal)
        site = Site(boundary=Polygon([(0, 0), (90, 0), (90, 200), (0, 200)]))
        site.compute_buildable_area(boundary_setback=6.0, red_line_setback=0.0)

        p_cfg = PlacementConfig(
            target_floors=14,
            max_sections_per_building=6,
            typology="STREET_FRONT",
            max_building_height_m=45.0,
            max_bcr=0.40,
            max_far=None,
        )
        engine = PlacementEngine(site, lib, cfg)
        buildings = engine.generate(p_cfg)
        self.assertGreater(len(buildings), 0, "Expected buildings on meridional block")
        for b in buildings:
            self.assertEqual(b.typology, "STREET_FRONT")

        meridian_placed = [
            s for b in buildings for s in b.sections
            if getattr(s.section_type, "is_meridian", False)
        ]
        self.assertGreater(len(meridian_placed), 0, "Expected meridian sections on steep meridional edges")

        calc = InsolationCalculator(
            site_lat=55.75,
            site_lon=37.62,
            required_hours=2.0,
            grid_step_m=5.0,
            allow_intermittent=True,
            site_boundary=site.boundary,
        )
        report = calc.calculate_masterplan_insolation(
            buildings,
            include_surroundings=False,
            compute_surrounding_heatmap=False,
        )
        self.assertIsInstance(report, InsolationReport)
        self.assertGreater(len(report.facade_points), 0)

    def test_three_street_front_variants_without_parking_calibration(self):
        from dashboard_prototype.generator_service import run_pipeline

        with patch("src.geo.osm_surroundings.get_surrounding_buildings", return_value={"type": "FeatureCollection", "features": []}):
            res = run_pipeline({
                "site_mode": "concept",
                "concept_width": 200,
                "concept_depth": 180,
                "override_lat": 55.75,
                "override_lon": 37.62,
                "typology": "TOWER",  # Should be overridden/locked to STREET_FRONT
                "max_building_height_m": 45.0,
                "target_floors": 14,
                "max_bcr": 0.35,
                "max_far": 0.5,  # Should be disabled so only max_bcr limits density
                "only_ground_parking": True,  # Should NOT shrink/delete buildings
                "block_seed": 42,
                "min_block_area": 2500.0,
                "insolation_include_surroundings": False,
            })

        variants = res.get("variants", [])
        self.assertEqual(len(variants), 3, "Expected exactly 3 STREET_FRONT variants")

        for var in variants:
            self.assertEqual(var.get("typology"), "STREET_FRONT")
            self.assertIn("insolation", var)
            self.assertIsInstance(var["insolation"], dict)
            self.assertIn("compliance_rate_percent", var["insolation"])
            tep = var.get("tep", {})
            self.assertLessEqual(tep.get("bcr", 0.0), 0.35 + 1e-3)
            self.assertGreater(len(var.get("buildings", [])), 0)

        # Verify BSP roads_geojson and is_auto flag flowed into variant roads metadata
        roads_meta = variants[0].get("roads", {})
        self.assertIn("roads_geojson", roads_meta)
        self.assertGreater(roads_meta.get("sub_blocks_count", 0), 1)
        self.assertTrue(any(item.get("is_auto") for item in roads_meta.get("roads_items", [])))

        # Verify var_1 FAR wasn't blocked by max_far=0.5 (can exceed 0.5 when BCR=0.35 & H_max=45m)
        v1_far = variants[0]["tep"]["far"]
        self.assertGreater(v1_far, 0.5, f"Expected max_far=0.5 to be disabled, got FAR={v1_far}")

    def test_multi_block_proportional_bcr_no_empty_subblocks(self):
        from dashboard_prototype.generator_service import get_config, get_library
        from src.core.placement import PlacementConfig, PlacementEngine
        from src.core.road_slicer import RoadSliceResult
        from src.models.site import Site

        lib = get_library()
        cfg = get_config()

        # 5 sub-blocks of varying sizes/shapes inside a 260x220 site
        site = Site(boundary=Polygon([(0, 0), (260, 0), (260, 220), (0, 220)]))
        site.compute_buildable_area(boundary_setback=6.0, red_line_setback=0.0)

        sub_blocks = [
            Polygon([(8, 8), (120, 8), (120, 100), (8, 100)]),       # ~10,304 m2
            Polygon([(134, 8), (252, 8), (252, 100), (134, 100)]),   # ~10,856 m2
            Polygon([(8, 114), (90, 114), (90, 212), (8, 212)]),     # ~8,036 m2
            Polygon([(104, 114), (175, 114), (175, 212), (104, 212)]),  # ~6,958 m2
            Polygon([(189, 114), (252, 114), (252, 165), (189, 165)]),  # ~3,213 m2 (smaller/shorter block)
        ]
        site.roads_result = RoadSliceResult(
            roads_polygon=Polygon(),
            sub_blocks=sub_blocks,
            centerlines=[],
        )

        p_cfg = PlacementConfig(
            target_floors=9,
            max_sections_per_building=6,
            typology="STREET_FRONT",
            max_building_height_m=30.0,
            max_bcr=0.30,
            max_far=None,
        )
        engine = PlacementEngine(site, lib, cfg)
        buildings = engine.generate(p_cfg)
        self.assertGreater(len(buildings), 0)

        # Verify total BCR and H_max
        total_fp = sum(b.total_building_area for b in buildings)
        self.assertLessEqual(total_fp / site.area, 0.30 + 1e-3)
        for b in buildings:
            self.assertEqual(b.typology, "STREET_FRONT")
            self.assertLessEqual(b.height, 30.0 + 1e-6)

        # Verify NO viable sub-block (>= 1500 m2) is left empty
        for idx, block_poly in enumerate(sub_blocks):
            if block_poly.area >= 1500.0:
                in_block = [b for b in buildings if b.footprint.intersects(block_poly)]
                self.assertGreater(
                    len(in_block),
                    0,
                    f"Sub-block {idx} (area={block_poly.area:.1f} m2) was left empty!",
                )

    def test_strict_meridian_long_facade_insolation_never_leaves_failing_m(self):
        from dashboard_prototype.generator_service import get_library, run_pipeline
        from src.core.insolation import InsolationCalculator
        from src.models.building import Building, PlacedSection

        lib = get_library()
        m_sec = lib.get_by_id("mid_m8_9")
        lat_sec = lib.get_by_id("end_sh1_9")
        self.assertIsNotNone(m_sec)
        self.assertIsNotNone(lat_sec)
        self.assertTrue(getattr(m_sec, "is_meridian", False))

        # Place a meridian section (angle=90 -> E-W facing long facades) shaded on the east by a very tall close neighbor
        # Both are inside a 200x180 concept site (center ~ 100, 90)
        shaded_m = Building(
            sections=[
                PlacedSection(section_type=m_sec, x=80.0, y=90.0, angle=90.0, floors=6),
            ],
            typology="STREET_FRONT",
        )
        tall_blocker = Building(
            sections=[
                PlacedSection(section_type=lat_sec, x=102.0, y=90.0, angle=90.0, floors=9),
            ],
            typology="STREET_FRONT",
        )

        # Verify raw setup actually fails check_meridian_long_facades before calibration
        raw_calc = InsolationCalculator(
            site_lat=55.75,
            site_lon=37.62,
            required_hours=2.0,
            grid_step_m=3.0,
            allow_intermittent=True,
        )
        raw_rep = raw_calc.calculate_masterplan_insolation(
            [shaded_m, tall_blocker],
            include_surroundings=False,
            compute_surrounding_heatmap=False,
        )
        self.assertGreater(
            len(raw_calc.check_meridian_long_facades([shaded_m, tall_blocker], raw_rep)),
            0,
            "Precondition failed: expected raw M section to fail long-facade insolation",
        )

        def _fake_generate(self, p_cfg):
            return [
                Building(
                    sections=[PlacedSection(section_type=m_sec, x=80.0, y=90.0, angle=90.0, floors=6)],
                    typology="STREET_FRONT",
                ),
                Building(
                    sections=[PlacedSection(section_type=lat_sec, x=102.0, y=90.0, angle=90.0, floors=9)],
                    typology="STREET_FRONT",
                ),
            ]

        with (
            patch("src.geo.osm_surroundings.get_surrounding_buildings", return_value={"type": "FeatureCollection", "features": []}),
            patch("src.placement.engine.PlacementEngine.generate", new=_fake_generate),
        ):
            res = run_pipeline({
                "site_mode": "concept",
                "concept_width": 200,
                "concept_depth": 180,
                "override_lat": 55.75,
                "override_lon": 37.62,
                "max_building_height_m": 30.0,
                "target_floors": 9,
                "max_bcr": 0.40,
                "insolation_include_surroundings": False,
            })

        variants = res.get("variants", [])
        self.assertEqual(len(variants), 3)

        # Verify surrounding_count and surrounding_buildings_count are present
        for var in variants:
            insol = var.get("insolation")
            self.assertIsNotNone(insol)
            self.assertIn("surrounding_count", insol)
            self.assertIn("surrounding_buildings_count", insol)
            self.assertEqual(insol["surrounding_count"], 0)

            # Reconstruct buildings from serialized sections and verify NO failing is_meridian section remains
            rebuilt_buildings = []
            for b_dict in var.get("buildings", []):
                secs = []
                for s_dict in b_dict.get("sections", []):
                    st = lib.get_by_id(s_dict["section_id"])
                    if st:
                        secs.append(PlacedSection(
                            section_type=st,
                            x=s_dict["x"],
                            y=s_dict["y"],
                            angle=s_dict["angle"],
                            floors=s_dict["floors"],
                        ))
                if secs:
                    rebuilt_buildings.append(Building(sections=secs, typology="STREET_FRONT"))

            verify_rep = raw_calc.calculate_masterplan_insolation(
                rebuilt_buildings,
                include_surroundings=False,
                compute_surrounding_heatmap=False,
            )
            failing_after = raw_calc.check_meridian_long_facades(rebuilt_buildings, verify_rep)
            self.assertEqual(
                failing_after,
                [],
                f"Variant {var.get('variant_id')} still has failing is_meridian sections: {failing_after}",
            )

    def test_external_osm_road_prioritizes_closest_block_edge(self):
        from types import SimpleNamespace
        from shapely.geometry import LineString
        from src.models.site import Site
        from src.placement.street_front_layout import _get_road_geometry, extract_block_edges

        # Block with shorter east/west edges (80m) and longer north/south edges (120m)
        poly = Polygon([(0, 0), (120, 0), (120, 80), (0, 80)])
        # External OSM road runs right along the east edge (x = 128), even though east edge is shorter (80m < 120m)
        ext_road = LineString([(128, -20), (128, 100)])

        site = Site(boundary=poly)
        site.external_roads_metric = ext_road
        fake_engine = SimpleNamespace(site=site)

        road_geom = _get_road_geometry(fake_engine)
        self.assertIsNotNone(road_geom)

        edges = extract_block_edges(poly, min_length=25.0, road_geom=road_geom)
        self.assertEqual(len(edges), 4)
        # First edge should be the east edge (closest to ext_road: mid.x == 120.0)
        self.assertAlmostEqual(edges[0]["mid"][0], 120.0, places=2)
        self.assertLess(edges[0]["road_dist"], 10.0)

    def test_h_max_100_derives_floors_and_differentiates_variants(self):
        from dashboard_prototype.generator_service import get_library, run_pipeline
        from src.placement.urban_courtyard_layout import subdivide_compact_blocks

        # Verify > 1 ha subdivision produces compact 0.45–0.85 ha sub-blocks
        big_block = Polygon([(0, 0), (208, 0), (208, 148), (0, 148)])  # ~3.08 ha
        sub_blocks = subdivide_compact_blocks(big_block, corridor_width=16.0)
        self.assertGreaterEqual(len(sub_blocks), 2)
        for sb in sub_blocks:
            self.assertLessEqual(sb.area, 22000.0)
            self.assertGreaterEqual(sb.area, 3500.0)

        lib = get_library()
        with patch("src.geo.osm_surroundings.get_surrounding_buildings", return_value={"type": "FeatureCollection", "features": []}):
            res = run_pipeline({
                "site_mode": "concept",
                "concept_width": 220,
                "concept_depth": 160,
                "override_lat": 55.75,
                "override_lon": 37.61,
                "max_building_height_m": 100.0,
                "insolation": {"include_surroundings": False},
            })
        self.assertNotIn("error", res)
        variants = res.get("variants", [])
        self.assertEqual(len(variants), 3)

        v1, v2, v3 = variants[0], variants[1], variants[2]
        self.assertEqual(v1.get("variant_name"), "Квартальный среднеэтажный")
        self.assertEqual(v2.get("variant_name"), "Квартальный с акцентами")
        self.assertEqual(v3.get("variant_name"), "Квартальный высотный")

        v1_floors = [s["floors"] for s in v1.get("sections", [])]
        v2_floors = [s["floors"] for s in v2.get("sections", [])]
        v3_floors = [s["floors"] for s in v3.get("sections", [])]

        self.assertLessEqual(max(v1_floors), 12)
        self.assertGreater(max(v2_floors), max(v1_floors))
        self.assertGreater(max(v3_floors), max(v2_floors))

        # Variable heights & continuous U/L CORNER sections, no standalone Ш1
        for var in variants:
            secs = var.get("sections", [])
            self.assertGreater(len(secs), 0)
            sec_floors = [s["floors"] for s in secs]
            self.assertGreater(max(sec_floors), min(sec_floors), f"Expected variable heights in {var.get('variant_id')}")

            has_corner = any(lib.get_by_id(s["type_id"]).category == "CORNER" for s in secs)
            self.assertTrue(has_corner, f"Expected CORNER sections in {var.get('variant_id')}")

            for b_dict in var.get("buildings", []):
                b_secs = b_dict.get("sections", [])
                if len(b_secs) == 1:
                    sid = b_secs[0]["section_id"]
                    self.assertIn(sid, {"tower_b1", "mid_m2_24"}, f"Forbidden standalone 1-section building {sid}")

            for s_dict in secs:
                st = lib.get_by_id(s_dict["type_id"])
                self.assertIsNotNone(st)
                fl = s_dict["floors"]
                self.assertGreaterEqual(fl, st.min_floors)
                self.assertLessEqual(fl, st.max_floors)
                self.assertLessEqual(s_dict["height_m"], 100.0 + 1e-6)
            insol = var.get("insolation") or {}
            self.assertEqual(insol.get("failing_meridian_sections", []), [])


if __name__ == "__main__":
    unittest.main()
