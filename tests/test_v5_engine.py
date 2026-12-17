from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import numpy as np
from PIL import Image
from shapely.geometry import box

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ENGINE))

import server  # noqa: E402
import renderer  # noqa: E402
import tile_bank  # noqa: E402
import vietnam_data  # noqa: E402


class V5SettingsTests(unittest.TestCase):
    def test_worldwide_horizontal_cardinal_settings_build_world_command(self):
        settings = server.RenderSettings(
            worldwide=True,
            layout="horizontal",
            rotation_mode="cardinal",
            single_frame=True,
            num_frames=1,
        )
        command = server._build_command(
            settings,
            Path("source.mp4"),
            Path("render"),
            Path("render/frame.png"),
        )
        self.assertIn("WORLD", command)
        self.assertIn("--layout", command)
        self.assertIn("horizontal", command)
        self.assertIn("--rotation-mode", command)
        self.assertIn("cardinal", command)
        self.assertNotIn("--countries", command)

    def test_layout_and_rotation_validation(self):
        with self.assertRaises(ValueError):
            server.RenderSettings(layout="diagonal")
        with self.assertRaises(ValueError):
            server.RenderSettings(rotation_mode="random")
        self.assertEqual(server.RenderSettings(layout="vertical").layout, "vertical")
        self.assertEqual(server.RenderSettings(rotation_mode="fine").rotation_mode, "fine")

    def test_worldwide_mode_rejects_single_region_rendering(self):
        with self.assertRaises(ValueError):
            server.RenderSettings(worldwide=True, mode="single")


class V5GlobalMaskTests(unittest.TestCase):
    def test_damaged_world_bank_cache_is_quarantined_and_rebuilt(self):
        with tempfile.TemporaryDirectory() as folder:
            bank_path = Path(folder) / "tile_bank_v6_WORLD_z5_a4.npz"
            bank_path.write_bytes(b"not a valid numpy archive")
            bank = tile_bank.VietnamTileBank.__new__(tile_bank.VietnamTileBank)
            bank.country = "WORLD"
            bank.zoom_levels = (5,)
            bank.n_angles = 4
            bank.descriptors = None
            bank.desc_bits = None
            bank.meta = []

            def fake_build(cache_file, land, bbox):
                bank.descriptors = np.ones((1, tile_bank.DESC_H * tile_bank.DESC_W), dtype=np.float32)
                bank.desc_bits = np.ones((1, tile_bank.DESC_H, tile_bank.DESC_W), dtype=np.uint8)
                bank.meta = [{"province": "Testland", "country": "WORLD"}]
                bank._index_pure_tiles()

            with patch.object(tile_bank, "CACHE_DIR", folder), patch.object(
                tile_bank, "build_coarse_country_mask", return_value=(
                    np.zeros((2, 2), dtype=np.uint8), np.zeros((2, 2), dtype=np.uint8),
                    None, vietnam_data.WORLD_BBOX
                )
            ), patch.object(bank, "_build_world_bank", side_effect=fake_build) as build:
                bank._load_or_build()
            self.assertEqual(bank.descriptors.shape[0], 1)
            build.assert_called_once()
            self.assertEqual(len(list(Path(folder).glob("*.corrupt.*"))), 1)

    def test_tile_bank_cache_writes_are_valid_numpy_archives(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bank.npz"
            ok = tile_bank._safe_save_npz(
                str(path), descriptors=np.ones((2, 8), dtype=np.int8), meta=np.array([{}, {}], dtype=object)
            )
            self.assertTrue(ok)
            with np.load(path, allow_pickle=True) as archive:
                self.assertEqual(archive["descriptors"].shape, (2, 8))
                self.assertEqual(len(archive["meta"]), 2)

    def test_world_mask_is_cached_and_uses_country_polygons(self):
        with tempfile.TemporaryDirectory() as folder:
            gdf = gpd.GeoDataFrame(
                {"province34": ["Westland", "Eastland"]},
                geometry=[box(-80, -20, -35, 25), box(45, -25, 95, 35)],
                crs="EPSG:4326",
            )
            with patch.object(vietnam_data, "CACHE_DIR", folder), patch.object(
                vietnam_data, "load_country_provinces", return_value=gdf
            ):
                land, foreign, transform, bounds = vietnam_data.build_coarse_country_mask("WORLD", ppd=2)
                self.assertEqual(bounds, vietnam_data.WORLD_BBOX)
                self.assertEqual(land.shape, (int(round((bounds[3] - bounds[1]) * 2)), 720))
                self.assertGreater(int(land.sum()), 0)
                self.assertEqual(int(foreign.sum()), 0)
                self.assertTrue((Path(folder) / "mask_WORLD_2ppd.npz").is_file())
                land2, foreign2, _, _ = vietnam_data.build_coarse_country_mask("WORLD", ppd=2)
                np.testing.assert_array_equal(land, land2)
                np.testing.assert_array_equal(foreign, foreign2)

    def test_world_bank_emits_only_cardinal_rotations(self):
        # Synthetic global landmasses keep this regression test offline and fast.
        bbox = vietnam_data.WORLD_BBOX
        land = np.zeros((340, 720), dtype=np.uint8)
        land[125:220, 170:280] = 1
        land[95:210, 450:565] = 1
        gdf = gpd.GeoDataFrame(
            {"province34": ["Westland", "Eastland"]},
            geometry=[box(-95, -22, -40, 32), box(45, -38, 115, 45)],
            crs="EPSG:4326",
        )
        bank = tile_bank.VietnamTileBank.__new__(tile_bank.VietnamTileBank)
        bank.country = "WORLD"
        bank.sea_label = "Ocean"
        bank.zoom_levels = (5,)
        bank.n_angles = 4
        bank.descriptors = None
        bank.desc_bits = None
        bank.meta = []
        bank.land_grid = land
        bank.bbox = bbox
        with tempfile.TemporaryDirectory() as folder, patch.object(
            tile_bank, "load_country_provinces", return_value=gdf
        ):
            cache_file = str(Path(folder) / "world_bank.npz")
            bank._build_world_bank(cache_file, land, bbox)
            self.assertTrue(Path(cache_file).is_file())
            rotations = {float(item["rot"]) for item in bank.meta if item["province"] != "Ocean"}
            self.assertTrue({0.0, 90.0, 180.0, 270.0}.issubset(rotations))
            self.assertGreater(len(bank.meta), 4)
            self.assertEqual(bank.descriptors.shape[1], tile_bank.DESC_H * tile_bank.DESC_W)


class V5CompositionTests(unittest.TestCase):
    def _sample_grid_match(self):
        mask = np.zeros((384, 512), dtype=np.uint8)
        mask[80:300, 100:410] = 1
        tile = {
            "province": "LKA", "lat": 7.0, "lon": 80.0,
            "grid_size": 4, "row": 0, "col": 0,
            "rx": 0.0, "ry": 0.0, "rw": 0.25, "rh": 0.25,
        }
        return {
            "tiles": [tile], "grid_size": 4, "is_quadtree": False,
            "accuracy": 0.91, "iou": 0.88, "matched_mask": mask,
        }, mask

    def test_horizontal_map_uses_country_map_for_one_country(self):
        fake_map = Image.new("RGB", (320, 180), renderer.COL_LAND)
        with patch.object(renderer, "render_minimap", return_value=fake_map) as single, \
             patch.object(renderer, "render_minimap_multi") as multi:
            image, caption = renderer.render_horizontal_map(320, 180, [(7.0, 80.0)],
                                                            country="LKA", countries=["LKA"])
        self.assertIs(image, fake_map)
        self.assertEqual(caption, "LKA TILE LOCATIONS")
        single.assert_called_once_with(320, 180, [], [], [(7.0, 80.0)], country="LKA")
        multi.assert_not_called()

    def test_horizontal_map_combines_two_country_maps(self):
        fake_map = Image.new("RGB", (320, 180), renderer.COL_LAND)
        with patch.object(renderer, "render_minimap_multi", return_value=fake_map) as multi, \
             patch.object(renderer, "render_minimap") as single:
            image, caption = renderer.render_horizontal_map(320, 180, [(7.0, 80.0), (35.0, 139.0)],
                                                            country="LKA", countries=["LKA", "JPN"])
        self.assertIs(image, fake_map)
        self.assertEqual(caption, "LKA + JPN TILE LOCATIONS")
        multi.assert_called_once_with(320, 180, [], [], [(7.0, 80.0), (35.0, 139.0)], ["LKA", "JPN"])
        single.assert_not_called()

    def test_horizontal_map_uses_world_for_three_countries_or_worldwide(self):
        fake_map = Image.new("RGB", (320, 180), renderer.COL_LAND)
        with patch.object(renderer, "render_minimap", return_value=fake_map) as single, \
             patch.object(renderer, "render_minimap_multi") as multi:
            _, caption_three = renderer.render_horizontal_map(320, 180, [], country="LKA",
                                                               countries=["LKA", "JPN", "ITA"])
            _, caption_world = renderer.render_horizontal_map(320, 180, [], country="WORLD",
                                                               countries=["WORLD"])
        self.assertEqual(caption_three, "WORLDWIDE TILE LOCATIONS")
        self.assertEqual(caption_world, "WORLDWIDE TILE LOCATIONS")
        self.assertEqual(single.call_count, 2)
        self.assertTrue(all(call.kwargs["country"] == "WORLD" for call in single.call_args_list))
        multi.assert_not_called()

    def test_multi_country_minimap_draws_selected_country_shapes(self):
        west = box(-82, -5, -72, 8)
        east = box(135, 30, 145, 40)
        with patch.object(renderer, "_simplified_provinces", side_effect=[[("Region A", west)], [("Region B", east)]]):
            image = renderer.render_minimap_multi(320, 180, [], [], [(0.0, -77.0), (35.0, 140.0)], ["COL", "JPN"])
        self.assertEqual(image.size, (320, 180))
        pixels = np.asarray(image)
        self.assertTrue(np.any(np.all(pixels == renderer.COL_LAND, axis=2)))
        self.assertTrue(np.any(np.all(pixels == renderer.COL_CURRENT, axis=2)))

    def test_default_brand_title_and_subheading_are_applied(self):
        self.assertEqual(renderer.VIDEO_BRAND_TITLE, "GEO SILHOUETTE BY BUMPERCASE")
        self.assertEqual(renderer.VIDEO_SUBHEADING, "SATELLITE TERRAIN COMPOSITION")
        self.assertEqual(server.RenderSettings().title, renderer.VIDEO_BRAND_TITLE)
        self.assertEqual(server.RenderSettings(title="GEO SILHOUETTE").title, renderer.VIDEO_BRAND_TITLE)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('value="GEO SILHOUETTE BY BUMPERCASE"', html)
        self.assertIn('<span>V5 Engine</span><small>LOCALHOST ONLY</small>', html)
        self.assertNotIn("V5 Engine Preview", html)
        self.assertNotIn("V5 · ENGINE", html)

    def test_system_panel_follows_projects_and_navigation_is_column_scoped(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        projects_start = html.index('<section class="control-section" id="controlProjects"')
        projects_end = html.index('</section>', projects_start)
        action_row = html.index('<div class="action-row sticky-actions">', projects_start)
        activity_start = html.index('<section class="panel activity-panel" id="activityPanel"')
        controls_end = html.rfind('</section>', 0, activity_start)
        self.assertLess(projects_start, action_row)
        self.assertLess(action_row, projects_end)
        self.assertLess(projects_end, controls_end)
        self.assertLess(controls_end, activity_start)

        workspace_group = html[html.index('data-nav-scope="workspace"'):html.index('</div>', html.index('data-nav-scope="workspace"'))]
        render_group_start = html.index('data-nav-scope="render"')
        render_group = html[render_group_start:html.index('</div>', render_group_start)]
        self.assertLess(workspace_group.index('data-target="previewPanel"'), workspace_group.index('data-target="jobsPanel"'))
        self.assertLess(workspace_group.index('data-target="jobsPanel"'), workspace_group.index('data-target="resultsPanel"'))
        self.assertLess(render_group.index('data-target="controlProjects"'), render_group.index('data-target="activityPanel"'))

        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn('.controls-panel{position:static;max-height:none;overflow:visible;', css)
        self.assertIn('.nav-group{display:flex;flex-direction:column;', css)
        self.assertIn('.nav-group{display:contents}', css)
        js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn(".nav-group[data-nav-scope]", js)
        self.assertIn('setActive(group.scope, candidates[0].target.id)', js)

    def test_two_additional_keyboard_shortcuts_are_registered(self):
        js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("key === 'o'", js)
        self.assertIn("event.shiftKey && key === 's'", js)
        self.assertIn("$('videoFile').click()", js)
        self.assertIn("saveProject()", js)
        self.assertIn("GEO SILHOUETTE BY BUMPERCASE", js)

    def test_horizontal_and_vertical_exports_keep_both_aspect_ratios(self):
        grid_match, silhouette = self._sample_grid_match()
        satellite = np.full((renderer.HORIZONTAL_LEFT_H, renderer.HORIZONTAL_LEFT_W, 3), 40, dtype=np.uint8)
        stats = {
            "altitude": 125.0, "km": 12.5, "photos": 1,
            "provinces_visited": 1, "visited": [], "total_regions": 9,
            "region_stat_label": "REGIONS",
        }
        fake_map = Image.new("RGB", (628, 206), renderer.COL_PANEL)
        with tempfile.TemporaryDirectory() as folder, patch.object(
            renderer, "render_minimap", return_value=fake_map
        ), patch.object(renderer, "_total_regions", return_value=9):
            horizontal_path = Path(folder) / "horizontal.png"
            renderer.render_tile_grid_frame(
                str(horizontal_path), satellite, silhouette, grid_match, stats,
                frame_idx=12, title="V5 TEST", country="LKA", layout="horizontal", countries=["LKA"],
            )
            with Image.open(horizontal_path) as result:
                self.assertEqual(result.size, (1920, 1080))

            vertical_path = Path(folder) / "vertical.png"
            renderer.render_tile_grid_frame(
                str(vertical_path), satellite, silhouette, grid_match, stats,
                frame_idx=12, title="V5 TEST", country="LKA", layout="vertical",
            )
            with Image.open(vertical_path) as result:
                self.assertEqual(result.size, (1080, 1920))
                pixels = np.asarray(result)
                self.assertTrue(np.any(pixels[155:190, 100:980] != 0), "vertical subheading should be visible")


if __name__ == "__main__":
    unittest.main()
