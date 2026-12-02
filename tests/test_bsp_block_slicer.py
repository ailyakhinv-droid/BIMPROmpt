import unittest
from shapely.geometry import box

from src.core.road_slicer import RoadSlicer


class TestBSPBlockSlicer(unittest.TestCase):
    def test_seed_zero_keeps_only_user_roads(self) -> None:
        site = box(0.0, 0.0, 200.0, 200.0)
        buildable = box(5.0, 5.0, 195.0, 195.0)
        user_roads = [
            {
                "points": [(0.0, 100.0), (200.0, 100.0)],
                "width": 12.0,
                "setback": 4.0,
                "category": "district",
                "name": "Главная улица",
            }
        ]

        res = RoadSlicer.subdivide_blocks_bsp(
            buildable_area=buildable,
            site_boundary=site,
            user_roads=user_roads,
            min_block_area=3000.0,
            seed=0,
        )

        self.assertEqual(len(res.roads_items), 1)
        self.assertFalse(res.roads_items[0].get("is_auto"))
        centerlines = [
            f for f in res.roads_geojson.get("features", [])
            if f.get("properties", {}).get("type") == "road_centerline"
        ]
        self.assertTrue(all(f["properties"].get("is_auto") is False for f in centerlines))

    def test_bsp_subdivision_respects_min_block_area(self) -> None:
        site = box(0.0, 0.0, 200.0, 200.0)
        buildable = box(0.0, 0.0, 200.0, 200.0)

        res = RoadSlicer.subdivide_blocks_bsp(
            buildable_area=buildable,
            site_boundary=site,
            user_roads=None,
            min_block_area=3000.0,
            seed=1,
        )

        auto_items = [r for r in res.roads_items if r.get("is_auto") is True]
        self.assertGreater(len(auto_items), 0)
        for item in auto_items:
            self.assertEqual(item["width"], 6.0)

        centerlines = [
            f for f in res.roads_geojson.get("features", [])
            if f.get("properties", {}).get("type") == "road_centerline"
        ]
        self.assertTrue(any(f["properties"].get("is_auto") is True for f in centerlines))

        self.assertGreater(len(res.sub_blocks), 1)
        for blk in res.sub_blocks:
            self.assertTrue(blk.is_valid)
            self.assertGreaterEqual(blk.area, 3000.0)

        # All roads are is_auto -> user_roads_polygon and user_buffer_polygon must be None
        self.assertIsNotNone(res.roads_polygon)
        self.assertIsNone(res.user_roads_polygon)
        self.assertIsNone(res.user_buffer_polygon)

        # With a user road + BSP auto roads -> user_roads_polygon excludes is_auto roads
        user_roads = [
            {
                "points": [(0.0, 100.0), (200.0, 100.0)],
                "width": 12.0,
                "setback": 4.0,
                "category": "district",
                "name": "Главная улица",
            }
        ]
        res_mixed = RoadSlicer.subdivide_blocks_bsp(
            buildable_area=buildable,
            site_boundary=site,
            user_roads=user_roads,
            min_block_area=3000.0,
            seed=1,
        )
        self.assertIsNotNone(res_mixed.user_roads_polygon)
        self.assertIsNotNone(res_mixed.user_buffer_polygon)
        self.assertLess(res_mixed.user_roads_polygon.area, res_mixed.roads_polygon.area)

    def test_bsp_different_seeds_produce_variants(self) -> None:
        site = box(0.0, 0.0, 200.0, 200.0)
        buildable = box(0.0, 0.0, 200.0, 200.0)

        res1 = RoadSlicer.subdivide_blocks_bsp(
            buildable_area=buildable,
            site_boundary=site,
            min_block_area=3000.0,
            seed=1,
        )
        res2 = RoadSlicer.subdivide_blocks_bsp(
            buildable_area=buildable,
            site_boundary=site,
            min_block_area=3000.0,
            seed=2,
        )

        pts1 = [tuple(r["points"]) for r in res1.roads_items]
        pts2 = [tuple(r["points"]) for r in res2.roads_items]
        self.assertNotEqual(pts1, pts2)

        # Small 60x60m site (3600 m² < 2.2 * 3000) adds 0 auto roads and doesn't crash
        small_site = box(0.0, 0.0, 60.0, 60.0)
        res_small = RoadSlicer.subdivide_blocks_bsp(
            buildable_area=small_site,
            site_boundary=small_site,
            min_block_area=3000.0,
            seed=1,
        )
        self.assertEqual(len(res_small.roads_items), 0)
        self.assertEqual(len(res_small.sub_blocks), 1)


if __name__ == "__main__":
    unittest.main()
