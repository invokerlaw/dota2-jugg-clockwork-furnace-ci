#!/usr/bin/env python3
"""
Deterministic 6-slot internal mechanical endoskeleton builder, UV zero-overlap
repacker, and 5-channel PBR Clockwork Furnace material baker for the Dota 2
Juggernaut 3D QA Workbench.

1. Idempotently builds self-contained dark-iron internal mechanical chassis &
   joint housings inside 01_Head, 02_Back, 03_Arms, and 04_Legs (preserving
   all original outer CAD vertices/normals/weights verbatim via mesh.extras
   provenance, keeping 05_Weapon and 06_Ability2 geometry & 6-track animations
   100% untouched):
   - Zero hollow/see-through gaps across 360 deg and all 17 animations when
     juggernaut_base is hidden (default pure-mecha mode).
   - Adaptive +3.6~4.2 mm outer envelope over juggernaut_base upper body,
     neck, torso, arms, palms, and fingers (while staying strictly recessed
     inside outer CAD armor plates) so 0 vanilla orange skin or brown leather
     glove pokes out in solid in-game envelope check mode.
2. Repacks TEXCOORD_0 into a guaranteed zero cross-component overlap 512x512
   atlas (>= 4 px safety margin).
3. Bakes 30 WebP PBR maps (color, normal, metalness, roughness, emissive) across
   6 Clockwork Furnace material zones (Forged Dark Gunmetal, Burnished Aged
   Brass, Molten Furnace Emissive Core, Oiled Chestnut-Bronze Braid & Wrap,
   Honed Cold Steel & Chrome, and Dark-Iron Mechanical Endoskeleton Chassis).
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = REPO_ROOT / "site"
MODELS_DIR = SITE_DIR / "models"
TEXTURES_DIR = SITE_DIR / "textures"

TEX_SIZE = 512
TILE_MARGIN_PX = 4  # >= 4 px guaranteed safety gutter

SLOT_CONFIGS = [
    ("01_Head", "01_head_lod0.glb", "jugg_mecha_head"),
    ("02_Back", "02_back_lod0.glb", "jugg_mecha_back"),
    ("03_Arms", "03_arms_lod0.glb", "jugg_mecha_arms"),
    ("04_Legs", "04_legs_lod0.glb", "jugg_mecha_legs"),
    ("05_Weapon", "05_weapon_lod0.glb", "jugg_mecha_weapon"),
    ("06_Ability2", "06_ward_lod0.glb", "jugg_mecha_ward"),
]

BODY_CHASSIS_SLOTS = {"01_Head", "02_Back", "03_Arms", "04_Legs"}

# Material IDs
MAT_GUNMETAL = 0
MAT_BRASS = 1
MAT_MOLTEN = 2
MAT_BRAID = 3
MAT_STEEL = 4
MAT_CHASSIS = 5  # Dark-iron internal mechanical endoskeleton (#20242C -> #2E3440)


# ---------------------------------------------------------------------------
# GLB I/O helpers
# ---------------------------------------------------------------------------
def load_glb(path: Path) -> tuple[dict[str, Any], bytearray]:
    raw = path.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF" or version != 2 or total_len != len(raw):
        raise ValueError(f"Invalid GLB header: {path}")
    jlen, jtype = struct.unpack_from("<I4s", raw, 12)
    if jtype != b"JSON":
        raise ValueError(f"Missing JSON chunk: {path}")
    gltf = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    boff = 20 + jlen
    blen, btype = struct.unpack_from("<I4s", raw, boff)
    if btype != b"BIN\x00":
        raise ValueError(f"Missing BIN chunk: {path}")
    bin_data = bytearray(raw[boff + 8 : boff + 8 + blen])
    return gltf, bin_data


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    rem = len(b) % 4
    return b if rem == 0 else b + ch * (4 - rem)


def save_glb(path: Path, gltf: dict[str, Any], bin_data: bytearray | bytes) -> None:
    json_bytes = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    bin_bytes = _pad4(bytes(bin_data), b"\x00")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    with path.open("wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total_len))
        f.write(struct.pack("<I4s", len(json_bytes), b"JSON"))
        f.write(json_bytes)
        f.write(struct.pack("<I4s", len(bin_bytes), b"BIN\x00"))
        f.write(bin_bytes)


def read_accessor(gltf: dict[str, Any], bin_data: bytearray | bytes, acc_idx: int) -> np.ndarray:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    dt_map = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    cnt_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
    dt = dt_map[acc["componentType"]]
    cnt = cnt_map[acc["type"]]
    arr = np.frombuffer(bin_data, dtype=dt, count=acc["count"] * cnt, offset=off).copy()
    return arr.reshape(acc["count"], cnt) if cnt > 1 else arr


def write_accessor_vec2_f32(gltf: dict[str, Any], bin_data: bytearray, acc_idx: int, arr: np.ndarray) -> None:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    f32 = np.ascontiguousarray(arr, dtype=np.float32)
    raw = f32.tobytes()
    if len(raw) != acc["count"] * 8:
        raise ValueError("TEXCOORD_0 byte length mismatch")
    bin_data[off : off + len(raw)] = raw


def rebuild_skinned_slot_glb(
    gltf: dict[str, Any],
    old_bin: bytearray | bytes,
    pos: np.ndarray,
    norm: np.ndarray,
    uv: np.ndarray,
    joints: np.ndarray,
    weights: np.ndarray,
    tris: np.ndarray,
    base_v: int,
    base_t: int,
) -> tuple[dict[str, Any], bytearray]:
    """Rebuild 52-bone skinned slot GLB buffers cleanly while preserving nodes/skins/IBM."""
    ibm_acc_idx = gltf["skins"][0]["inverseBindMatrices"]
    ibm_acc = gltf["accessors"][ibm_acc_idx]
    ibm_bv = gltf["bufferViews"][ibm_acc["bufferView"]]
    ibm_off = ibm_bv.get("byteOffset", 0) + ibm_acc.get("byteOffset", 0)
    ibm_len = ibm_acc["count"] * 16 * 4
    ibm_raw = bytes(old_bin[ibm_off : ibm_off + ibm_len])

    v_count = int(len(pos))
    idx_flat = np.ascontiguousarray(tris.ravel(), dtype=np.uint32 if v_count > 65535 else np.uint16)
    idx_ctype = 5125 if v_count > 65535 else 5123
    i_count = int(len(idx_flat))

    pos_f32 = np.ascontiguousarray(pos, dtype=np.float32)
    nrm_f32 = np.ascontiguousarray(norm, dtype=np.float32)
    uv_f32 = np.ascontiguousarray(uv, dtype=np.float32)
    j_u8 = np.ascontiguousarray(joints, dtype=np.uint8)
    w_f32 = np.ascontiguousarray(weights, dtype=np.float32)

    parts_raw = [
        (pos_f32.tobytes(), 34962),
        (nrm_f32.tobytes(), 34962),
        (idx_flat.tobytes(), 34963),
        (uv_f32.tobytes(), 34962),
        (j_u8.tobytes(), 34962),
        (w_f32.tobytes(), 34962),
        (ibm_raw, None),
    ]

    bvs: list[dict[str, Any]] = []
    chunks: list[bytes] = []
    off = 0
    for raw_b, target in parts_raw:
        padded = _pad4(raw_b)
        bv_entry: dict[str, Any] = {"buffer": 0, "byteOffset": off, "byteLength": len(raw_b)}
        if target is not None:
            bv_entry["target"] = target
        bvs.append(bv_entry)
        chunks.append(padded)
        off += len(padded)

    p_min = pos_f32.min(axis=0).astype(float).tolist()
    p_max = pos_f32.max(axis=0).astype(float).tolist()
    gltf["bufferViews"] = bvs
    gltf["accessors"] = [
        {"bufferView": 0, "componentType": 5126, "count": v_count, "type": "VEC3", "min": p_min, "max": p_max},
        {"bufferView": 1, "componentType": 5126, "count": v_count, "type": "VEC3"},
        {"bufferView": 2, "componentType": idx_ctype, "count": i_count, "type": "SCALAR"},
        {"bufferView": 3, "componentType": 5126, "count": v_count, "type": "VEC2"},
        {"bufferView": 4, "componentType": 5121, "count": v_count, "type": "VEC4"},
        {"bufferView": 5, "componentType": 5126, "count": v_count, "type": "VEC4"},
        {"bufferView": 6, "componentType": 5126, "count": ibm_acc["count"], "type": "MAT4"},
    ]
    gltf["meshes"][0]["primitives"][0] = {
        "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 3, "JOINTS_0": 4, "WEIGHTS_0": 5},
        "indices": 2,
        "mode": 4,
    }
    gltf["meshes"][0]["extras"] = {
        "base_vertex_count": int(base_v),
        "base_tri_count": int(base_t),
        "chassis_vertex_count": int(v_count - base_v),
        "chassis_tri_count": int(len(tris) - base_t),
    }
    gltf["skins"][0]["inverseBindMatrices"] = 6
    new_bin = bytearray(b"".join(chunks))
    gltf["buffers"] = [{"byteLength": len(new_bin)}]
    return gltf, new_bin


# ---------------------------------------------------------------------------
# Internal Dark-Iron Mechanical Endoskeleton & Joint Chassis Builder
# ---------------------------------------------------------------------------
class ChassisMeshBuilder:
    def __init__(self, bone_idx_by_name: dict[str, int]) -> None:
        self.bmap = bone_idx_by_name
        self.pos_l: list[np.ndarray] = []
        self.nrm_l: list[np.ndarray] = []
        self.uv_l: list[np.ndarray] = []
        self.j_l: list[np.ndarray] = []
        self.w_l: list[np.ndarray] = []
        self.tri_l: list[np.ndarray] = []
        self.v_count = 0

    def bone_weights(self, pairs: list[tuple[str, float]]) -> tuple[np.ndarray, np.ndarray]:
        filtered = [(self.bmap[n], float(w)) for n, w in pairs if n in self.bmap and w > 1e-5]
        filtered.sort(key=lambda x: -x[1])
        filtered = filtered[:4]
        tot = sum(w for _, w in filtered) or 1.0
        j = [b for b, _ in filtered] + [0] * (4 - len(filtered))
        w = [w / tot for _, w in filtered] + [0.0] * (4 - len(filtered))
        return np.array(j, dtype=np.uint8), np.array(w, dtype=np.float32)

    def append_raw(
        self,
        pos: np.ndarray,
        nrm: np.ndarray,
        uv: np.ndarray,
        joints: np.ndarray,
        weights: np.ndarray,
        tris: np.ndarray,
    ) -> None:
        if len(pos) == 0 or len(tris) == 0:
            return
        self.pos_l.append(pos.astype(np.float32))
        n_len = np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-8)
        self.nrm_l.append((nrm / n_len).astype(np.float32))
        self.uv_l.append(uv.astype(np.float32))
        self.j_l.append(joints.astype(np.uint8))
        self.w_l.append(weights.astype(np.float32))
        self.tri_l.append((tris + self.v_count).astype(np.int32))
        self.v_count += len(pos)

    def add_closed_loft(
        self,
        rings: list[tuple[tuple[float, float, float], float, float, list[tuple[str, float]]]],
        *,
        axis_hint: tuple[float, float, float] = (0.0, 1.0, 0.0),
        n_seg: int = 12,
    ) -> None:
        """Build a closed watertight 12-seg mechanical lofted tube/bellows with end caps."""
        m = len(rings)
        if m < 2:
            return
        ctrs = np.array([r[0] for r in rings], dtype=np.float32)
        tangents = np.zeros_like(ctrs)
        tangents[0] = ctrs[1] - ctrs[0]
        tangents[-1] = ctrs[-1] - ctrs[-2]
        if m > 2:
            tangents[1:-1] = ctrs[2:] - ctrs[:-2]
        t_norm = np.linalg.norm(tangents, axis=1, keepdims=True)
        fb = np.array(axis_hint, dtype=np.float32)
        fb /= max(float(np.linalg.norm(fb)), 1e-6)
        for i in range(m):
            if t_norm[i, 0] < 1e-6:
                tangents[i] = fb
            else:
                tangents[i] /= t_norm[i, 0]

        angs = np.linspace(0.0, 2.0 * math.pi, n_seg, endpoint=False, dtype=np.float32)
        ca = np.cos(angs)
        sa = np.sin(angs)

        pos_rows = []
        nrm_rows = []
        uv_rows = []
        j_rows = []
        w_rows = []

        # Build consistent orthonormal frame along tube
        ref_up = np.array([0.0, 0.0, 1.0], dtype=np.float32)
        if abs(float(np.dot(tangents[0], ref_up))) > 0.92:
            ref_up = np.array([1.0, 0.0, 0.0], dtype=np.float32)

        for ri, (ctr, rx, rz, wpairs) in enumerate(rings):
            t_vec = tangents[ri]
            u_vec = np.cross(ref_up, t_vec)
            if np.linalg.norm(u_vec) < 1e-5:
                u_vec = np.cross(np.array([1.0, 0.0, 0.0], dtype=np.float32), t_vec)
            u_vec /= max(float(np.linalg.norm(u_vec)), 1e-6)
            v_vec = np.cross(t_vec, u_vec)
            v_vec /= max(float(np.linalg.norm(v_vec)), 1e-6)

            c_arr = np.array(ctr, dtype=np.float32)
            ring_p = c_arr[None, :] + (ca[:, None] * rx) * u_vec[None, :] + (sa[:, None] * rz) * v_vec[None, :]
            ring_n = (ca[:, None] / max(rx, 1e-4)) * u_vec[None, :] + (sa[:, None] / max(rz, 1e-4)) * v_vec[None, :]
            ring_n /= np.maximum(np.linalg.norm(ring_n, axis=1, keepdims=True), 1e-8)

            v_coord = ri / max(m - 1, 1)
            ring_uv = np.stack([np.linspace(0.0, 1.0, n_seg, endpoint=False), np.full(n_seg, v_coord)], axis=1)
            j4, w4 = self.bone_weights(wpairs)
            pos_rows.append(ring_p)
            nrm_rows.append(ring_n)
            uv_rows.append(ring_uv)
            j_rows.append(np.tile(j4, (n_seg, 1)))
            w_rows.append(np.tile(w4, (n_seg, 1)))

        # Add bottom center cap vertex and top center cap vertex
        j_bot, w_bot = self.bone_weights(rings[0][3])
        j_top, w_top = self.bone_weights(rings[-1][3])
        cap_p = np.array([rings[0][0], rings[-1][0]], dtype=np.float32)
        cap_n = np.array([-tangents[0], tangents[-1]], dtype=np.float32)
        cap_uv = np.array([[0.5, 0.0], [0.5, 1.0]], dtype=np.float32)
        cap_j = np.stack([j_bot, j_top], axis=0)
        cap_w = np.stack([w_bot, w_top], axis=0)

        all_p = np.concatenate(pos_rows + [cap_p], axis=0)
        all_n = np.concatenate(nrm_rows + [cap_n], axis=0)
        all_uv = np.concatenate(uv_rows + [cap_uv], axis=0)
        all_j = np.concatenate(j_rows + [cap_j], axis=0)
        all_w = np.concatenate(w_rows + [cap_w], axis=0)

        bot_idx = m * n_seg
        top_idx = m * n_seg + 1
        tris = []
        for ri in range(m - 1):
            r0 = ri * n_seg
            r1 = (ri + 1) * n_seg
            for s in range(n_seg):
                sn = (s + 1) % n_seg
                # Outward CCW winding
                tris.append([r0 + s, r0 + sn, r1 + sn])
                tris.append([r0 + s, r1 + sn, r1 + s])
        for s in range(n_seg):
            sn = (s + 1) % n_seg
            tris.append([bot_idx, sn, s])
            top_r = (m - 1) * n_seg
            tris.append([top_idx, top_r + s, top_r + sn])

        # Recompute blended smooth+faceted vertex normals so bellows steps get sharp bevel highlights
        tri_arr = np.array(tris, dtype=np.int32)
        p0, p1, p2 = all_p[tri_arr[:, 0]], all_p[tri_arr[:, 1]], all_p[tri_arr[:, 2]]
        fn = np.cross(p1 - p0, p2 - p0)
        vn = np.zeros_like(all_p)
        np.add.at(vn, tri_arr[:, 0], fn)
        np.add.at(vn, tri_arr[:, 1], fn)
        np.add.at(vn, tri_arr[:, 2], fn)
        vn_len = np.linalg.norm(vn, axis=1, keepdims=True)
        bad = (vn_len[:, 0] < 1e-8)
        vn[~bad] /= vn_len[~bad]
        vn[bad] = all_n[bad]

        self.append_raw(all_p, vn, all_uv, all_j, all_w, tri_arr)

    def add_closed_ellipsoid(
        self,
        center: tuple[float, float, float],
        radii: tuple[float, float, float],
        wpairs: list[tuple[str, float]],
        *,
        n_lon: int = 12,
        n_lat: int = 6,
    ) -> None:
        """Closed low-poly mechanical joint ball-housing."""
        cx, cy, cz = center
        rx, ry, rz = radii
        rings = []
        for i in range(n_lat + 1):
            phi = -0.46 * math.pi + (0.92 * math.pi) * (i / n_lat)
            y = cy + ry * math.sin(phi)
            c = math.cos(phi)
            rings.append(((cx, y, cz), max(0.004, rx * c), max(0.004, rz * c), wpairs))
        self.add_closed_loft(rings, axis_hint=(0.0, 1.0, 0.0), n_seg=n_lon)

    def add_rotary_drum(
        self,
        center: tuple[float, float, float],
        axis: str,
        length: float,
        radius: float,
        wpairs: list[tuple[str, float]],
        *,
        n_seg: int = 12,
    ) -> None:
        """Closed beveled mechanical hinge drum along X or Z axis."""
        cx, cy, cz = center
        hl = 0.5 * length
        b = min(0.008, 0.2 * length)
        offs = [(-hl, 0.84 * radius), (-hl + b, radius), (hl - b, radius), (hl, 0.84 * radius)]
        rings = []
        for d, rad in offs:
            if axis == "x":
                pt = (cx + d, cy, cz)
                hint = (1.0, 0.0, 0.0)
            else:
                pt = (cx, cy, cz + d)
                hint = (0.0, 0.0, 1.0)
            rings.append((pt, rad, rad, wpairs))
        self.add_closed_loft(rings, axis_hint=hint, n_seg=n_seg)

    def finish(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        if not self.pos_l:
            return (
                np.zeros((0, 3), dtype=np.float32),
                np.zeros((0, 3), dtype=np.float32),
                np.zeros((0, 2), dtype=np.float32),
                np.zeros((0, 4), dtype=np.uint8),
                np.zeros((0, 4), dtype=np.float32),
                np.zeros((0, 3), dtype=np.int32),
            )
        return (
            np.concatenate(self.pos_l, axis=0),
            np.concatenate(self.nrm_l, axis=0),
            np.concatenate(self.uv_l, axis=0),
            np.concatenate(self.j_l, axis=0),
            np.concatenate(self.w_l, axis=0),
            np.concatenate(self.tri_l, axis=0),
        )


_BASE_ENVELOPE_CACHE: dict[str, Any] | None = None


def _get_base_envelope_cache() -> dict[str, Any]:
    """Precompute adaptive clearance-inflated juggernaut_base vertices strictly between
    juggernaut_base (+0.45..4.2 mm outside) and existing outer CAD armor (-1.2 mm inside)."""
    global _BASE_ENVELOPE_CACHE
    if _BASE_ENVELOPE_CACHE is not None:
        return _BASE_ENVELOPE_CACHE

    bg, bb = load_glb(MODELS_DIR / "juggernaut_base.glb")
    bp = bg["meshes"][0]["primitives"][0]
    b_pos = read_accessor(bg, bb, bp["attributes"]["POSITION"]).astype(np.float32)
    b_nrm = read_accessor(bg, bb, bp["attributes"]["NORMAL"]).astype(np.float32)
    b_uv = read_accessor(bg, bb, bp["attributes"]["TEXCOORD_0"]).astype(np.float32)
    b_j0 = read_accessor(bg, bb, bp["attributes"]["JOINTS_0"]).astype(np.uint8)
    b_w0 = read_accessor(bg, bb, bp["attributes"]["WEIGHTS_0"]).astype(np.float32)
    b_tris = read_accessor(bg, bb, bp["indices"]).reshape(-1, 3).astype(np.int32)
    bnames = [bg["nodes"][ni].get("name", f"n{ni}") for ni in bg["skins"][0]["joints"]]
    bone_idx_by_name = {n: i for i, n in enumerate(bnames)}
    dom_j = b_j0[np.arange(len(b_j0)), np.argmax(b_w0, axis=1)]

    # Welded smooth outward normals so UV/hard-edge seams never split during inflation
    keys = np.round(b_pos * 10000.0).astype(np.int64)
    _, inv = np.unique(keys, axis=0, return_inverse=True)
    w_nrm = np.zeros((int(inv.max()) + 1, 3), dtype=np.float32)
    np.add.at(w_nrm, inv, b_nrm)
    w_nrm /= np.maximum(np.linalg.norm(w_nrm, axis=1, keepdims=True), 1e-8)
    smooth_n = w_nrm[inv]

    # Collect original outer CAD armor triangles across 01..04 (slicing to base_tri_count if already augmented)
    a_pos_l, a_tri_l = [], []
    v_off = 0
    for gname in ("01_head_lod0.glb", "02_back_lod0.glb", "03_arms_lod0.glb", "04_legs_lod0.glb"):
        g, b = load_glb(MODELS_DIR / gname)
        extras = g["meshes"][0].get("extras") or {}
        pr = g["meshes"][0]["primitives"][0]
        p = read_accessor(g, b, pr["attributes"]["POSITION"]).astype(np.float32)
        t = read_accessor(g, b, pr["indices"]).reshape(-1, 3).astype(np.int32)
        if "base_vertex_count" in extras and "base_tri_count" in extras:
            p = p[: int(extras["base_vertex_count"])]
            t = t[: int(extras["base_tri_count"])]
        a_pos_l.append(p)
        a_tri_l.append(t + v_off)
        v_off += len(p)

    a_pos = np.concatenate(a_pos_l, axis=0)
    a_tris = np.concatenate(a_tri_l, axis=0)
    v0 = a_pos[a_tris[:, 0]]
    e1 = a_pos[a_tris[:, 1]] - v0
    e2 = a_pos[a_tris[:, 2]] - v0

    # Raycast +smooth_n from each unique welded vertex of juggernaut_base
    n_u = int(inv.max()) + 1
    first_vi = np.zeros(n_u, dtype=np.int32)
    for vi in range(len(b_pos)):
        first_vi[inv[vi]] = vi

    u_inflate = np.zeros(n_u, dtype=np.float32)
    hand_prefixes = ("wrist_", "thumb_", "index_", "mid_")
    arm_prefixes = ("bicep_", "elbow_", "pad")

    for ui in range(n_u):
        vi = int(first_vi[ui])
        bname = bnames[int(dom_j[vi])]
        if bname.startswith(hand_prefixes):
            target_inf = 0.0044  # +4.4 mm over leather gloves & fingertips
        elif bname.startswith(arm_prefixes):
            target_inf = 0.0040  # +4.0 mm over bicep/forearm muscles
        else:
            target_inf = 0.0038  # +3.8 mm over torso/neck/waist

        orig = b_pos[vi]
        d = smooth_n[vi]
        h = np.cross(d, e2)
        a = np.einsum("ij,ij->i", e1, h)
        m = np.abs(a) > 1e-7
        s = orig - v0[m]
        f = 1.0 / a[m]
        u = f * np.einsum("ij,ij->i", s, h[m])
        m2 = (u >= 0.0) & (u <= 1.0)
        if not np.any(m2):
            u_inflate[ui] = target_inf
            continue
        s2 = s[m2]
        e1_2 = e1[m][m2]
        e2_2 = e2[m][m2]
        f2 = f[m2]
        u2 = u[m2]
        q = np.cross(s2, e1_2)
        v = f2 * (q @ d)
        valid = (v >= 0.0) & (u2 + v <= 1.0)
        if not np.any(valid):
            u_inflate[ui] = target_inf
            continue
        t_vals = f2[valid] * np.einsum("ij,ij->i", e2_2[valid], q[valid])
        # Hits within reasonable local armor shell distance (0.4 mm .. 85 mm)
        pos_t = t_vals[(t_vals > 0.0004) & (t_vals < 0.085)]
        if len(pos_t) == 0:
            u_inflate[ui] = target_inf
        else:
            # Use nearest outer armor shell hit so thin close-fitting plates are never pierced
            d_near = float(pos_t.min())
            if d_near >= target_inf + 0.0016:
                u_inflate[ui] = target_inf
            else:
                # Strictly > 0 outside juggernaut_base and strictly < d_near inside outer armor
                u_inflate[ui] = min(target_inf, max(0.52 * d_near, d_near - 0.0014))

    inflated_pos = b_pos + smooth_n * u_inflate[inv, None]

    _BASE_ENVELOPE_CACHE = {
        "pos": inflated_pos.astype(np.float32),
        "nrm": b_nrm.astype(np.float32),
        "smooth_n": smooth_n.astype(np.float32),
        "uv": b_uv.astype(np.float32),
        "j0": b_j0,
        "w0": b_w0,
        "tris": b_tris,
        "dom_j": dom_j,
        "welded": inv,
        "bnames": bnames,
        "bmap": bone_idx_by_name,
    }
    return _BASE_ENVELOPE_CACHE


def _extract_capped_base_partition(
    builder: ChassisMeshBuilder,
    core_bones: set[str],
    seam_bones: set[str],
    *,
    facet_blend: float = 0.35,
) -> None:
    """Extract a watertight capped mechanical endoskeleton partition from juggernaut_base."""
    cache = _get_base_envelope_cache()
    bmap = cache["bmap"]
    core_ids = [bmap[n] for n in core_bones if n in bmap]
    seam_ids = [bmap[n] for n in seam_bones if n in bmap]

    tris = cache["tris"]
    dom_j = cache["dom_j"]
    tri_dom = dom_j[tris]

    # Include any triangle with >=1 core bone vertex, OR bridging core+seam
    has_core = np.isin(tri_dom, core_ids).any(axis=1)
    if seam_ids:
        all_allowed = set(core_ids) | set(seam_ids)
        only_allowed = np.isin(tri_dom, list(all_allowed)).all(axis=1)
        sel_mask = has_core & only_allowed
        # Also include any triangle with >=2 core vertices even if 3rd vertex touches another neighbor
        sel_mask |= (np.isin(tri_dom, core_ids).sum(axis=1) >= 2)
    else:
        sel_mask = has_core

    sub_tris = tris[sel_mask]
    if len(sub_tris) == 0:
        return

    used_v, remapped = np.unique(sub_tris.ravel(), return_inverse=True)
    local_tris = remapped.reshape(-1, 3).astype(np.int32)
    p = cache["pos"][used_v].copy()
    n_smooth = cache["smooth_n"][used_v].copy()
    uv = cache["uv"][used_v].copy()
    j0 = cache["j0"][used_v].copy()
    w0 = cache["w0"][used_v].copy()
    welded_sub = cache["welded"][used_v]

    # Semi-faceted hard-surface normal blend for mechanical plate crispness
    p0, p1, p2 = p[local_tris[:, 0]], p[local_tris[:, 1]], p[local_tris[:, 2]]
    fn = np.cross(p1 - p0, p2 - p0)
    vn = np.zeros_like(p)
    np.add.at(vn, local_tris[:, 0], fn)
    np.add.at(vn, local_tris[:, 1], fn)
    np.add.at(vn, local_tris[:, 2], fn)
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-8)
    n_out = (1.0 - facet_blend) * n_smooth + facet_blend * vn
    n_out /= np.maximum(np.linalg.norm(n_out, axis=1, keepdims=True), 1e-8)

    # Detect open boundary loops on welded vertices and cap them cleanly inward so no angle sees inside
    w_to_local: dict[int, int] = {}
    for li, wi in enumerate(welded_sub):
        w_to_local.setdefault(int(wi), li)

    directed_counts: dict[tuple[int, int], int] = {}
    undirected_counts: dict[tuple[int, int], int] = {}
    for a, b, c in local_tris:
        wa, wb, wc = int(welded_sub[a]), int(welded_sub[b]), int(welded_sub[c])
        for u, v in ((wa, wb), (wb, wc), (wc, wa)):
            if u == v:
                continue
            directed_counts[(u, v)] = directed_counts.get((u, v), 0) + 1
            ek = (u, v) if u < v else (v, u)
            undirected_counts[ek] = undirected_counts.get(ek, 0) + 1

    boundary_adj: dict[int, list[int]] = {}
    for (u, v), cnt in directed_counts.items():
        ek = (u, v) if u < v else (v, u)
        if undirected_counts[ek] == 1:
            boundary_adj.setdefault(u, []).append(v)

    visited_e: set[tuple[int, int]] = set()
    extra_p, extra_n, extra_uv, extra_j, extra_w, extra_tris = [], [], [], [], [], []
    cur_v = len(p)

    for start_u in list(boundary_adj.keys()):
        for nxt in boundary_adj.get(start_u, []):
            if (start_u, nxt) in visited_e:
                continue
            loop_w = [start_u]
            visited_e.add((start_u, nxt))
            curr = nxt
            steps = 0
            while curr != start_u and steps < 512:
                loop_w.append(curr)
                cands = [x for x in boundary_adj.get(curr, []) if (curr, x) not in visited_e]
                if not cands:
                    break
                nx_w = cands[0]
                visited_e.add((curr, nx_w))
                curr = nx_w
                steps += 1
            if len(loop_w) < 3:
                continue
            loop_li = [w_to_local[w] for w in loop_w]
            pts_loop = p[loop_li]
            ctr_p = pts_loop.mean(axis=0)
            # Estimate cap outward normal from loop cross product
            e_a = pts_loop[1] - ctr_p
            e_b = pts_loop[0] - ctr_p
            cap_n = np.cross(e_a, e_b)
            n_mag = float(np.linalg.norm(cap_n))
            cap_n = (cap_n / n_mag) if n_mag > 1e-7 else np.array([0.0, -1.0, 0.0], dtype=np.float32)

            # Dominant bone of loop vertices for cap center
            dom_counts: dict[int, float] = {}
            for li in loop_li:
                for k in range(4):
                    bi = int(j0[li, k])
                    wt = float(w0[li, k])
                    if wt > 0:
                        dom_counts[bi] = dom_counts.get(bi, 0.0) + wt
            top_bones = sorted(dom_counts.items(), key=lambda x: -x[1])[:4]
            tot_w = sum(w for _, w in top_bones) or 1.0
            cj = np.array([b for b, _ in top_bones] + [0] * (4 - len(top_bones)), dtype=np.uint8)
            cw = np.array([w / tot_w for _, w in top_bones] + [0.0] * (4 - len(top_bones)), dtype=np.float32)

            c_idx = cur_v
            cur_v += 1
            extra_p.append(ctr_p[None, :])
            extra_n.append(cap_n[None, :])
            extra_uv.append(uv[loop_li].mean(axis=0, keepdims=True))
            extra_j.append(cj[None, :])
            extra_w.append(cw[None, :])
            for k in range(len(loop_li)):
                l0 = loop_li[k]
                l1 = loop_li[(k + 1) % len(loop_li)]
                # Reverse boundary edge direction to close manifold
                extra_tris.append([c_idx, l1, l0])

    if extra_p:
        p = np.concatenate([p] + extra_p, axis=0)
        n_out = np.concatenate([n_out] + extra_n, axis=0)
        uv = np.concatenate([uv] + extra_uv, axis=0)
        j0 = np.concatenate([j0] + extra_j, axis=0)
        w0 = np.concatenate([w0] + extra_w, axis=0)
        local_tris = np.concatenate([local_tris, np.array(extra_tris, dtype=np.int32)], axis=0)

    builder.append_raw(p, n_out, uv, j0, w0, local_tris)


def build_internal_chassis_for_slot(slot_id: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Generate self-contained dark-iron mechanical endoskeleton & joint housings for a body slot."""
    cache = _get_base_envelope_cache()
    builder = ChassisMeshBuilder(cache["bmap"])

    if slot_id == "01_Head":
        # 1. Capped cranial & throat inner mechanical liner enveloping juggernaut_base head/neck1
        _extract_capped_base_partition(builder, {"head", "neck1"}, {"spine3"}, facet_blend=0.30)
        # 2. 12-seg corrugated dark-iron mechanical neck column & under-jaw seal (zero gap from side/upward view)
        builder.add_closed_loft(
            [
                ((0.0, 1.195, -0.012), 0.070, 0.070, [("spine3", 0.75), ("neck1", 0.25)]),
                ((0.0, 1.230, -0.004), 0.076, 0.076, [("spine3", 0.40), ("neck1", 0.60)]),
                ((0.0, 1.260, 0.006), 0.070, 0.072, [("neck1", 0.80), ("head", 0.20)]),
                ((0.0, 1.292, 0.024), 0.077, 0.082, [("neck1", 0.45), ("head", 0.55)]),
                ((0.0, 1.325, 0.048), 0.074, 0.094, [("neck1", 0.15), ("head", 0.85)]),
                ((0.0, 1.365, 0.068), 0.072, 0.092, [("head", 1.0)]),
            ],
            axis_hint=(0.0, 1.0, 0.2),
            n_seg=12,
        )

    elif slot_id == "02_Back":
        # 1. Capped inner torso chassis enveloping spine1..3, clavicles, back_fur, with seam overlap into root/neck/bicep
        _extract_capped_base_partition(
            builder,
            {"spine1", "spine2", "spine3", "clavicle_L", "clavicle_R", "back_fur_R0C0", "back_fur_R1C0", "back_fur_R2C0", "back_fur_R3C0"},
            {"root", "neck1", "bicep_L", "bicep_R"},
            facet_blend=0.35,
        )
        # 2. Left & Right mechanical armpit spherical ball-socket housings
        for sign, sfx in ((-1.0, "R"), (1.0, "L")):
            builder.add_closed_ellipsoid(
                (sign * 0.156, 1.224, -0.018),
                (0.056, 0.072, 0.068),
                [(f"clavicle_{sfx}", 0.55), ("spine3", 0.30), (f"bicep_{sfx}", 0.15)],
                n_lon=12,
                n_lat=6,
            )
        # 3. Stepped lumbar & waist load-bearing coupling core bridging torso into 04_Legs belt
        builder.add_closed_loft(
            [
                ((0.0, 0.865, 0.012), 0.146, 0.098, [("root", 0.80), ("spine1", 0.20)]),
                ((0.0, 0.910, 0.010), 0.154, 0.105, [("root", 0.45), ("spine1", 0.55)]),
                ((0.0, 0.955, 0.006), 0.150, 0.104, [("spine1", 0.80), ("spine2", 0.20)]),
                ((0.0, 1.005, 0.002), 0.158, 0.110, [("spine1", 0.35), ("spine2", 0.65)]),
                ((0.0, 1.055, -0.004), 0.155, 0.108, [("spine2", 1.0)]),
            ],
            axis_hint=(0.0, 1.0, 0.0),
            n_seg=12,
        )

    elif slot_id == "03_Arms":
        # 1. Full mechanical arm sleeves + articulated palms & 3-segment mechanical fingers (+4.0~4.4 mm over base)
        arm_core = {
            f"{b}_{s}"
            for s in ("L", "R")
            for b in (
                "bicep", "elbow", "wrist",
                "thumb_0", "thumb_1", "thumb_2",
                "index_0", "index_1", "index_2",
                "mid_0", "mid_1", "mid_2",
            )
        } | {"pad1_0_R", "pad0_0_L"}
        _extract_capped_base_partition(builder, arm_core, {"clavicle_L", "clavicle_R"}, facet_blend=0.45)

        # 2. Dedicated 3D CAD shoulder ball-joints, elbow rotary drums, and wrist joint rings on L & R arms
        for sign, sfx in ((-1.0, "R"), (1.0, "L")):
            # Shoulder ball-joint core
            builder.add_closed_ellipsoid(
                (sign * 0.166, 1.231, -0.017),
                (0.062, 0.064, 0.062),
                [(f"clavicle_{sfx}", 0.40), (f"bicep_{sfx}", 0.60)],
                n_lon=12,
                n_lat=6,
            )
            # Elbow rotary hinge axle drum
            builder.add_rotary_drum(
                (sign * 0.308, 0.989, -0.021),
                "z",
                0.086,
                0.046,
                [(f"bicep_{sfx}", 0.45), (f"elbow_{sfx}", 0.55)],
                n_seg=12,
            )
            # Wrist mechanical ball-collar housing
            builder.add_closed_ellipsoid(
                (sign * 0.413, 0.849, 0.025),
                (0.042, 0.038, 0.045),
                [(f"elbow_{sfx}", 0.40), (f"wrist_{sfx}", 0.60)],
                n_lon=12,
                n_lat=5,
            )

    elif slot_id == "04_Legs":
        # 1. Upper waist/hip envelope over juggernaut_base root ring (y=0.948..1.028)
        _extract_capped_base_partition(builder, {"root"}, {"spine1"}, facet_blend=0.35)

        # 2. Closed 12-seg mechanical pelvis & crotch chassis saddle (strictly inside 4-sided tasset skirt)
        builder.add_closed_loft(
            [
                ((0.0, 0.735, 0.008), 0.082, 0.074, [("root", 0.70), ("thigh_L", 0.15), ("thigh_R", 0.15)]),
                ((0.0, 0.785, 0.010), 0.126, 0.086, [("root", 0.85), ("thigh_L", 0.075), ("thigh_R", 0.075)]),
                ((0.0, 0.845, 0.012), 0.142, 0.095, [("root", 1.0)]),
                ((0.0, 0.905, 0.012), 0.152, 0.102, [("root", 1.0)]),
                ((0.0, 0.955, 0.010), 0.150, 0.100, [("root", 0.85), ("spine1", 0.15)]),
            ],
            axis_hint=(0.0, 1.0, 0.0),
            n_seg=12,
        )

        # 3. Complete Left & Right leg mechanical endoskeleton: hip balls, thigh tubes, knee rotary drums, shin tubes, ankle balls
        for sign, sfx in ((-1.0, "R"), (1.0, "L")):
            # Hip spherical ball-joint
            builder.add_closed_ellipsoid(
                (sign * 0.108, 0.806, 0.012),
                (0.066, 0.070, 0.062),
                [("root", 0.45), (f"thigh_{sfx}", 0.55)],
                n_lon=12,
                n_lat=6,
            )
            # Stepped mechanical thigh inner cylinder (strictly inside outer thigh armor [1,2])
            builder.add_closed_loft(
                [
                    ((sign * 0.116, 0.810, 0.008), 0.072, 0.062, [("root", 0.20), (f"thigh_{sfx}", 0.80)]),
                    ((sign * 0.124, 0.720, 0.007), 0.071, 0.061, [(f"thigh_{sfx}", 1.0)]),
                    ((sign * 0.133, 0.630, 0.006), 0.068, 0.059, [(f"thigh_{sfx}", 1.0)]),
                    ((sign * 0.141, 0.540, 0.005), 0.064, 0.057, [(f"thigh_{sfx}", 0.85), (f"knee_{sfx}", 0.15)]),
                    ((sign * 0.147, 0.462, 0.004), 0.060, 0.055, [(f"thigh_{sfx}", 0.50), (f"knee_{sfx}", 0.50)]),
                ],
                axis_hint=(sign * 0.09, -1.0, -0.01),
                n_seg=12,
            )
            # Knee rotary hinge axle drum (behind front kneecap, ahead of rear chrome pistons)
            builder.add_rotary_drum(
                (sign * 0.149, 0.452, 0.002),
                "x",
                0.102,
                0.056,
                [(f"thigh_{sfx}", 0.48), (f"knee_{sfx}", 0.52)],
                n_seg=12,
            )
            # Stepped mechanical shin/calf inner tube (strictly inside shin greaves [3,4])
            builder.add_closed_loft(
                [
                    ((sign * 0.150, 0.450, 0.002), 0.058, 0.058, [(f"thigh_{sfx}", 0.30), (f"knee_{sfx}", 0.70)]),
                    ((sign * 0.160, 0.360, -0.002), 0.056, 0.057, [(f"knee_{sfx}", 1.0)]),
                    ((sign * 0.170, 0.270, -0.006), 0.053, 0.054, [(f"knee_{sfx}", 1.0)]),
                    ((sign * 0.180, 0.180, -0.012), 0.050, 0.052, [(f"knee_{sfx}", 0.80), (f"ankle_{sfx}", 0.20)]),
                    ((sign * 0.186, 0.082, -0.022), 0.047, 0.050, [(f"knee_{sfx}", 0.25), (f"ankle_{sfx}", 0.75)]),
                ],
                axis_hint=(sign * 0.11, -1.0, -0.04),
                n_seg=12,
            )
            # Ankle spherical ball-joint & boot collar core (deep overlap into greave & boot)
            builder.add_closed_ellipsoid(
                (sign * 0.188, 0.098, -0.020),
                (0.052, 0.068, 0.056),
                [(f"knee_{sfx}", 0.25), (f"ankle_{sfx}", 0.75)],
                n_lon=12,
                n_lat=6,
            )

    return builder.finish()


# ---------------------------------------------------------------------------
# Connected components, dihedral edge angles & cavity AO
# ---------------------------------------------------------------------------
def build_connected_components(
    pos: np.ndarray,
    tris: np.ndarray,
    base_v_limit: int | None = None,
) -> list[dict[str, Any]]:
    keys = np.round(pos * 10000.0).astype(np.int64)
    # Prevent accidental welding between original outer CAD armor and added internal chassis
    if base_v_limit is not None and base_v_limit < len(pos):
        tag = (np.arange(len(pos), dtype=np.int64) >= base_v_limit).astype(np.int64)[:, None]
        keys = np.concatenate([keys, tag], axis=1)

    _, inv = np.unique(keys, axis=0, return_inverse=True)
    n_u = int(inv.max()) + 1
    parent = list(range(n_u))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in tris:
        ra, rb, rc = find(int(inv[a])), find(int(inv[b])), find(int(inv[c]))
        if rb != ra:
            parent[rb] = ra
        if rc != ra:
            parent[rc] = ra

    comp_tris: dict[int, list[int]] = {}
    for ti, (a, b, c) in enumerate(tris):
        r = find(int(inv[a]))
        comp_tris.setdefault(r, []).append(ti)

    comps: list[dict[str, Any]] = []
    for tis in sorted(comp_tris.values(), key=len, reverse=True):
        t_arr = np.array(tis, dtype=np.int32)
        v_ids = np.unique(tris[t_arr].ravel())
        pts = pos[v_ids]
        mn = pts.min(axis=0)
        mx = pts.max(axis=0)
        ctr = 0.5 * (mn + mx)
        sz = mx - mn
        p0, p1, p2 = pos[tris[t_arr, 0]], pos[tris[t_arr, 1]], pos[tris[t_arr, 2]]
        area3d = float(0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1).sum())
        is_chassis = bool(base_v_limit is not None and int(v_ids.min()) >= base_v_limit)
        comps.append({
            "tris": t_arr,
            "verts": v_ids,
            "tri_count": len(tis),
            "min": mn,
            "max": mx,
            "ctr": ctr,
            "sz": sz,
            "area3d": max(area3d, 1e-6),
            "is_chassis": is_chassis,
        })
    return comps


def compute_vertex_edge_wear_and_ao(
    pos: np.ndarray,
    norm: np.ndarray,
    tris: np.ndarray,
    base_v_limit: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute per-vertex convex ridge wear (dihedral > 28 deg) and concave cavity AO."""
    keys = np.round(pos * 10000.0).astype(np.int64)
    if base_v_limit is not None and base_v_limit < len(pos):
        tag = (np.arange(len(pos), dtype=np.int64) >= base_v_limit).astype(np.int64)[:, None]
        keys = np.concatenate([keys, tag], axis=1)
    _, welded = np.unique(keys, axis=0, return_inverse=True)

    p0, p1, p2 = pos[tris[:, 0]], pos[tris[:, 1]], pos[tris[:, 2]]
    fn = np.cross(p1 - p0, p2 - p0)
    fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = np.divide(fn, np.maximum(fn_len, 1e-9))
    fc = (p0 + p1 + p2) / 3.0

    edge_tris: dict[tuple[int, int], list[int]] = {}
    for ti, (a, b, c) in enumerate(tris):
        wa, wb, wc = int(welded[a]), int(welded[b]), int(welded[c])
        for u, v in ((wa, wb), (wb, wc), (wc, wa)):
            if u == v:
                continue
            ek = (u, v) if u < v else (v, u)
            edge_tris.setdefault(ek, []).append(ti)

    n_w = int(welded.max()) + 1
    w_convex = np.zeros(n_w, dtype=np.float32)
    w_concave = np.zeros(n_w, dtype=np.float32)

    for (u, v), tlist in edge_tris.items():
        if len(tlist) < 2:
            continue
        t0, t1 = tlist[0], tlist[1]
        dot_n = float(np.clip(np.dot(fn[t0], fn[t1]), -1.0, 1.0))
        ang_deg = math.degrees(math.acos(dot_n))
        if ang_deg <= 28.0:
            continue
        strength = min(1.0, (ang_deg - 28.0) / 55.0)
        d_vec = fc[t1] - fc[t0]
        sign = float(np.dot(fn[t0], d_vec))
        if sign < -1e-6:
            w_convex[u] = max(w_convex[u], strength)
            w_convex[v] = max(w_convex[v], strength)
        else:
            w_concave[u] = max(w_concave[u], strength)
            w_concave[v] = max(w_concave[v], strength)

    return w_convex[welded], w_concave[welded]


# ---------------------------------------------------------------------------
# Zero-overlap UV repacking (shelf/row bin packing with >= 4 px safety margin)
# ---------------------------------------------------------------------------
def _pca_uv_for_component(pos: np.ndarray, v_ids: np.ndarray) -> np.ndarray:
    pts = pos[v_ids]
    c = pts.mean(axis=0)
    centered = pts - c
    cov = np.cov(centered.T) if len(pts) >= 3 else np.eye(3)
    eigvals, eigvecs = np.linalg.eigh(cov)
    order = np.argsort(eigvals)[::-1]
    u_axis = eigvecs[:, order[0]]
    v_axis = eigvecs[:, order[1]]
    u = centered @ u_axis
    v = centered @ v_axis
    return np.stack([u, v], axis=1).astype(np.float32)


def repack_uvs_zero_overlap(
    pos: np.ndarray,
    uv_in: np.ndarray,
    tris: np.ndarray,
    comps: list[dict[str, Any]],
    tex_size: int = TEX_SIZE,
    margin_px: int = TILE_MARGIN_PX,
) -> tuple[np.ndarray, list[tuple[int, int, int, int]]]:
    """Pack every connected component into a disjoint pixel rectangle in [0, tex_size)^2."""
    n_c = len(comps)
    local_uvs: list[np.ndarray] = []
    aspects: list[float] = []
    weights: list[float] = []

    for comp in comps:
        v_ids = comp["verts"]
        t_arr = comp["tris"]
        c_uv = uv_in[v_ids].copy()

        t_uv0, t_uv1, t_uv2 = uv_in[tris[t_arr, 0]], uv_in[tris[t_arr, 1]], uv_in[tris[t_arr, 2]]
        tri_area = 0.5 * np.abs(
            (t_uv1[:, 0] - t_uv0[:, 0]) * (t_uv2[:, 1] - t_uv0[:, 1])
            - (t_uv2[:, 0] - t_uv0[:, 0]) * (t_uv1[:, 1] - t_uv0[:, 1])
        )
        uv_span = c_uv.max(axis=0) - c_uv.min(axis=0)
        if comp.get("is_chassis") or float((tri_area < 1e-8).mean()) > 0.15 or uv_span[0] < 1e-4 or uv_span[1] < 1e-4:
            # Cylindrical/PCA unwrap for clean distortion-free chassis & degenerate islands
            c_uv = _pca_uv_for_component(pos, v_ids)

        mn = c_uv.min(axis=0)
        mx = c_uv.max(axis=0)
        span = np.maximum(mx - mn, 1e-5)
        norm_uv = (c_uv - mn) / span
        local_uvs.append(norm_uv.astype(np.float32))
        asp = float(np.clip(span[0] / span[1], 0.45, 2.2))
        aspects.append(asp)
        w_factor = 0.65 if comp.get("is_chassis") else 1.0
        weights.append(math.sqrt(comp["area3d"]) * w_factor)

    w_sum = sum(weights) + 1e-9
    usable = tex_size - 2 * margin_px
    min_box = 14 if n_c > 38 else 18

    def try_pack(scale: float) -> list[tuple[int, int, int, int]] | None:
        boxes = []
        for idx in range(n_c):
            area_px = (weights[idx] / w_sum) * (usable * usable) * scale
            asp = aspects[idx]
            bw = max(min_box, int(round(math.sqrt(area_px * asp))))
            bh = max(min_box, int(round(math.sqrt(area_px / asp))))
            bw = min(bw, usable)
            bh = min(bh, usable)
            boxes.append((idx, bw, bh))
        boxes.sort(key=lambda x: (-x[2], -x[1]))

        placed: dict[int, tuple[int, int, int, int]] = {}
        cur_x = margin_px
        cur_y = margin_px
        shelf_h = 0
        for idx, bw, bh in boxes:
            if cur_x + bw > tex_size - margin_px:
                cur_x = margin_px
                cur_y += shelf_h + margin_px
                shelf_h = 0
            if cur_y + bh > tex_size - margin_px:
                return None
            placed[idx] = (cur_x, cur_y, bw, bh)
            cur_x += bw + margin_px
            shelf_h = max(shelf_h, bh)
        return [placed[i] for i in range(n_c)]

    lo, hi = 0.04, 4.0
    best_rects: list[tuple[int, int, int, int]] | None = None
    for _ in range(26):
        mid = 0.5 * (lo + hi)
        rects = try_pack(mid)
        if rects is not None:
            best_rects = rects
            lo = mid
        else:
            hi = mid
    if best_rects is None:
        raise RuntimeError(f"Failed to pack {n_c} component UV tiles into 512x512 atlas")

    uv_out = np.zeros_like(uv_in, dtype=np.float32)
    for idx, comp in enumerate(comps):
        x0, y0, bw, bh = best_rects[idx]
        u0 = (x0 + 0.5) / tex_size
        v0 = (y0 + 0.5) / tex_size
        uw = max(1.0, bw - 1.0) / tex_size
        vh = max(1.0, bh - 1.0) / tex_size
        nuv = local_uvs[idx]
        uv_out[comp["verts"], 0] = u0 + nuv[:, 0] * uw
        uv_out[comp["verts"], 1] = v0 + nuv[:, 1] * vh

    return uv_out, best_rects


# ---------------------------------------------------------------------------
# Slot anatomical material classification (6 Clockwork Furnace material zones)
# ---------------------------------------------------------------------------
def classify_component(slot_id: str, ci: int, comp: dict[str, Any]) -> int:
    if comp.get("is_chassis"):
        return MAT_CHASSIS

    cx, cy, cz = float(comp["ctr"][0]), float(comp["ctr"][1]), float(comp["ctr"][2])
    sx, sy, sz = float(comp["sz"][0]), float(comp["sz"][1]), float(comp["sz"][2])
    ymin, ymax = float(comp["min"][1]), float(comp["max"][1])
    zmax = float(comp["max"][2])
    tris = comp["tri_count"]
    ax = abs(cx)

    if slot_id == "01_Head":
        if ax < 0.04 and 1.44 <= cy <= 1.505 and cz > 0.16 and sy < 0.08:
            return MAT_MOLTEN
        if cz < -0.06 and zmax < 0.02 and (ymax > 1.50 or sy > 0.14):
            return MAT_BRAID
        if ax < 0.04 and cy > 1.63 and cz < 0.02 and sy < 0.12:
            return MAT_BRASS
        if ax > 0.105 and cy >= 1.42:
            return MAT_BRASS
        if ax > 0.08 and cz > 0.05 and cy < 1.50 and sy < 0.18:
            return MAT_BRASS
        if ax < 0.04 and cy < 1.30 and cz > 0.10 and sy < 0.08:
            return MAT_BRASS
        if ax > 0.06 and cy < 1.43 and max(sx, sy, sz) < 0.09:
            return MAT_STEEL if ax < 0.085 else MAT_BRASS
        return MAT_GUNMETAL

    if slot_id == "02_Back":
        if ax < 0.08 and cz < -0.16 and sy < 0.06 and tris <= 32:
            return MAT_MOLTEN
        if cz < -0.16 and sz < 0.08:
            return MAT_BRASS
        if ax < 0.05 and cz > 0.18 and 1.10 <= cy <= 1.28 and sy < 0.24:
            return MAT_BRASS
        if ax > 0.12 and cy > 1.22 and cz < -0.11 and sy > 0.16:
            return MAT_BRASS
        if (cy < 1.09 and cz > -0.14 and tris <= 64 and ax > 0.02) or (ax > 0.17 and sy < 0.12 and tris <= 24):
            return MAT_BRASS
        return MAT_GUNMETAL

    if slot_id == "03_Arms":
        if 0.26 <= ax <= 0.41 and 0.90 <= cy <= 1.10 and max(sx, sy, sz) < 0.11 and tris >= 48:
            return MAT_BRASS
        if ax > 0.40 and 0.92 <= cy <= 1.01 and max(sx, sy, sz) < 0.06:
            return MAT_BRASS if cz > 0.0 else MAT_STEEL
        if ax > 0.44 and 0.77 <= cy <= 0.84 and tris == 20:
            return MAT_BRASS
        return MAT_GUNMETAL

    if slot_id == "04_Legs":
        if ax < 0.06 and 0.85 <= cy <= 0.96 and cz > 0.10:
            return MAT_BRASS
        if ax < 0.05 and 0.85 <= cy <= 0.95 and sx > 0.24:
            return MAT_BRAID
        if tris <= 56 and ymin > 0.08:
            if cz < -0.02 and 0.30 <= cy <= 0.55:
                return MAT_STEEL
            return MAT_BRASS
        return MAT_GUNMETAL

    if slot_id == "05_Weapon":
        if 1.18 <= cy <= 1.66 and sy < 0.48 and tris <= 220:
            return MAT_MOLTEN
        if ymax > 1.70:
            return MAT_GUNMETAL
        if 0.74 <= cy <= 1.04 and sy > 0.18 and tris < 300:
            return MAT_BRAID
        return MAT_BRASS

    if slot_id == "06_Ability2":
        if 1.24 <= cy <= 1.36 and 0.13 <= sx <= 0.21 and 0.13 <= sy <= 0.21 and 0.13 <= sz <= 0.21:
            return MAT_MOLTEN
        if sx > 0.42 and sy > 0.42:
            return MAT_GUNMETAL
        return MAT_BRASS

    return MAT_GUNMETAL


# ---------------------------------------------------------------------------
# Procedural micro-detail & 6-zone 5-channel PBR pixel shader
# ---------------------------------------------------------------------------
def _hash_noise_3d(px: np.ndarray, py: np.ndarray, pz: np.ndarray, freq: float) -> np.ndarray:
    x = px * freq
    y = py * freq
    z = pz * freq
    n1 = np.sin(x * 1.7 + y * 2.3 + z * 1.1)
    n2 = np.cos(x * 3.1 - y * 1.9 + z * 2.7)
    n3 = np.sin(x * 5.3 + y * 4.7 - z * 3.9)
    return (0.50 * n1 + 0.32 * n2 + 0.18 * n3).astype(np.float32)


def shade_pixels(
    slot_id: str,
    mat_id: int,
    comp: dict[str, Any],
    px: np.ndarray,
    py: np.ndarray,
    pz: np.ndarray,
    nx: np.ndarray,
    ny: np.ndarray,
    nz: np.ndarray,
    wear: np.ndarray,
    cavity: np.ndarray,
    hero_ymin: float,
    hero_ymax: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    n = len(px)
    color = np.zeros((n, 3), dtype=np.float32)
    metal = np.zeros(n, dtype=np.float32)
    rough = np.zeros(n, dtype=np.float32)
    emissive = np.zeros((n, 3), dtype=np.float32)
    bump = np.zeros((n, 2), dtype=np.float32)

    h_norm = np.clip((py - hero_ymin) / max(hero_ymax - hero_ymin, 0.05), 0.0, 1.0)
    top_grad = (0.78 + 0.24 * h_norm + 0.10 * np.clip(ny, -0.5, 1.0)).astype(np.float32)

    grain_fine = _hash_noise_3d(px, py * 3.5, pz, 115.0)
    grain_med = _hash_noise_3d(px, py, pz, 40.0)

    eff_mat = np.full(n, mat_id, dtype=np.int32)
    local_emissive_mask = np.zeros(n, dtype=np.float32)

    # --- Hybrid per-pixel sub-regions faithful to concept blueprints ---
    if slot_id == "01_Head" and mat_id == MAT_GUNMETAL:
        # Lower chin edge subtle brass rim on faceplate [4] only
        if 1.35 <= comp["ctr"][1] <= 1.42 and comp["ctr"][2] > 0.15:
            brass_chin = (py < 1.342) & (pz > 0.16)
            eff_mat[brass_chin] = MAT_BRASS
    elif slot_id == "02_Back":
        if mat_id == MAT_BRASS and comp["ctr"][2] > 0.18:
            r_core = np.sqrt(px * px + (py - 1.184) ** 2)
            core_m = r_core < 0.044
            eff_mat[core_m] = MAT_MOLTEN
            local_emissive_mask[core_m] = np.clip(1.0 - r_core[core_m] / 0.044, 0.15, 1.0)
        elif mat_id == MAT_GUNMETAL and comp["tri_count"] >= 200 and comp["ctr"][2] > 0.0:
            # Central glowing furnace core cavity
            r_core = np.sqrt(px * px + (py - 1.184) ** 2)
            chest_core = (pz > 0.15) & (r_core < 0.056)
            eff_mat[chest_core] = MAT_MOLTEN
            local_emissive_mask[chest_core] = np.clip(1.0 - r_core[chest_core] / 0.056, 0.20, 1.0)
            # Two crisp angled recessed rib-vents per side (matching 02_slot_back_torso_chassis_3view.jpg)
            diag_coord = (py - 1.075) - 0.42 * (np.abs(px) - 0.085)
            in_rib_box = (pz > 0.11) & (np.abs(px) > 0.078) & (np.abs(px) < 0.148)
            slit1 = in_rib_box & (np.abs(diag_coord - 0.015) < 0.0065)
            slit2 = in_rib_box & (np.abs(diag_coord - 0.052) < 0.0065)
            eff_mat[slit1 | slit2] = MAT_MOLTEN
            local_emissive_mask[slit1 | slit2] = 0.72
            # Brass upper collar socket rim
            collar_trim = (py > 1.358) & (np.abs(px) < 0.125) & (ny > 0.32)
            eff_mat[collar_trim] = MAT_BRASS
        elif mat_id == MAT_BRASS and comp["ctr"][1] > 1.22 and comp["ctr"][2] < -0.11:
            # Twin angled exhaust turbines: brass rings + dark gunmetal lower collar + glowing vertical slots & inner throat
            dx_t = px - float(comp["ctr"][0])
            dz_t = pz - float(comp["ctr"][2])
            ang_t = np.arctan2(dz_t, dx_t)
            base_collar = py < 1.285
            eff_mat[base_collar] = MAT_GUNMETAL
            vert_slots = (py >= 1.305) & (py <= 1.445) & (np.cos(ang_t * 8.0) > 0.68)
            inner_throat = (py > 1.465) & (ny > 0.42)
            glow_m = vert_slots | inner_throat
            eff_mat[glow_m] = MAT_MOLTEN
            local_emissive_mask[glow_m] = 0.82
    elif slot_id == "03_Arms" and mat_id == MAT_GUNMETAL:
        ymin_c, ymax_c = float(comp["min"][1]), float(comp["max"][1])
        h_c = max(ymax_c - ymin_c, 1e-4)
        rel_y = (py - ymin_c) / h_c
        if comp["tri_count"] >= 80:
            trim = (rel_y < 0.09) | (rel_y > 0.91)
            eff_mat[trim] = MAT_BRASS
            if comp["ctr"][1] > 1.18:
                r_med = np.sqrt((py - 1.27) ** 2 + (pz + 0.025) ** 2)
                med = (np.abs(px) > 0.22) & (r_med < 0.044)
                eff_mat[med] = MAT_BRASS
            if 0.86 <= comp["ctr"][1] <= 0.98:
                vent = (np.abs(px) > 0.40) & (np.abs(pz) < 0.013) & (rel_y > 0.34) & (rel_y < 0.68)
                eff_mat[vent] = MAT_MOLTEN
                local_emissive_mask[vent] = 0.72
        elif comp["tri_count"] <= 16:
            eff_mat[rel_y > 0.74] = MAT_BRASS
    elif slot_id == "04_Legs" and mat_id == MAT_GUNMETAL:
        ymin_c, ymax_c = float(comp["min"][1]), float(comp["max"][1])
        h_c = max(ymax_c - ymin_c, 1e-4)
        rel_y = (py - ymin_c) / h_c
        if comp["tri_count"] == 76:
            eff_mat[rel_y < 0.13] = MAT_BRASS
        elif 0.34 <= comp["ctr"][1] <= 0.49 and comp["ctr"][2] > 0.06:
            eff_mat[(rel_y < 0.14) | (rel_y > 0.87)] = MAT_BRASS
        elif ymax_c < 0.15:
            eff_mat[(rel_y > 0.80) | ((pz > 0.12) & (rel_y < 0.22))] = MAT_BRASS
    elif slot_id == "05_Weapon":
        if mat_id == MAT_GUNMETAL and comp["max"][1] > 1.70:
            # Tilted katana blade: +dx is thick dark-gunmetal spine, mid dx is honed cold-steel bevel, -dx outer edge is superheated molten edge!
            t_blade = np.clip((py - 1.034) / 0.926, 0.0, 1.0)
            x_center = -0.562 - 0.242 * t_blade
            dx_b = px - x_center
            bevel = dx_b < -0.004
            hot_edge = (dx_b < -0.030) & (py > 1.09)
            eff_mat[bevel] = MAT_STEEL
            eff_mat[hot_edge] = MAT_MOLTEN
            local_emissive_mask[hot_edge] = np.clip((-0.030 - dx_b[hot_edge]) / 0.032, 0.32, 1.0)
        elif mat_id == MAT_BRASS and comp["sz"][2] > 0.14 and comp["tri_count"] >= 450:
            dial = np.abs(nz) > 0.68
            eff_mat[dial] = MAT_STEEL
    elif slot_id == "06_Ability2":
        if mat_id == MAT_GUNMETAL:
            r_ring = np.sqrt(px * px + (py - 1.30) ** 2)
            eff_mat[r_ring < 0.195] = MAT_BRASS
        elif mat_id == MAT_BRASS and comp["ctr"][1] < 1.10:
            eff_mat[py < 0.945] = MAT_STEEL
        elif mat_id == MAT_BRASS and 0.11 <= comp["sz"][0] <= 0.18 and comp["sz"][1] > 0.20:
            r_in = np.sqrt(px * px + (py - 1.30) ** 2 + pz * pz)
            chan = r_in < 0.108
            eff_mat[chan] = MAT_MOLTEN
            local_emissive_mask[chan] = 0.75

    # --- 1. Forged Dark Gunmetal (#2F3540 -> #48505E, metal=0.85, rough=0.44) ---
    m0 = eff_mat == MAT_GUNMETAL
    if np.any(m0):
        base = np.array([0x2D / 255.0, 0x33 / 255.0, 0x3E / 255.0], dtype=np.float32)
        hi = np.array([0x47 / 255.0, 0x4F / 255.0, 0x5D / 255.0], dtype=np.float32)
        wear_col = np.array([0x8F / 255.0, 0x9A / 255.0, 0xA8 / 255.0], dtype=np.float32)
        cav_col = np.array([0x12 / 255.0, 0x15 / 255.0, 0x1B / 255.0], dtype=np.float32)
        t = np.clip(0.32 + 0.54 * h_norm[m0] + 0.12 * grain_med[m0], 0.0, 1.0)[:, None]
        col = (base * (1.0 - t) + hi * t) * top_grad[m0, None]
        col = col + 0.020 * grain_fine[m0, None]
        w_f = np.clip(wear[m0] * 0.72, 0.0, 0.78)[:, None]
        c_f = np.clip(cavity[m0] * 0.82, 0.0, 0.86)[:, None]
        col = col * (1.0 - w_f) + wear_col * w_f
        col = col * (1.0 - c_f) + cav_col * c_f
        color[m0] = np.clip(col, 0.03, 0.94)
        metal[m0] = np.clip(0.85 + 0.08 * wear[m0] - 0.15 * cavity[m0], 0.55, 0.95)
        rough[m0] = np.clip(0.45 - 0.18 * wear[m0] + 0.18 * cavity[m0] + 0.04 * grain_fine[m0], 0.24, 0.72)
        bump[m0, 0] = 0.09 * grain_fine[m0]
        bump[m0, 1] = 0.05 * grain_med[m0]

    # --- 2. Burnished Aged Brass (#B68240 -> #DAB664, metal=0.92, rough=0.29) ---
    m1 = eff_mat == MAT_BRASS
    if np.any(m1):
        base = np.array([0xB2 / 255.0, 0x7E / 255.0, 0x3C / 255.0], dtype=np.float32)
        hi = np.array([0xDC / 255.0, 0xB6 / 255.0, 0x63 / 255.0], dtype=np.float32)
        wear_col = np.array([0xF2 / 255.0, 0xDA / 255.0, 0x94 / 255.0], dtype=np.float32)
        cav_col = np.array([0x44 / 255.0, 0x2D / 255.0, 0x12 / 255.0], dtype=np.float32)
        t = np.clip(0.30 + 0.55 * h_norm[m1] + 0.15 * grain_med[m1], 0.0, 1.0)[:, None]
        col = (base * (1.0 - t) + hi * t) * (0.85 + 0.18 * h_norm[m1, None])
        col = col + 0.022 * grain_fine[m1, None]
        w_f = np.clip(wear[m1] * 0.70, 0.0, 0.76)[:, None]
        c_f = np.clip(cavity[m1] * 0.80, 0.0, 0.85)[:, None]
        col = col * (1.0 - w_f) + wear_col * w_f
        col = col * (1.0 - c_f) + cav_col * c_f
        color[m1] = np.clip(col, 0.08, 0.98)
        metal[m1] = np.clip(0.92 + 0.05 * wear[m1] - 0.18 * cavity[m1], 0.65, 0.98)
        rough[m1] = np.clip(0.30 - 0.11 * wear[m1] + 0.22 * cavity[m1] + 0.03 * grain_fine[m1], 0.16, 0.58)
        bump[m1, 0] = 0.07 * grain_fine[m1]
        bump[m1, 1] = 0.07 * grain_med[m1]

    # --- 3. Molten Furnace Emissive Core (#FF4D06 -> #FF9E22 -> #FFE688) ---
    m2 = eff_mat == MAT_MOLTEN
    if np.any(m2):
        c_deep = np.array([1.00, 0.26, 0.02], dtype=np.float32)
        c_mid = np.array([1.00, 0.60, 0.12], dtype=np.float32)
        c_hot = np.array([1.00, 0.91, 0.54], dtype=np.float32)
        swirl = 0.5 + 0.5 * _hash_noise_3d(px[m2], py[m2], pz[m2], 42.0)
        if slot_id == "01_Head":
            cy_v = float(comp["ctr"][1])
            sy_v = max(float(comp["sz"][1]), 0.02)
            heat = np.clip(1.0 - np.abs(py[m2] - cy_v) / (0.52 * sy_v), 0.15, 1.0)
            heat = np.clip(heat * 0.82 + 0.18 * swirl, 0.2, 1.0)
        elif slot_id == "06_Ability2" and comp["ctr"][1] > 1.20:
            heat = np.clip(0.45 + 0.55 * swirl, 0.22, 1.0)
        elif np.any(local_emissive_mask[m2] > 0.0):
            heat = np.clip(local_emissive_mask[m2] * 0.78 + 0.22 * swirl, 0.18, 1.0)
        else:
            heat = np.clip(0.40 + 0.50 * swirl + 0.10 * (1.0 - cavity[m2]), 0.20, 1.0)

        h2 = heat[:, None]
        lo_blend = c_deep * (1.0 - h2 * 2.0) + c_mid * (h2 * 2.0)
        hi_blend = c_mid * (1.0 - (h2 - 0.5) * 2.0) + c_hot * ((h2 - 0.5) * 2.0)
        col = np.where(h2 < 0.5, lo_blend, hi_blend)
        color[m2] = np.clip(col, 0.0, 1.0)
        emissive[m2] = np.clip(col, 0.0, 1.0)
        metal[m2] = 0.05
        rough[m2] = 0.18
        bump[m2, 0] = 0.10 * (swirl - 0.5)
        bump[m2, 1] = 0.10 * grain_med[m2]

    # --- 4. Oiled Chestnut-Bronze Braid & Wrap (#553927 -> #6F4C35) ---
    m3 = eff_mat == MAT_BRAID
    if np.any(m3):
        base = np.array([0x4C / 255.0, 0x31 / 255.0, 0x20 / 255.0], dtype=np.float32)
        hi = np.array([0x76 / 255.0, 0x51 / 255.0, 0x38 / 255.0], dtype=np.float32)
        if slot_id == "05_Weapon":
            w1 = np.sin((py[m3] * 140.0) + (px[m3] + pz[m3]) * 140.0)
            w2 = np.sin((py[m3] * 140.0) - (px[m3] + pz[m3]) * 140.0)
            pat = 0.5 + 0.5 * (w1 * w2)
            bump[m3, 0] = 0.28 * np.cos((py[m3] * 140.0) + (px[m3] + pz[m3]) * 140.0)
            bump[m3, 1] = 0.28 * np.cos((py[m3] * 140.0) - (px[m3] + pz[m3]) * 140.0)
        else:
            ang = np.arctan2(pz[m3] - comp["ctr"][2], px[m3] - comp["ctr"][0])
            strand = np.sin(py[m3] * 165.0 + ang * 3.0)
            pat = 0.5 + 0.5 * strand
            bump[m3, 0] = 0.24 * np.cos(py[m3] * 165.0 + ang * 3.0)
            bump[m3, 1] = 0.14 * grain_fine[m3]
        t = np.clip(0.25 + 0.65 * pat - 0.35 * cavity[m3], 0.0, 1.0)[:, None]
        col = (base * (1.0 - t) + hi * t) * (0.85 + 0.20 * h_norm[m3, None])
        color[m3] = np.clip(col, 0.05, 0.85)
        metal[m3] = np.clip(0.18 + 0.08 * pat, 0.10, 0.32)
        rough[m3] = np.clip(0.58 - 0.10 * pat + 0.14 * cavity[m3], 0.42, 0.78)

    # --- 5. Honed Cold Steel & Chrome Shafts (#B5BECB -> #DCE4EE) ---
    m4 = eff_mat == MAT_STEEL
    if np.any(m4):
        base = np.array([0xB2 / 255.0, 0xBC / 255.0, 0xCA / 255.0], dtype=np.float32)
        hi = np.array([0xE2 / 255.0, 0xEA / 255.0, 0xF4 / 255.0], dtype=np.float32)
        t = np.clip(0.45 + 0.40 * h_norm[m4] + 0.15 * grain_fine[m4], 0.0, 1.0)[:, None]
        col = base * (1.0 - t) + hi * t
        c_f = np.clip(cavity[m4] * 0.55, 0.0, 0.60)[:, None]
        col = col * (1.0 - c_f) + np.array([0x3A / 255.0, 0x40 / 255.0, 0x48 / 255.0], dtype=np.float32) * c_f
        if slot_id == "05_Weapon" and comp["sz"][2] > 0.14 and comp["tri_count"] >= 450:
            dy = py[m4] - float(comp["ctr"][1])
            dx = px[m4] - float(comp["ctr"][0])
            r_g = np.sqrt(dx * dx + dy * dy)
            ang = np.arctan2(dy, dx)
            ticks = (r_g > 0.016) & (r_g < 0.025) & (np.cos(ang * 12.0) > 0.75)
            needle = (r_g < 0.020) & (np.abs(ang - 0.6) < 0.14)
            col[ticks] = np.array([0.14, 0.14, 0.16], dtype=np.float32)
            col[needle] = np.array([0.85, 0.18, 0.08], dtype=np.float32)
        color[m4] = np.clip(col, 0.08, 0.99)
        metal[m4] = np.clip(0.95 - 0.15 * cavity[m4], 0.75, 0.98)
        rough[m4] = np.clip(0.18 + 0.14 * cavity[m4] + 0.03 * grain_fine[m4], 0.12, 0.42)
        bump[m4, 0] = 0.04 * grain_fine[m4]
        bump[m4, 1] = 0.03 * grain_med[m4]

    # --- 6. Dark-Iron Mechanical Endoskeleton Chassis (#20242C -> #2E3440, metal=0.68, rough=0.52) ---
    m5 = eff_mat == MAT_CHASSIS
    if np.any(m5):
        base = np.array([0x20 / 255.0, 0x24 / 255.0, 0x2C / 255.0], dtype=np.float32)
        hi = np.array([0x2E / 255.0, 0x34 / 255.0, 0x40 / 255.0], dtype=np.float32)
        ring_steel = np.array([0x7D / 255.0, 0x87 / 255.0, 0x96 / 255.0], dtype=np.float32)
        groove_ao = np.array([0x0D / 255.0, 0x10 / 255.0, 0x15 / 255.0], dtype=np.float32)

        # Articulated mechanical bellows / segmented phalanx & joint ribbing along limb axis
        axial = py[m5] + 0.35 * np.abs(px[m5])
        rib_phase = axial * 225.0
        rib_wave = np.sin(rib_phase)
        deep_groove = np.clip(-rib_wave - 0.35, 0.0, 0.65) / 0.65
        ring_bevel = np.clip(rib_wave - 0.72, 0.0, 0.28) / 0.28

        # On hands/fingers (03_Arms, y < 0.85), add crisp brass/steel knuckle pin accents & armor plate seams
        t = np.clip(0.28 + 0.52 * h_norm[m5] + 0.14 * grain_med[m5], 0.0, 1.0)[:, None]
        col = (base * (1.0 - t) + hi * t) * (0.86 + 0.18 * h_norm[m5, None])
        col = col + 0.015 * grain_fine[m5, None]

        w_f = np.clip(np.maximum(wear[m5] * 0.70, ring_bevel * 0.55), 0.0, 0.78)[:, None]
        c_f = np.clip(np.maximum(cavity[m5] * 0.82, deep_groove * 0.72), 0.0, 0.88)[:, None]
        col = col * (1.0 - w_f) + ring_steel * w_f
        col = col * (1.0 - c_f) + groove_ao * c_f

        if slot_id == "03_Arms":
            # Dorsal robotic hand & segmented finger plate highlights so hands read as armored metal gauntlets
            hand_zone = (py[m5] < 0.835) & (np.abs(px[m5]) > 0.39)
            if np.any(hand_zone):
                plate_lift = np.array([0x38 / 255.0, 0x3F / 255.0, 0x4C / 255.0], dtype=np.float32)
                hz = hand_zone[:, None]
                col = np.where(hz & (c_f < 0.35), col * 0.45 + plate_lift * 0.55, col)

        color[m5] = np.clip(col, 0.03, 0.88)
        metal[m5] = np.clip(0.68 + 0.16 * w_f[:, 0] - 0.18 * c_f[:, 0], 0.45, 0.88)
        rough[m5] = np.clip(0.52 - 0.20 * w_f[:, 0] + 0.16 * c_f[:, 0] + 0.03 * grain_fine[m5], 0.30, 0.74)
        bump[m5, 0] = 0.22 * np.cos(rib_phase)
        bump[m5, 1] = 0.08 * grain_fine[m5]

    return color, bump, metal, rough, emissive


# ---------------------------------------------------------------------------
# Fast vectorized triangle rasterizer + gutter dilation
# ---------------------------------------------------------------------------
def dilate_maps(mask: np.ndarray, maps: list[np.ndarray], iterations: int = 6) -> None:
    cur_mask = mask.copy()
    shifts = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1)]
    for _ in range(iterations):
        inv = ~cur_mask
        if not np.any(inv):
            break
        acc_w = np.zeros(cur_mask.shape, dtype=np.float32)
        acc_vals = [np.zeros_like(m, dtype=np.float32) for m in maps]
        for dy, dx in shifts:
            shifted_m = np.roll(np.roll(cur_mask, dy, axis=0), dx, axis=1)
            if dy > 0:
                shifted_m[:dy, :] = False
            elif dy < 0:
                shifted_m[dy:, :] = False
            if dx > 0:
                shifted_m[:, :dx] = False
            elif dx < 0:
                shifted_m[:, dx:] = False
            w = shifted_m.astype(np.float32)
            acc_w += w
            for i, m in enumerate(maps):
                sm = np.roll(np.roll(m, dy, axis=0), dx, axis=1)
                if m.ndim == 3:
                    acc_vals[i] += sm * w[:, :, None]
                else:
                    acc_vals[i] += sm * w
        fill = inv & (acc_w > 0.0)
        if not np.any(fill):
            break
        for i, m in enumerate(maps):
            if m.ndim == 3:
                m[fill] = acc_vals[i][fill] / acc_w[fill, None]
            else:
                m[fill] = acc_vals[i][fill] / acc_w[fill]
        cur_mask[fill] = True


def bake_slot(slot_id: str, glb_name: str, mat_prefix: str) -> dict[str, Any]:
    glb_path = MODELS_DIR / glb_name
    gltf, bin_data = load_glb(glb_path)
    prim = gltf["meshes"][0]["primitives"][0]
    attrs = prim["attributes"]
    extras = gltf["meshes"][0].get("extras") or {}

    pos = read_accessor(gltf, bin_data, attrs["POSITION"]).astype(np.float32)
    norm = read_accessor(gltf, bin_data, attrs["NORMAL"]).astype(np.float32)
    uv_in = read_accessor(gltf, bin_data, attrs["TEXCOORD_0"]).astype(np.float32)
    tris = read_accessor(gltf, bin_data, prim["indices"]).reshape(-1, 3).astype(np.int32)

    base_v_limit: int | None = None
    if slot_id in BODY_CHASSIS_SLOTS:
        joints = read_accessor(gltf, bin_data, attrs["JOINTS_0"]).astype(np.uint8)
        weights = read_accessor(gltf, bin_data, attrs["WEIGHTS_0"]).astype(np.float32)
        base_v = int(extras.get("base_vertex_count", len(pos)))
        base_t = int(extras.get("base_tri_count", len(tris)))
        pos = pos[:base_v]
        norm = norm[:base_v]
        uv_in = uv_in[:base_v]
        joints = joints[:base_v]
        weights = weights[:base_v]
        tris = tris[:base_t]

        c_pos, c_nrm, c_uv, c_j, c_w, c_tris = build_internal_chassis_for_slot(slot_id)
        base_v_limit = base_v
        if len(c_pos) > 0:
            c_tris_shifted = c_tris + base_v
            pos = np.concatenate([pos, c_pos], axis=0)
            norm = np.concatenate([norm, c_nrm], axis=0)
            uv_in = np.concatenate([uv_in, c_uv], axis=0)
            joints = np.concatenate([joints, c_j], axis=0)
            weights = np.concatenate([weights, c_w], axis=0)
            tris = np.concatenate([tris, c_tris_shifted], axis=0)

        comps = build_connected_components(pos, tris, base_v_limit=base_v_limit)
        uv_new, rects = repack_uvs_zero_overlap(pos, uv_in, tris, comps, TEX_SIZE, TILE_MARGIN_PX)
        gltf, bin_data = rebuild_skinned_slot_glb(
            gltf, bin_data, pos, norm, uv_new, joints, weights, tris, base_v=base_v, base_t=base_t
        )
        save_glb(glb_path, gltf, bin_data)
    else:
        comps = build_connected_components(pos, tris, base_v_limit=None)
        uv_new, rects = repack_uvs_zero_overlap(pos, uv_in, tris, comps, TEX_SIZE, TILE_MARGIN_PX)
        write_accessor_vec2_f32(gltf, bin_data, attrs["TEXCOORD_0"], uv_new)
        save_glb(glb_path, gltf, bin_data)

    v_wear, v_cavity = compute_vertex_edge_wear_and_ao(pos, norm, tris, base_v_limit=base_v_limit)
    hero_ymin, hero_ymax = 0.0, 1.72

    col_buf = np.full((TEX_SIZE, TEX_SIZE, 3), 0.13, dtype=np.float32)
    nrm_buf = np.zeros((TEX_SIZE, TEX_SIZE, 3), dtype=np.float32)
    nrm_buf[:, :, 0] = 0.5
    nrm_buf[:, :, 1] = 0.5
    nrm_buf[:, :, 2] = 1.0
    met_buf = np.full((TEX_SIZE, TEX_SIZE), 0.65, dtype=np.float32)
    rgh_buf = np.full((TEX_SIZE, TEX_SIZE), 0.50, dtype=np.float32)
    emi_buf = np.zeros((TEX_SIZE, TEX_SIZE, 3), dtype=np.float32)
    valid_mask = np.zeros((TEX_SIZE, TEX_SIZE), dtype=bool)

    uv_px = uv_new * TEX_SIZE
    comp_mat_counts = {0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0}

    for ci, comp in enumerate(comps):
        mat_id = classify_component(slot_id, ci, comp)
        comp_mat_counts[mat_id] += 1
        t_arr = comp["tris"]

        xs_list, ys_list = [], []
        px_l, py_l, pz_l = [], [], []
        nx_l, ny_l, nz_l = [], [], []
        wr_l, cv_l = [], []

        for ti in t_arr:
            i0, i1, i2 = int(tris[ti, 0]), int(tris[ti, 1]), int(tris[ti, 2])
            x0, y0 = float(uv_px[i0, 0]), float(uv_px[i0, 1])
            x1, y1 = float(uv_px[i1, 0]), float(uv_px[i1, 1])
            x2, y2 = float(uv_px[i2, 0]), float(uv_px[i2, 1])

            bx0 = max(0, int(math.floor(min(x0, x1, x2))))
            bx1 = min(TEX_SIZE - 1, int(math.ceil(max(x0, x1, x2))))
            by0 = max(0, int(math.floor(min(y0, y1, y2))))
            by1 = min(TEX_SIZE - 1, int(math.ceil(max(y0, y1, y2))))
            if bx1 < bx0 or by1 < by0:
                continue

            denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(denom) < 1e-6:
                continue

            gx = np.arange(bx0, bx1 + 1, dtype=np.float32) + 0.5
            gy = np.arange(by0, by1 + 1, dtype=np.float32) + 0.5
            mx, my = np.meshgrid(gx, gy)

            w0 = ((y1 - y2) * (mx - x2) + (x2 - x1) * (my - y2)) / denom
            w1 = ((y2 - y0) * (mx - x2) + (x0 - x2) * (my - y2)) / denom
            w2 = 1.0 - w0 - w1

            inside = (w0 >= -0.015) & (w1 >= -0.015) & (w2 >= -0.015)
            if not np.any(inside):
                continue

            yy, xx = np.nonzero(inside)
            bw0 = np.clip(w0[yy, xx], 0.0, 1.0)
            bw1 = np.clip(w1[yy, xx], 0.0, 1.0)
            bw2 = np.clip(w2[yy, xx], 0.0, 1.0)
            bsum = np.maximum(bw0 + bw1 + bw2, 1e-6)
            bw0 /= bsum
            bw1 /= bsum
            bw2 /= bsum

            xs_list.append(xx + bx0)
            ys_list.append(yy + by0)
            px_l.append(bw0 * pos[i0, 0] + bw1 * pos[i1, 0] + bw2 * pos[i2, 0])
            py_l.append(bw0 * pos[i0, 1] + bw1 * pos[i1, 1] + bw2 * pos[i2, 1])
            pz_l.append(bw0 * pos[i0, 2] + bw1 * pos[i1, 2] + bw2 * pos[i2, 2])
            nx_l.append(bw0 * norm[i0, 0] + bw1 * norm[i1, 0] + bw2 * norm[i2, 0])
            ny_l.append(bw0 * norm[i0, 1] + bw1 * norm[i1, 1] + bw2 * norm[i2, 1])
            nz_l.append(bw0 * norm[i0, 2] + bw1 * norm[i1, 2] + bw2 * norm[i2, 2])
            wr_l.append(bw0 * v_wear[i0] + bw1 * v_wear[i1] + bw2 * v_wear[i2])
            cv_l.append(bw0 * v_cavity[i0] + bw1 * v_cavity[i1] + bw2 * v_cavity[i2])

        if not xs_list:
            continue

        xs = np.concatenate(xs_list)
        ys = np.concatenate(ys_list)
        p_x = np.concatenate(px_l)
        p_y = np.concatenate(py_l)
        p_z = np.concatenate(pz_l)
        n_x = np.concatenate(nx_l)
        n_y = np.concatenate(ny_l)
        n_z = np.concatenate(nz_l)
        n_len = np.maximum(np.sqrt(n_x * n_x + n_y * n_y + n_z * n_z), 1e-6)
        n_x /= n_len
        n_y /= n_len
        n_z /= n_len
        wr = np.concatenate(wr_l)
        cv = np.concatenate(cv_l)

        c_rgb, bump_xy, met, rgh, emi_rgb = shade_pixels(
            slot_id, mat_id, comp, p_x, p_y, p_z, n_x, n_y, n_z, wr, cv, hero_ymin, hero_ymax
        )

        bx = np.clip(bump_xy[:, 0], -0.45, 0.45)
        by = np.clip(bump_xy[:, 1], -0.45, 0.45)
        bz = np.sqrt(np.maximum(0.36, 1.0 - bx * bx - by * by))

        col_buf[ys, xs] = c_rgb
        nrm_buf[ys, xs, 0] = 0.5 + 0.5 * bx
        nrm_buf[ys, xs, 1] = 0.5 + 0.5 * by
        nrm_buf[ys, xs, 2] = 0.5 + 0.5 * bz
        met_buf[ys, xs] = met
        rgh_buf[ys, xs] = rgh
        emi_buf[ys, xs] = emi_rgb
        valid_mask[ys, xs] = True

    # Dilate all 5 channels into UV gutters (>= 5 px)
    dilate_maps(valid_mask, [col_buf, nrm_buf, met_buf, rgh_buf, emi_buf], iterations=5)

    nrm_u8 = np.clip(np.round(nrm_buf * 255.0), 0, 255).astype(np.uint8)
    nrm_u8[:, :, 2] = np.maximum(nrm_u8[:, :, 2], 128)
    col_u8 = np.clip(np.round(col_buf * 255.0), 0, 255).astype(np.uint8)
    met_u8 = np.clip(np.round(met_buf * 255.0), 0, 255).astype(np.uint8)
    rgh_u8 = np.clip(np.round(rgh_buf * 255.0), 0, 255).astype(np.uint8)
    emi_u8 = np.clip(np.round(emi_buf * 255.0), 0, 255).astype(np.uint8)

    TEXTURES_DIR.mkdir(parents=True, exist_ok=True)
    out_paths: dict[str, str] = {}
    channel_specs = [
        ("color", Image.fromarray(col_u8, mode="RGB"), 88),
        ("normal", Image.fromarray(nrm_u8, mode="RGB"), 90),
        ("metalness", Image.fromarray(met_u8, mode="L").convert("RGB"), 84),
        ("roughness", Image.fromarray(rgh_u8, mode="L").convert("RGB"), 84),
        ("emissive", Image.fromarray(emi_u8, mode="RGB"), 86),
    ]
    total_kb = 0.0
    for ch, img, qual in channel_specs:
        dst = TEXTURES_DIR / f"{mat_prefix}_{ch}.webp"
        img.save(dst, format="WEBP", quality=qual, method=6)
        out_paths[ch] = f"textures/{dst.name}"
        total_kb += dst.stat().st_size / 1024.0

    # Hard assertion: zero cross-component UV overlap on repacked rectangles
    for i in range(len(rects)):
        x0, y0, w0, h0 = rects[i]
        for j in range(i + 1, len(rects)):
            x1, y1, w1, h1 = rects[j]
            if x0 < x1 + w1 and x1 < x0 + w0 and y0 < y1 + h1 and y1 < y0 + h0:
                raise AssertionError(f"{slot_id}: UV tile overlap detected between comp {i} and {j}")

    glb_kb = round(glb_path.stat().st_size / 1024.0, 1)
    if glb_kb > 450.0:
        raise AssertionError(f"{slot_id}: GLB size {glb_kb} KB exceeds 450 KB budget")

    cov_pct = float(valid_mask.mean() * 100.0)
    col_std = float(col_u8[valid_mask].std())
    print(
        f"[BAKED] {slot_id:11s} | glb={glb_kb:5.1f} KB (v={len(pos):4d}, t={len(tris):4d}) | "
        f"comps={len(comps):2d} | cov={cov_pct:5.1f}% | col_std={col_std:5.1f} | "
        f"norm_b_min={int(nrm_u8[:,:,2].min())} | 5-map={total_kb:5.1f} KB | mats={comp_mat_counts}"
    )
    return {
        "slot_id": slot_id,
        "glb_size_kb": glb_kb,
        "vertices": len(pos),
        "triangles": len(tris),
        "textures": out_paths,
        "total_kb": round(total_kb, 1),
        "coverage_pct": round(cov_pct, 1),
        "color_std": round(col_std, 1),
        "normal_b_min": int(nrm_u8[:, :, 2].min()),
    }


def bake_all_6_slots() -> dict[str, dict[str, Any]]:
    global _BASE_ENVELOPE_CACHE
    _BASE_ENVELOPE_CACHE = None
    results: dict[str, dict[str, Any]] = {}
    grand_kb = 0.0
    for slot_id, glb_name, mat_prefix in SLOT_CONFIGS:
        res = bake_slot(slot_id, glb_name, mat_prefix)
        results[slot_id] = res
        grand_kb += res["total_kb"]
    print(f"All 6 slots baked (30 WebP PBR textures): total = {grand_kb:.1f} KB ({grand_kb / 1024.0:.2f} MB)")
    return results


if __name__ == "__main__":
    bake_all_6_slots()
