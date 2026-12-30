#!/usr/bin/env python3
"""Unit tests for the Clockwork Furnace QA Workbench & official Juggernaut animations."""

from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = REPO_ROOT / "site"
ANIM_GLB = SITE_DIR / "models" / "juggernaut_anims.glb"
ANIM_MANIFEST = SITE_DIR / "data" / "jugg_animations.json"
STATUS_JSON = SITE_DIR / "data" / "status.json"
INDEX_HTML = SITE_DIR / "index.html"
VIEWER_JS = SITE_DIR / "viewer3d.js"


def _load_glb(path: Path) -> tuple[dict, bytes]:
    data = path.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total_len != len(data):
        raise AssertionError(f"Invalid GLB header in {path}")
    jlen, jtype = struct.unpack_from("<I4s", data, 12)
    if jtype != b"JSON":
        raise AssertionError("Missing JSON chunk")
    gltf = json.loads(data[20 : 20 + jlen].decode("utf-8"))
    boff = 20 + jlen
    blen, btype = struct.unpack_from("<I4s", data, boff)
    if btype != b"BIN\x00":
        raise AssertionError("Missing BIN chunk")
    return gltf, data[boff + 8 : boff + 8 + blen]


class TestOfficialJuggernautAnimations(unittest.TestCase):
    def test_validate_only_passes(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "sync_workbench_data.py"), "--validate-only"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}")
        self.assertIn("VALIDATION PASSED", proc.stdout)

    def test_anim_glb_structure_and_budget(self) -> None:
        self.assertTrue(ANIM_GLB.is_file(), "Missing site/models/juggernaut_anims.glb")
        size_kb = ANIM_GLB.stat().st_size / 1024.0
        self.assertLessEqual(size_kb, 8192.0, f"Animation GLB too large: {size_kb:.1f} KB")

        gltf, bin_data = _load_glb(ANIM_GLB)
        nodes = gltf.get("nodes", [])
        self.assertEqual(len(nodes), 52, "Expected 52 official Juggernaut bones")
        bone_names = {n["name"] for n in nodes}
        for core_bone in ("root", "spine1", "spine3", "head", "bicep_R", "wrist_R", "sword_1", "thigh_L"):
            self.assertIn(core_bone, bone_names)

        anims = gltf.get("animations", [])
        anim_names = {a["name"] for a in anims}
        for required in ("idle", "run", "attack", "blade_fury", "omnislash", "loadout", "victory", "death"):
            self.assertIn(required, anim_names)

        # Spot-check binary float accessors for finite values and unit quaternions
        accessors = gltf["accessors"]
        bvs = gltf["bufferViews"]
        for anim in anims:
            self.assertGreater(len(anim["channels"]), 50, f"Too few channels in {anim['name']}")
            for ch in anim["channels"]:
                if ch["target"]["path"] != "rotation":
                    continue
                smp = anim["samplers"][ch["sampler"]]
                acc = accessors[smp["output"]]
                bv = bvs[acc["bufferView"]]
                off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
                q0 = struct.unpack_from("<4f", bin_data, off)
                norm = math.sqrt(sum(c * c for c in q0))
                self.assertTrue(math.isfinite(norm))
                self.assertAlmostEqual(norm, 1.0, places=3, msg=f"Non-unit quaternion in {anim['name']}")
                break

    def test_manifest_matches_glb_and_status(self) -> None:
        manifest = json.loads(ANIM_MANIFEST.read_text(encoding="utf-8"))
        status = json.loads(STATUS_JSON.read_text(encoding="utf-8"))
        gltf, _ = _load_glb(ANIM_GLB)

        self.assertEqual(manifest["skeleton_bones"], 52)
        self.assertEqual(manifest["clip_count"], len(manifest["animations"]))
        self.assertEqual(manifest["clip_count"], len(gltf["animations"]))
        self.assertEqual(status["hero_anim_pack"]["path"], manifest["glb_path"])
        self.assertEqual(status["hero_anim_pack"]["clip_count"], manifest["clip_count"])

        manifest_ids = [a["id"] for a in manifest["animations"]]
        glb_ids = [a["name"] for a in gltf["animations"]]
        self.assertEqual(manifest_ids, glb_ids)

    def test_frontend_controls_wired(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        js = VIEWER_JS.read_text(encoding="utf-8")
        self.assertIn('id="v3d-anim-meta"', html, "Missing HTML container #v3d-anim-meta")
        for elem_id in (
            "v3d-anim-select",
            "v3d-anim-bar",
            "v3d-play",
            "v3d-speed",
            "v3d-timeline",
            "v3d-time-readout",
            "v3d-skeleton-toggle",
            "v3d-reset-cam",
            "meta-bones",
            "meta-count",
            "meta-duration",
            "meta-fps",
            "meta-size",
            "meta-source",
        ):
            self.assertIn(f'id="{elem_id}"', html, f"Missing HTML element #{elem_id}")
            self.assertIn(elem_id, js, f"Viewer JS does not reference #{elem_id}")
        for speed_preset in ('data-speed="0.25"', 'data-speed="0.5"', 'data-speed="1"'):
            self.assertIn(speed_preset, html)


if __name__ == "__main__":
    unittest.main()
