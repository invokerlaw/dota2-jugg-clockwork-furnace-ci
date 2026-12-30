#!/usr/bin/env python3
"""Unit tests for the Clockwork Furnace QA Workbench & official Juggernaut animations."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import sync_workbench_data  # noqa: E402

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


def _clip_keyframe_signature(gltf: dict, bin_data: bytes, anim: dict) -> str:
    h = hashlib.sha256()
    accessors = gltf["accessors"]
    bvs = gltf["bufferViews"]
    type_components = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
    ordered_channels = sorted(
        anim["channels"],
        key=lambda c: (c["target"]["node"], c["target"]["path"]),
    )
    for ch in ordered_channels:
        h.update(f"{ch['target']['node']}:{ch['target']['path']}".encode("ascii"))
        smp = anim["samplers"][ch["sampler"]]
        for key in ("input", "output"):
            acc = accessors[smp[key]]
            bv = bvs[acc["bufferView"]]
            off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
            nbytes = acc["count"] * type_components[acc["type"]] * 4
            h.update(bin_data[off : off + nbytes])
    return h.hexdigest()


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

    def test_no_duplicate_anim_clips(self) -> None:
        gltf, bin_data = _load_glb(ANIM_GLB)
        seen: dict[str, str] = {}
        duplicates: list[tuple[str, str]] = []
        for anim in gltf.get("animations", []):
            sig = _clip_keyframe_signature(gltf, bin_data, anim)
            if sig in seen:
                duplicates.append((seen[sig], anim["name"]))
            else:
                seen[sig] = anim["name"]
        self.assertEqual(duplicates, [], f"Duplicate animation keyframe data detected: {duplicates}")

    def test_manifest_matches_glb_and_status(self) -> None:
        manifest = json.loads(ANIM_MANIFEST.read_text(encoding="utf-8"))
        status = json.loads(STATUS_JSON.read_text(encoding="utf-8"))
        gltf, _ = _load_glb(ANIM_GLB)

        self.assertEqual(manifest["skeleton_bones"], 52)
        self.assertEqual(manifest["clip_count"], len(manifest["animations"]))
        self.assertEqual(manifest["clip_count"], len(gltf["animations"]))
        self.assertEqual(status["hero_anim_pack"]["path"], manifest["glb_path"])
        self.assertEqual(status["hero_anim_pack"]["manifest_path"], "data/jugg_animations.json")
        self.assertEqual(status["hero_anim_pack"]["skeleton_bones"], manifest["skeleton_bones"])
        self.assertEqual(status["hero_anim_pack"]["clip_count"], manifest["clip_count"])
        self.assertEqual(status["hero_anim_pack"]["source_vpk_asset"], manifest["source_vpk_asset"])

        manifest_ids = [a["id"] for a in manifest["animations"]]
        glb_ids = [a["name"] for a in gltf["animations"]]
        self.assertEqual(manifest_ids, glb_ids)

    def test_sync_preserves_hero_anim_pack_metadata(self) -> None:
        manifest = json.loads(ANIM_MANIFEST.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            tmp_site = tmp_root / "site"
            tmp_models = tmp_site / "models"
            tmp_data = tmp_site / "data"
            tmp_previews = tmp_site / "previews"
            tmp_textures = tmp_site / "textures"
            tmp_models.mkdir(parents=True)
            tmp_data.mkdir(parents=True)
            shutil.copy2(ANIM_GLB, tmp_models / "juggernaut_anims.glb")
            shutil.copy2(ANIM_MANIFEST, tmp_data / "jugg_animations.json")

            with (
                mock.patch.object(sync_workbench_data, "REPO_ROOT", tmp_root),
                mock.patch.object(sync_workbench_data, "SITE_DIR", tmp_site),
                mock.patch.object(sync_workbench_data, "DATA_PATH", tmp_data / "status.json"),
                mock.patch.object(sync_workbench_data, "ANIM_MANIFEST_PATH", tmp_data / "jugg_animations.json"),
                mock.patch.object(sync_workbench_data, "PREVIEWS_DIR", tmp_previews),
                mock.patch.object(sync_workbench_data, "MODELS_DIR", tmp_models),
                mock.patch.object(sync_workbench_data, "TEXTURES_DIR", tmp_textures),
            ):
                payload = sync_workbench_data.sync(workspace_root=tmp_root / "empty_ws")

            pack = payload["hero_anim_pack"]
            self.assertIsNotNone(pack)
            self.assertEqual(pack["path"], "models/juggernaut_anims.glb")
            self.assertEqual(pack["manifest_path"], "data/jugg_animations.json")
            self.assertEqual(pack["skeleton_bones"], 52)
            self.assertEqual(pack["clip_count"], manifest["clip_count"])
            self.assertEqual(pack["source_vpk_asset"], manifest["source_vpk_asset"])
            self.assertGreater(pack["size_kb"], 0)

    def test_validate_catches_hero_anim_pack_metadata_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_site = Path(tmp) / "site"
            shutil.copytree(SITE_DIR, tmp_site)
            bad_status_path = tmp_site / "data" / "status.json"
            bad_status = json.loads(bad_status_path.read_text(encoding="utf-8"))
            bad_status["hero_anim_pack"] = {
                "path": "models/juggernaut_anims.glb",
                "size_kb": bad_status["hero_anim_pack"]["size_kb"],
            }
            bad_status_path.write_text(json.dumps(bad_status), encoding="utf-8")

            with (
                mock.patch.object(sync_workbench_data, "SITE_DIR", tmp_site),
                mock.patch.object(sync_workbench_data, "DATA_PATH", bad_status_path),
                mock.patch.object(sync_workbench_data, "ANIM_MANIFEST_PATH", tmp_site / "data" / "jugg_animations.json"),
            ):
                rc = sync_workbench_data.validate()
            self.assertNotEqual(rc, 0, "validate() must fail when hero_anim_pack metadata fields are missing")

    def test_frontend_controls_wired_and_safe_dom(self) -> None:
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

        # Ensure viewer3d.js avoids unsafe innerHTML concatenation on dynamic clip/slot names
        self.assertNotIn(".innerHTML", js, "viewer3d.js must use safe DOM APIs instead of innerHTML")
        # Ensure end-of-timeline clamp and pointercancel/blur scrub recovery are present
        self.assertIn("scrubAtEnd", js)
        self.assertIn("dur - 1e-4", js)
        self.assertIn('"pointercancel"', js)
        self.assertIn('"blur"', js)


if __name__ == "__main__":
    unittest.main()
