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
        # Ensure master skeleton world matrices are flushed before binding slot SkinnedMeshes
        self.assertIn("this.heroRoot.updateMatrixWorld(true)", js)
        self.assertIn("getRigDiagnostics()", js)

    def test_zero_cdn_vendored_three_and_cache_busting(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        app_js = (SITE_DIR / "app.js").read_text(encoding="utf-8")
        viewer_js = VIEWER_JS.read_text(encoding="utf-8")

        self.assertNotIn("cdn.jsdelivr.net", html, "site/index.html must not depend on external jsDelivr CDN")
        self.assertIn("./vendor/three/build/three.module.min.js", html)
        self.assertIn("./vendor/three/examples/jsm/", html)

        required_vendor_files = [
            "build/three.module.min.js",
            "examples/jsm/controls/OrbitControls.js",
            "examples/jsm/loaders/GLTFLoader.js",
            "examples/jsm/loaders/FBXLoader.js",
            "examples/jsm/environments/RoomEnvironment.js",
            "examples/jsm/utils/BufferGeometryUtils.js",
            "examples/jsm/libs/fflate.module.js",
            "examples/jsm/curves/NURBSCurve.js",
            "examples/jsm/curves/NURBSUtils.js",
        ]
        for rel in required_vendor_files:
            self.assertTrue((SITE_DIR / "vendor" / "three" / rel).is_file(), f"Missing vendored Three.js file: {rel}")

        # Unified cache-busting query string on static assets & loaders
        self.assertIn("styles.css?v=", html)
        self.assertIn("app.js?v=", html)
        self.assertIn("viewer3d.js?v=", html)
        self.assertIn('withVer("./data/status.json")', app_js)
        self.assertIn("this._withVer(", viewer_js)

    def test_weapon_bind_and_animated_grip_within_35mm(self) -> None:
        weapon_glb = SITE_DIR / "models" / "05_weapon_lod0.glb"
        self.assertTrue(weapon_glb.is_file(), "Missing site/models/05_weapon_lod0.glb")

        # 1. Measure Bind Pose W06 Tsuka grip center from 05_weapon_lod0.glb
        w_gltf, w_bin = _load_glb(weapon_glb)
        pos_acc_idx = w_gltf["meshes"][0]["primitives"][0]["attributes"]["POSITION"]
        pos_acc = w_gltf["accessors"][pos_acc_idx]
        pos_bv = w_gltf["bufferViews"][pos_acc["bufferView"]]
        pos_off = pos_bv.get("byteOffset", 0) + pos_acc.get("byteOffset", 0)
        verts = [
            struct.unpack_from("<3f", w_bin, pos_off + i * 12)
            for i in range(pos_acc["count"])
        ]
        y_min = min(v[1] for v in verts)
        grip_verts = [v for v in verts if 0.06 <= (v[1] - y_min) <= 0.25]
        self.assertGreater(len(grip_verts), 10, "Insufficient W06 Tsuka grip vertices in 05_weapon_lod0.glb")
        grip_bind = tuple(sum(v[k] for v in grip_verts) / len(grip_verts) for k in range(3))

        right_palm_bind = sync_workbench_data.RIGHT_PALM_BIND_M
        bind_dist_mm = math.dist(grip_bind, right_palm_bind) * 1000.0
        self.assertLessEqual(bind_dist_mm, 35.0, f"Bind Pose weapon grip-to-palm {bind_dist_mm:.2f} mm > 35 mm")

        # 2. Verify animated FK grip-to-palm <= 35 mm across all frames of core clips
        a_gltf, a_bin = _load_glb(ANIM_GLB)
        nodes = a_gltf["nodes"]
        name_to_idx = {n["name"]: i for i, n in enumerate(nodes)}
        parent_of = [-1] * len(nodes)
        for p_idx, node in enumerate(nodes):
            for c_idx in node.get("children", []):
                parent_of[c_idx] = p_idx
        bind_t = [tuple(n.get("translation", [0.0, 0.0, 0.0])) for n in nodes]
        bind_r = [tuple(n.get("rotation", [0.0, 0.0, 0.0, 1.0])) for n in nodes]

        def q_mul(a, b):
            ax, ay, az, aw = a
            bx, by, bz, bw = b
            return (
                aw * bx + ax * bw + ay * bz - az * by,
                aw * by - ax * bz + ay * bw + az * bx,
                aw * bz + ax * by - ay * bx + az * bw,
                aw * bw - ax * bx - ay * by - az * bz,
            )

        def q_rot(q, v):
            vx, vy, vz = v
            qx, qy, qz, qw = q
            tx = 2.0 * (qy * vz - qz * vy)
            ty = 2.0 * (qz * vx - qx * vz)
            tz = 2.0 * (qx * vy - qy * vx)
            return (
                vx + qw * tx + (qy * tz - qz * ty),
                vy + qw * ty + (qz * tx - qx * tz),
                vz + qw * tz + (qx * ty - qy * tx),
            )

        def read_vec(acc_idx, n_comp):
            acc = a_gltf["accessors"][acc_idx]
            bv = a_gltf["bufferViews"][acc["bufferView"]]
            off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
            fmt = f"<{n_comp}f"
            stride = n_comp * 4
            return [struct.unpack_from(fmt, a_bin, off + i * stride) for i in range(acc["count"])]

        def fk_world(lt, lr):
            wt = [None] * len(nodes)
            wr = [None] * len(nodes)

            def solve(i):
                if wt[i] is not None:
                    return
                p = parent_of[i]
                if p < 0:
                    wt[i] = lt[i]
                    wr[i] = lr[i]
                else:
                    solve(p)
                    rt = q_rot(wr[p], lt[i])
                    wt[i] = (wt[p][0] + rt[0], wt[p][1] + rt[1], wt[p][2] + rt[2])
                    wr[i] = q_mul(wr[p], lr[i])

            for i in range(len(nodes)):
                solve(i)
            return wt, wr

        bind_wt, _ = fk_world(bind_t, bind_r)
        sw_idx = name_to_idx["sword_1"]
        wr_idx = name_to_idx["wrist_R"]
        m0_idx = name_to_idx["mid_0_R"]
        grip_local_in_sw = tuple(grip_bind[k] - bind_wt[sw_idx][k] for k in range(3))

        anims_by_name = {a["name"]: a for a in a_gltf["animations"]}
        for clip_name in ("idle", "run", "attack", "blade_fury", "omnislash", "loadout"):
            anim = anims_by_name[clip_name]
            t_tracks = {}
            r_tracks = {}
            n_frames = 0
            for ch in anim["channels"]:
                n_idx = ch["target"]["node"]
                path = ch["target"]["path"]
                out_idx = anim["samplers"][ch["sampler"]]["output"]
                if path == "translation":
                    vals = read_vec(out_idx, 3)
                    t_tracks[n_idx] = vals
                    n_frames = max(n_frames, len(vals))
                elif path == "rotation":
                    vals = read_vec(out_idx, 4)
                    r_tracks[n_idx] = vals
                    n_frames = max(n_frames, len(vals))

            max_mm = 0.0
            for f in range(n_frames):
                lt = [t_tracks[i][min(f, len(t_tracks[i]) - 1)] if i in t_tracks else bind_t[i] for i in range(len(nodes))]
                lr = [r_tracks[i][min(f, len(r_tracks[i]) - 1)] if i in r_tracks else bind_r[i] for i in range(len(nodes))]
                wt, wr = fk_world(lt, lr)
                palm = tuple(0.5 * (wt[wr_idx][k] + wt[m0_idx][k]) for k in range(3))
                rg = q_rot(wr[sw_idx], grip_local_in_sw)
                grip_w = tuple(wt[sw_idx][k] + rg[k] for k in range(3))
                max_mm = max(max_mm, math.dist(grip_w, palm) * 1000.0)
            self.assertLessEqual(
                max_mm,
                35.0,
                f"Clip '{clip_name}' max grip-to-palm distance {max_mm:.2f} mm > 35 mm",
            )

    def test_sync_preserves_removed_worktree_assets_and_metadata(self) -> None:
        orig_status = json.loads(STATUS_JSON.read_text(encoding="utf-8"))
        orig_ward = next(s for s in orig_status["slots"] if s["slot_id"] == "06_Ability2")
        orig_legs = next(s for s in orig_status["slots"] if s["slot_id"] == "04_Legs")
        orig_weapon = next(s for s in orig_status["slots"] if s["slot_id"] == "05_Weapon")
        orig_head = next(s for s in orig_status["slots"] if s["slot_id"] == "01_Head")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            tmp_site = tmp_root / "site"
            shutil.copytree(SITE_DIR, tmp_site)

            with (
                mock.patch.object(sync_workbench_data, "REPO_ROOT", tmp_root),
                mock.patch.object(sync_workbench_data, "SITE_DIR", tmp_site),
                mock.patch.object(sync_workbench_data, "DATA_PATH", tmp_site / "data" / "status.json"),
                mock.patch.object(sync_workbench_data, "ANIM_MANIFEST_PATH", tmp_site / "data" / "jugg_animations.json"),
                mock.patch.object(sync_workbench_data, "PREVIEWS_DIR", tmp_site / "previews"),
                mock.patch.object(sync_workbench_data, "MODELS_DIR", tmp_site / "models"),
                mock.patch.object(sync_workbench_data, "TEXTURES_DIR", tmp_site / "textures"),
            ):
                payload = sync_workbench_data.sync(workspace_root=tmp_root / "missing_worktrees")
                rc = sync_workbench_data.validate()

            self.assertEqual(rc, 0, "validate() must pass when removed worktree assets are preserved")
            ward = next(s for s in payload["slots"] if s["slot_id"] == "06_Ability2")
            self.assertEqual(ward["commit"], orig_ward["commit"])
            self.assertEqual(ward["branch"], orig_ward["branch"])
            self.assertEqual(ward["lod0_tris"], orig_ward["lod0_tris"])
            self.assertEqual(len(ward["previews"]), len(orig_ward["previews"]))
            self.assertIsNotNone(ward["model"])
            self.assertEqual(ward["model"]["path"], "models/06_ward_lod0.glb")
            self.assertEqual(ward["model"].get("anim_clips"), orig_ward["model"].get("anim_clips"))

            legs = next(s for s in payload["slots"] if s["slot_id"] == "04_Legs")
            self.assertEqual(legs["commit"], "9c27a63")
            self.assertEqual(legs["branch"], "feat/cad-clay-04-legs-bom")
            self.assertEqual(legs["status"], "passed")
            self.assertIn("CARBON R3 Approved", legs["status_label"])
            self.assertEqual(legs["lod0_tris"], 2000)
            self.assertEqual(legs["lod1_tris"], 780)
            self.assertEqual(legs["floating_count"], 0)
            self.assertEqual(legs["iou"]["front"], 88.18)
            self.assertEqual(legs["iou"]["side"], 85.11)
            self.assertEqual(legs["iou"]["back_or_top"], 88.97)
            self.assertEqual(len(legs["previews"]), 3)
            self.assertIsNotNone(legs["model"])
            self.assertEqual(legs["model"]["path"], "models/04_legs_lod0.glb")
            self.assertEqual(legs["model"]["triangles"], orig_legs["model"]["triangles"])
            for p in legs["previews"]:
                self.assertTrue((tmp_site / p["path"]).is_file(), f"Missing preserved preview {p['path']}")
                self.assertLessEqual((tmp_site / p["path"]).stat().st_size, 180 * 1024)

            weapon = next(s for s in payload["slots"] if s["slot_id"] == "05_Weapon")
            self.assertEqual(weapon["commit"], "725c704")
            self.assertEqual(weapon["branch"], "feat/cad-clay-05-weapon-bom")
            self.assertEqual(weapon["status"], "passed")
            self.assertIn("CARBON R3 Approved", weapon["status_label"])
            self.assertEqual(weapon["lod0_tris"], 2496)
            self.assertEqual(weapon["lod1_tris"], 1000)
            self.assertEqual(weapon["floating_count"], 0)
            self.assertEqual(weapon["iou"]["front"], 88.16)
            self.assertEqual(weapon["iou"]["side"], 85.16)
            self.assertEqual(weapon["iou"]["back_or_top"], 85.96)
            self.assertEqual(weapon["iou"]["mean"], 86.43)
            self.assertEqual(len(weapon["previews"]), 3)
            self.assertIsNotNone(weapon["model"])
            self.assertEqual(weapon["model"]["path"], "models/05_weapon_lod0.glb")
            self.assertEqual(weapon["model"]["triangles"], orig_weapon["model"]["triangles"])
            for p in weapon["previews"]:
                self.assertTrue((tmp_site / p["path"]).is_file(), f"Missing preserved preview {p['path']}")
                self.assertLessEqual((tmp_site / p["path"]).stat().st_size, 180 * 1024)

            head = next(s for s in payload["slots"] if s["slot_id"] == "01_Head")
            self.assertEqual(head["texture_stage"], orig_head["texture_stage"])
            self.assertEqual(head["textures"], orig_head["textures"])

    def test_04_legs_r3_approved_assets_and_metadata(self) -> None:
        status = json.loads(STATUS_JSON.read_text(encoding="utf-8"))
        legs = next(s for s in status["slots"] if s["slot_id"] == "04_Legs")
        self.assertEqual(legs["commit"], "9c27a63")
        self.assertEqual(legs["branch"], "feat/cad-clay-04-legs-bom")
        self.assertEqual(legs["status"], "passed")
        self.assertIn("CARBON R3 Approved", legs["status_label"])
        self.assertEqual(legs["blockers"], [])
        self.assertEqual(legs["lod0_tris"], 2000)
        self.assertEqual(legs["lod1_tris"], 780)
        self.assertEqual(legs["floating_count"], 0)
        self.assertEqual(legs["iou"]["front"], 88.18)
        self.assertEqual(legs["iou"]["side"], 85.11)
        self.assertEqual(legs["iou"]["back_or_top"], 88.97)
        self.assertEqual(legs["iou"]["mean"], 87.42)
        self.assertEqual(len(legs["previews"]), 3)
        for p in legs["previews"]:
            img_path = SITE_DIR / p["path"]
            self.assertTrue(img_path.is_file(), f"Missing 04_Legs preview: {p['path']}")
            self.assertLessEqual(img_path.stat().st_size, 500 * 1024)
        legs_glb = SITE_DIR / legs["model"]["path"]
        self.assertTrue(legs_glb.is_file(), "Missing site/models/04_legs_lod0.glb")
        self.assertEqual(legs_glb.read_bytes()[:4], b"glTF")

    def test_05_weapon_r3_approved_assets_rig_and_budget(self) -> None:
        status = json.loads(STATUS_JSON.read_text(encoding="utf-8"))
        weapon = next(s for s in status["slots"] if s["slot_id"] == "05_Weapon")
        self.assertEqual(weapon["commit"], "725c704")
        self.assertEqual(weapon["branch"], "feat/cad-clay-05-weapon-bom")
        self.assertEqual(weapon["status"], "passed")
        self.assertIn("CARBON R3 Approved", weapon["status_label"])
        self.assertEqual(weapon["blockers"], [])
        self.assertTrue(weapon["sdk_passed"])
        self.assertEqual(weapon["lod0_tris"], 2496)
        self.assertEqual(weapon["lod1_tris"], 1000)
        self.assertEqual(weapon["floating_count"], 0)
        self.assertEqual(weapon["iou"]["front"], 88.16)
        self.assertEqual(weapon["iou"]["side"], 85.16)
        self.assertEqual(weapon["iou"]["back_or_top"], 85.96)
        self.assertEqual(weapon["iou"]["mean"], 86.43)
        self.assertAlmostEqual(weapon["skewness_p95"], 0.4231, places=4)
        self.assertAlmostEqual(weapon["envelope_error_mm"], 1.489, places=3)

        preview_paths = [p["path"] for p in weapon["previews"]]
        self.assertEqual(
            preview_paths,
            [
                "previews/05_weapon_assembled.webp",
                "previews/05_weapon_3view_matrix.webp",
                "previews/05_weapon_exploded.webp",
            ],
        )
        for rel in preview_paths:
            img_path = SITE_DIR / rel
            self.assertTrue(img_path.is_file(), f"Missing 05_Weapon preview: {rel}")
            self.assertLessEqual(img_path.stat().st_size, 180 * 1024, f"Preview exceeds 180 KB: {rel}")

        weapon_glb = SITE_DIR / weapon["model"]["path"]
        self.assertTrue(weapon_glb.is_file(), "Missing site/models/05_weapon_lod0.glb")
        self.assertLessEqual(weapon_glb.stat().st_size, 450 * 1024, "05_weapon_lod0.glb exceeds 450 KB budget")
        w_gltf, _ = _load_glb(weapon_glb)
        prim_attrs = w_gltf["meshes"][0]["primitives"][0]["attributes"]
        self.assertIn("JOINTS_0", prim_attrs)
        self.assertIn("WEIGHTS_0", prim_attrs)
        self.assertEqual(len(w_gltf.get("skins", [])), 1)
        self.assertEqual(len(w_gltf["skins"][0]["joints"]), 52)
        bone_names = {n.get("name") for n in w_gltf.get("nodes", [])}
        self.assertIn("sword_1", bone_names)
        self.assertIn("wrist_R", bone_names)

    def test_offline_approved_slot_guardrail_rejects_missing_asset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            tmp_site = tmp_root / "site"
            shutil.copytree(SITE_DIR, tmp_site)
            (tmp_site / "models" / "05_weapon_lod0.glb").unlink()

            with (
                mock.patch.object(sync_workbench_data, "REPO_ROOT", tmp_root),
                mock.patch.object(sync_workbench_data, "SITE_DIR", tmp_site),
                mock.patch.object(sync_workbench_data, "DATA_PATH", tmp_site / "data" / "status.json"),
                mock.patch.object(sync_workbench_data, "ANIM_MANIFEST_PATH", tmp_site / "data" / "jugg_animations.json"),
                mock.patch.object(sync_workbench_data, "PREVIEWS_DIR", tmp_site / "previews"),
                mock.patch.object(sync_workbench_data, "MODELS_DIR", tmp_site / "models"),
                mock.patch.object(sync_workbench_data, "TEXTURES_DIR", tmp_site / "textures"),
            ):
                with self.assertRaises(RuntimeError):
                    sync_workbench_data.sync(workspace_root=tmp_root / "missing_worktrees")

    def test_cache_version_consistency_across_frontend(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        app_js = (SITE_DIR / "app.js").read_text(encoding="utf-8")
        viewer_js = VIEWER_JS.read_text(encoding="utf-8")
        status = json.loads(STATUS_JSON.read_text(encoding="utf-8"))
        expected_ver = "20261230r7"
        self.assertEqual(status["project"].get("asset_version"), expected_ver)
        self.assertIn(f'content="{expected_ver}"', html)
        self.assertIn(f'window.__WORKBENCH_ASSET_VER__ = "{expected_ver}";', html)
        self.assertIn('http-equiv="Cache-Control"', html)
        self.assertIn('http-equiv="Pragma"', html)
        self.assertIn('http-equiv="Expires"', html)
        self.assertIn(f"styles.css?v={expected_ver}", html)
        self.assertIn(f"three.module.min.js?v={expected_ver}", html)
        self.assertIn(f"OrbitControls.js?v={expected_ver}", html)
        self.assertIn(f"GLTFLoader.js?v={expected_ver}", html)
        self.assertIn(f"app.js?v={expected_ver}", html)
        self.assertIn(f"viewer3d.js?v={expected_ver}", html)
        self.assertIn(f'"{expected_ver}"', app_js)
        self.assertIn("window.location.replace", app_js)
        self.assertIn("asset_version", app_js)
        self.assertIn(f'"{expected_ver}"', viewer_js)
        for old_ver in ("20261230r4", "20261230r5", "20261230r6"):
            self.assertNotIn(old_ver, html)
            self.assertNotIn(old_ver, app_js)
            self.assertNotIn(old_ver, viewer_js)

    def test_all_17_hero_clips_zero_flying_sword_within_25mm(self) -> None:
        """Verify all 17 hero animations (0%..100% frames, specifically taunt @ 0.8s) keep gripToPalmMm <= 25 mm."""
        weapon_glb = SITE_DIR / "models" / "05_weapon_lod0.glb"
        w_gltf, w_bin = _load_glb(weapon_glb)
        pos_acc = w_gltf["accessors"][w_gltf["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
        pos_bv = w_gltf["bufferViews"][pos_acc["bufferView"]]
        pos_off = pos_bv.get("byteOffset", 0) + pos_acc.get("byteOffset", 0)
        verts = [struct.unpack_from("<3f", w_bin, pos_off + i * 12) for i in range(pos_acc["count"])]
        y_min = min(v[1] for v in verts)
        grip_verts = [v for v in verts if 0.06 <= (v[1] - y_min) <= 0.25]
        grip_bind = tuple(sum(v[k] for v in grip_verts) / len(grip_verts) for k in range(3))

        a_gltf, a_bin = _load_glb(ANIM_GLB)
        nodes = a_gltf["nodes"]
        name_to_idx = {n["name"]: i for i, n in enumerate(nodes)}
        parent_of = [-1] * len(nodes)
        for p_idx, node in enumerate(nodes):
            for c_idx in node.get("children", []):
                parent_of[c_idx] = p_idx
        bind_t = [tuple(n.get("translation", [0.0, 0.0, 0.0])) for n in nodes]
        bind_r = [tuple(n.get("rotation", [0.0, 0.0, 0.0, 1.0])) for n in nodes]

        def q_mul(a, b):
            ax, ay, az, aw = a
            bx, by, bz, bw = b
            return (
                aw * bx + ax * bw + ay * bz - az * by,
                aw * by - ax * bz + ay * bw + az * bx,
                aw * bz + ax * by - ay * bx + az * bw,
                aw * bw - ax * bx - ay * by - az * bz,
            )

        def q_rot(q, v):
            vx, vy, vz = v
            qx, qy, qz, qw = q
            tx = 2.0 * (qy * vz - qz * vy)
            ty = 2.0 * (qz * vx - qx * vz)
            tz = 2.0 * (qx * vy - qy * vx)
            return (
                vx + qw * tx + (qy * tz - qz * ty),
                vy + qw * ty + (qz * tx - qx * tz),
                vz + qw * tz + (qx * ty - qy * tx),
            )

        def read_vec(acc_idx, n_comp):
            acc = a_gltf["accessors"][acc_idx]
            bv = a_gltf["bufferViews"][acc["bufferView"]]
            off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
            fmt = f"<{n_comp}f"
            stride = n_comp * 4
            return [struct.unpack_from(fmt, a_bin, off + i * stride) for i in range(acc["count"])]

        def fk_world(lt, lr):
            wt = [None] * len(nodes)
            wr = [None] * len(nodes)

            def solve(i):
                if wt[i] is not None:
                    return
                p = parent_of[i]
                if p < 0:
                    wt[i] = lt[i]
                    wr[i] = lr[i]
                else:
                    solve(p)
                    rt = q_rot(wr[p], lt[i])
                    wt[i] = (wt[p][0] + rt[0], wt[p][1] + rt[1], wt[p][2] + rt[2])
                    wr[i] = q_mul(wr[p], lr[i])

            for i in range(len(nodes)):
                solve(i)
            return wt, wr

        bind_wt, _ = fk_world(bind_t, bind_r)
        sw_idx = name_to_idx["sword_1"]
        wr_idx = name_to_idx["wrist_R"]
        m0_idx = name_to_idx["mid_0_R"]
        grip_local_in_sw = tuple(grip_bind[k] - bind_wt[sw_idx][k] for k in range(3))

        anims = a_gltf.get("animations", [])
        self.assertEqual(len(anims), 17, f"Expected 17 official hero clips, got {len(anims)}")

        taunt_checked_08s = False
        for anim in anims:
            clip_name = anim["name"]
            t_tracks = {}
            r_tracks = {}
            times_map = {}
            n_frames = 0
            for ch in anim["channels"]:
                n_idx = ch["target"]["node"]
                path = ch["target"]["path"]
                smp = anim["samplers"][ch["sampler"]]
                if path == "translation":
                    vals = read_vec(smp["output"], 3)
                    t_tracks[n_idx] = vals
                    times_map[n_idx] = [t[0] for t in read_vec(smp["input"], 1)]
                    n_frames = max(n_frames, len(vals))
                elif path == "rotation":
                    vals = read_vec(smp["output"], 4)
                    r_tracks[n_idx] = vals
                    n_frames = max(n_frames, len(vals))

            max_mm = 0.0
            for f in range(n_frames):
                lt = [t_tracks[i][min(f, len(t_tracks[i]) - 1)] if i in t_tracks else bind_t[i] for i in range(len(nodes))]
                lr = [r_tracks[i][min(f, len(r_tracks[i]) - 1)] if i in r_tracks else bind_r[i] for i in range(len(nodes))]
                wt, wr = fk_world(lt, lr)
                palm = tuple(0.5 * (wt[wr_idx][k] + wt[m0_idx][k]) for k in range(3))
                rg = q_rot(wr[sw_idx], grip_local_in_sw)
                grip_w = tuple(wt[sw_idx][k] + rg[k] for k in range(3))
                dist_mm = math.dist(grip_w, palm) * 1000.0
                max_mm = max(max_mm, dist_mm)

                if clip_name == "taunt":
                    ts = times_map.get(sw_idx) or next(iter(times_map.values()), [])
                    cur_t = ts[min(f, len(ts) - 1)] if ts else (f / 30.0)
                    if abs(cur_t - 0.8) <= 0.05:
                        taunt_checked_08s = True
                        self.assertLessEqual(
                            wt[sw_idx][1],
                            2.5,
                            f"taunt @ t={cur_t:.2f}s sword_1.y={wt[sw_idx][1]:.3f}m indicates cm-scale flying sword!",
                        )
                        self.assertLessEqual(
                            dist_mm,
                            25.0,
                            f"taunt @ t={cur_t:.2f}s gripToPalmMm={dist_mm:.2f} mm > 25 mm",
                        )

            self.assertLessEqual(
                max_mm,
                25.0,
                f"Hero clip '{clip_name}' max gripToPalmMm={max_mm:.2f} mm > 25 mm",
            )
        self.assertTrue(taunt_checked_08s, "Did not sample taunt around t=0.8s")

    def test_ward_6_clips_pairwise_distinct_and_mesh_preserved(self) -> None:
        ward_glb = SITE_DIR / "models" / "06_ward_lod0.glb"
        self.assertTrue(ward_glb.is_file(), "Missing site/models/06_ward_lod0.glb")
        self.assertLessEqual(ward_glb.stat().st_size, 450 * 1024, "06_ward_lod0.glb exceeds 450 KB budget")
        gltf, bin_data = _load_glb(ward_glb)

        # Approved 06_Ability2 mesh geometry & skin preserved verbatim
        prim = gltf["meshes"][0]["primitives"][0]
        pos_acc = gltf["accessors"][prim["attributes"]["POSITION"]]
        idx_acc = gltf["accessors"][prim["indices"]]
        self.assertEqual(pos_acc["count"], 4432, "06_Ability2 vertex count drifted")
        self.assertEqual(idx_acc["count"] // 3, 3968, "06_Ability2 triangle count drifted")

        anims = gltf.get("animations", [])
        expected_names = [
            "ACT_DOTA_IDLE",
            "ACT_DOTA_RUN",
            "ACT_DOTA_LOADOUT",
            "ACT_DOTA_SPAWN",
            "ACT_DOTA_CAPTURE",
            "ACT_DOTA_DIE",
        ]
        self.assertEqual([a["name"] for a in anims], expected_names)

        # All 6 ward clips must have pairwise distinct keyframe signatures
        sigs = {}
        for anim in anims:
            sig = _clip_keyframe_signature(gltf, bin_data, anim)
            self.assertNotIn(sig, sigs, f"Duplicate ward clip signature between {sigs.get(sig)} and {anim['name']}")
            sigs[sig] = anim["name"]

        # Verify distinct root/core physical motions across clips (RUN pitch, SPAWN rise, DIE sink)
        node_idx = {n["name"]: i for i, n in enumerate(gltf["nodes"])}
        root_i = node_idx["ward_root"]

        def read_track(anim, target_node, path, n_comp):
            for ch in anim["channels"]:
                if ch["target"]["node"] == target_node and ch["target"]["path"] == path:
                    acc = gltf["accessors"][anim["samplers"][ch["sampler"]]["output"]]
                    bv = gltf["bufferViews"][acc["bufferView"]]
                    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
                    return [struct.unpack_from(f"<{n_comp}f", bin_data, off + k * n_comp * 4) for k in range(acc["count"])]
            return []

        anims_by_name = {a["name"]: a for a in anims}
        spawn_t = read_track(anims_by_name["ACT_DOTA_SPAWN"], root_i, "translation", 3)
        die_t = read_track(anims_by_name["ACT_DOTA_DIE"], root_i, "translation", 3)
        run_r = read_track(anims_by_name["ACT_DOTA_RUN"], root_i, "rotation", 4)
        self.assertTrue(spawn_t and spawn_t[0][1] < -0.5 and abs(spawn_t[-1][1]) < 0.05, "ACT_DOTA_SPAWN must rise from ground")
        self.assertTrue(die_t and die_t[-1][1] < -0.5, "ACT_DOTA_DIE must sink downward")
        self.assertTrue(run_r and max(abs(q[0]) for q in run_r) > 0.12, "ACT_DOTA_RUN must exhibit forward pitch lean")

    def test_frontend_race_delegation_and_side_by_side_layout(self) -> None:
        html = INDEX_HTML.read_text(encoding="utf-8")
        css = (SITE_DIR / "styles.css").read_text(encoding="utf-8")
        js = VIEWER_JS.read_text(encoding="utf-8")

        # P0 race lock, parallel prefetch, pendingHeroClip, error retry, event delegation, mixer reset, cm guard
        for token in (
            "_loadInFlight",
            "_clearSceneGroups",
            "pendingHeroClip",
            "BUILTIN_HERO_ANIM_META",
            'closest("[data-hero-anim]")',
            'closest("[data-ward-anim]")',
            '"input"',
            "stopAllAction()",
            "setEffectiveWeight(1)",
            "setLoop(THREE.LoopRepeat, Infinity)",
            "WEAPON_MOUNT_BONES",
            "_syncWardTimelineUi",
            "v3d-ward-time-readout",
            "3.5, 2.35, 6.1",
            "v3d-retry-btn",
        ):
            self.assertIn(token, js, f"viewer3d.js missing required fix token: {token}")

        # P1 side-by-side desktop layout + mobile hero-controls directly above 3D canvas + ward frame readout + touch-action
        self.assertIn('id="v3d-ward-time-readout"', html)
        self.assertIn('class="v3d-workspace"', html)
        self.assertIn("@media (min-width: 1024px)", css)
        self.assertIn("touch-action: manipulation", css)

        pos_hero_ctrl = html.index("v3d-hero-controls")
        pos_stage_col = html.index("v3d-stage-col")
        pos_secondary_ctrl = html.index("v3d-secondary-controls")
        self.assertLess(
            pos_hero_ctrl,
            pos_stage_col,
            "Hero animation controls must appear immediately before 3D stage on mobile",
        )
        self.assertLess(
            pos_stage_col,
            pos_secondary_ctrl,
            "Secondary controls (ward/equip/base/shader) must appear after 3D stage on mobile",
        )

        # Ensure sync_workbench_data.py upgrades ward animations after FBX->GLB export
        sync_src = (REPO_ROOT / "scripts" / "sync_workbench_data.py").read_text(encoding="utf-8")
        self.assertIn("upgrade_ward_glb_distinct_animations(glb_file)", sync_src)

    def test_node_dom_three_runtime_e2e(self) -> None:
        """Run real Node DOM + Three.js runtime regression tests against site/viewer3d.js & site/app.js."""
        node_bin = (
            shutil.which("node")
            or next(
                (p for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node") if Path(p).is_file()),
                None,
            )
        )
        self.assertIsNotNone(node_bin, "Node.js binary not found (checked PATH, /opt/homebrew/bin/node, /usr/local/bin/node)")
        runtime_script = REPO_ROOT / "scripts" / "test_runtime_node.mjs"
        self.assertTrue(runtime_script.is_file(), "Missing scripts/test_runtime_node.mjs")

        proc = subprocess.run(
            [node_bin, str(runtime_script)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"Node runtime E2E failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("ALL 7 NODE DOM + THREE.JS RUNTIME REGRESSION TESTS PASSED!", proc.stdout)


    def test_all_6_slots_baked_pbr_30_textures_quality_and_budget(self) -> None:
        from PIL import Image
        import numpy as np

        status = json.loads(STATUS_JSON.read_text(encoding="utf-8"))
        slots = status["slots"]
        self.assertEqual(len(slots), 6)
        channels = ("color", "normal", "metalness", "roughness", "emissive")
        total_bytes = 0
        emissive_slots = {"01_Head", "02_Back", "05_Weapon", "06_Ability2"}

        for s in slots:
            sid = s["slot_id"]
            self.assertEqual(s.get("texture_stage"), "baked_pbr", f"{sid} must be baked_pbr")
            tmap = s.get("textures") or {}
            for ch in channels:
                self.assertIn(ch, tmap, f"{sid} missing {ch} channel")
                tp = SITE_DIR / tmap[ch]
                self.assertTrue(tp.is_file(), f"Missing texture file: {tmap[ch]}")
                total_bytes += tp.stat().st_size

            # Color texture: 512x512 & multi-zone value contrast
            col_arr = np.asarray(Image.open(SITE_DIR / tmap["color"]).convert("RGB"))
            self.assertEqual(col_arr.shape[:2], (512, 512), f"{sid} color map must be 512x512")
            self.assertGreaterEqual(float(col_arr.std()), 18.0, f"{sid} color map lacks contrast (flat color)")

            # Normal texture: tangent-space B >= 128 everywhere
            nrm_arr = np.asarray(Image.open(SITE_DIR / tmap["normal"]).convert("RGB"))
            self.assertEqual(nrm_arr.shape[:2], (512, 512), f"{sid} normal map must be 512x512")
            self.assertGreaterEqual(int(nrm_arr[:, :, 2].min()), 128, f"{sid} normal map has dead-black B < 128")

            # Emissive slots must carry real incandescent emissive pixels
            if sid in emissive_slots:
                emi_arr = np.asarray(Image.open(SITE_DIR / tmap["emissive"]).convert("RGB"))
                self.assertGreaterEqual(int(emi_arr.max()), 180, f"{sid} emissive map missing furnace glow")

        # Include base body textures in <= 2.5 MB site texture budget
        for rel in (status.get("base_model", {}).get("textures") or {}).values():
            bp = SITE_DIR / rel
            if bp.is_file():
                total_bytes += bp.stat().st_size
        self.assertLessEqual(total_bytes, 2560 * 1024, f"Total site textures exceed 2.5 MB: {total_bytes/1024:.1f} KB")

    def test_default_hidden_base_internal_chassis_and_zero_base_protrusion(self) -> None:
        import numpy as np

        html = INDEX_HTML.read_text(encoding="utf-8")
        js = VIEWER_JS.read_text(encoding="utf-8")
        self.assertIn('class="v3d-btn active" data-base-mode="hidden">纯机甲 (默认隐藏素体)</button>', html)
        self.assertIn('data-base-mode="xray">素体穿模体检 (X-Ray)</button>', html)
        self.assertIn('data-base-mode="solid">显示原始素体 (局内包络自检)</button>', html)
        self.assertNotIn('data-base-mode="undersuit"', html)

        for token in (
            'baseMode: "hidden"',
            'this.baseMesh.visible = false',
            "roughnessMap",
            "metalnessMap",
            "new THREE.Color(0xffffff)",
            "emissiveIntensity: emissiveMap ? 1.35 : 0.0",
        ):
            self.assertIn(token, js, f"viewer3d.js missing required token: {token}")

        # Verify 01_Head, 02_Back, 03_Arms, 04_Legs all carry self-contained internal mechanical chassis <= 450 KB
        for fn in ("01_head_lod0.glb", "02_back_lod0.glb", "03_arms_lod0.glb", "04_legs_lod0.glb"):
            gp = SITE_DIR / "models" / fn
            self.assertLessEqual(gp.stat().st_size, 450 * 1024, f"{fn} exceeds 450 KB budget")
            g, _ = _load_glb(gp)
            extras = g["meshes"][0].get("extras") or {}
            self.assertGreater(int(extras.get("chassis_vertex_count", 0)), 100, f"{fn} missing internal mechanical chassis vertices")
            self.assertGreater(int(extras.get("chassis_tri_count", 0)), 150, f"{fn} missing internal mechanical chassis triangles")

        # Verify 4-view orthographic Z-buffer check: 0 juggernaut_base pixels protrude outside 01..04 slots in solid mode
        import bake_6slot_pbr_materials as B

        bg, bb = B.load_glb(SITE_DIR / "models" / "juggernaut_base.glb")
        bp = bg["meshes"][0]["primitives"][0]
        b_pos = B.read_accessor(bg, bb, bp["attributes"]["POSITION"]).astype(np.float32)
        b_tris = B.read_accessor(bg, bb, bp["indices"]).reshape(-1, 3).astype(np.int32)

        a_pos_l, a_tri_l = [], []
        v_off = 0
        for fn in ("01_head_lod0.glb", "02_back_lod0.glb", "03_arms_lod0.glb", "04_legs_lod0.glb"):
            g, b = B.load_glb(SITE_DIR / "models" / fn)
            pr = g["meshes"][0]["primitives"][0]
            p = B.read_accessor(g, b, pr["attributes"]["POSITION"]).astype(np.float32)
            t = B.read_accessor(g, b, pr["indices"]).reshape(-1, 3).astype(np.int32) + v_off
            a_pos_l.append(p)
            a_tri_l.append(t)
            v_off += len(p)
        a_pos = np.concatenate(a_pos_l, axis=0)
        a_tris = np.concatenate(a_tri_l, axis=0)

        W, H = 192, 192
        for view_name, ax_u, ax_v, ax_d, sign_d in (
            ("FRONT+Z", 0, 1, 2, 1.0),
            ("BACK-Z", 0, 1, 2, -1.0),
            ("LEFT+X", 2, 1, 0, 1.0),
            ("RIGHT-X", 2, 1, 0, -1.0),
        ):
            z_armor = np.full((H, W), -1e9, dtype=np.float32)
            au = (a_pos[:, ax_u] + 0.65) / 1.30 * W
            av = a_pos[:, ax_v] / 1.85 * H
            ad = a_pos[:, ax_d] * sign_d
            for i0, i1, i2 in a_tris:
                x0, y0, z0 = au[i0], av[i0], ad[i0]
                x1, y1, z1 = au[i1], av[i1], ad[i1]
                x2, y2, z2 = au[i2], av[i2], ad[i2]
                bx0, bx1 = max(0, int(min(x0, x1, x2))), min(W - 1, int(max(x0, x1, x2)) + 1)
                by0, by1 = max(0, int(min(y0, y1, y2))), min(H - 1, int(max(y0, y1, y2)) + 1)
                if bx1 < bx0 or by1 < by0:
                    continue
                den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
                if abs(den) < 1e-5:
                    continue
                gx, gy = np.meshgrid(np.arange(bx0, bx1 + 1) + 0.5, np.arange(by0, by1 + 1) + 0.5)
                w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / den
                w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / den
                w2 = 1.0 - w0 - w1
                m = (w0 >= -0.01) & (w1 >= -0.01) & (w2 >= -0.01)
                if m.any():
                    zz = w0 * z0 + w1 * z1 + w2 * z2
                    sub = z_armor[by0 : by1 + 1, bx0 : bx1 + 1]
                    sub[m] = np.maximum(sub[m], zz[m])

            z_base = np.full((H, W), -1e9, dtype=np.float32)
            bu = (b_pos[:, ax_u] + 0.65) / 1.30 * W
            bv = b_pos[:, ax_v] / 1.85 * H
            bd = b_pos[:, ax_d] * sign_d
            for i0, i1, i2 in b_tris:
                x0, y0, z0 = bu[i0], bv[i0], bd[i0]
                x1, y1, z1 = bu[i1], bv[i1], bd[i1]
                x2, y2, z2 = bu[i2], bv[i2], bd[i2]
                bx0, bx1 = max(0, int(min(x0, x1, x2))), min(W - 1, int(max(x0, x1, x2)) + 1)
                by0, by1 = max(0, int(min(y0, y1, y2))), min(H - 1, int(max(y0, y1, y2)) + 1)
                if bx1 < bx0 or by1 < by0:
                    continue
                den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
                if abs(den) < 1e-5:
                    continue
                gx, gy = np.meshgrid(np.arange(bx0, bx1 + 1) + 0.5, np.arange(by0, by1 + 1) + 0.5)
                w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / den
                w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / den
                w2 = 1.0 - w0 - w1
                m = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
                if m.any():
                    zz = w0 * z0 + w1 * z1 + w2 * z2
                    sub = z_base[by0 : by1 + 1, bx0 : bx1 + 1]
                    sub[m] = np.maximum(sub[m], zz[m])

            leaked = int(((z_base > -1e8) & (z_base > z_armor + 0.0005)).sum())
            self.assertEqual(leaked, 0, f"{view_name}: {leaked} juggernaut_base pixels protrude outside mecha envelope")


if __name__ == "__main__":
    unittest.main()
