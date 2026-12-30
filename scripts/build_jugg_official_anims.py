#!/usr/bin/env python3
"""
Retarget and package official Dota 2 Juggernaut animations extracted from
`game/dota/pak01_dir.vpk` (`models/heroes/juggernaut/juggernaut.vmdl_c`) via
Source2Viewer-CLI into a lightweight web-ready 52-bone `.glb` animation pack
plus `site/data/jugg_animations.json` manifest for the public QA workbench.

Usage:
    python3 scripts/build_jugg_official_anims.py \
        --source-glb /path/to/juggernaut_full_official.glb
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import struct
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from sync_workbench_data import (  # noqa: E402
    OFFICIAL_JUGG_52_BONES,
    RIGHT_PALM_BIND_M,
    WEAPON_GRIP_OFFSET_FROM_SWORD1_BIND_M,
)

SITE_DIR = REPO_ROOT / "site"
OUT_GLB = SITE_DIR / "models" / "juggernaut_anims.glb"
OUT_MANIFEST = SITE_DIR / "data" / "jugg_animations.json"
STATUS_JSON = SITE_DIR / "data" / "status.json"
WEAPON_GLB = SITE_DIR / "models" / "05_weapon_lod0.glb"

# Source2Viewer-CLI exports Source 2 inches * 0.0254 (meters), whereas the
# workbench 52-bone base GLB uses Maya cm * 0.01 (1 / 2.54 of Source2Viewer meters).
S2V_TO_WORKBENCH_SCALE = 1.0 / 2.54

# Right-hand palm center (0.5 * (wrist_R + mid_0_R)) in Valve official sword_1 local
# space (workbench meters), measured with 0.0 mm std across idle/run/attack/omni/victory.
OFFICIAL_PALM_IN_SWORD1_LOCAL: tuple[float, float, float] = (-0.1228, -0.0637, -0.0163)
# Clamp per-clip handle-slide drift across ALL frames (including taunt & idle_spin_sword)
# so sword_1 never detaches from the right palm (> 25 mm) or flies off-screen.
MAX_HELD_GRIP_DRIFT_M = 0.015

# Curated core Juggernaut animation set covering all combat, skill, locomotion,
# loadout, and status verification poses.
CORE_ANIM_SPECS: list[dict[str, Any]] = [
    {"id": "idle", "source_clip": "idle", "label": "Idle · 待机", "category": "locomotion", "loop": True},
    {"id": "idle2", "source_clip": "idle2", "label": "Idle Alt · 换势待机", "category": "locomotion", "loop": True},
    {"id": "idle_spin_sword", "source_clip": "idle_spin_sword", "label": "Spin Sword · 耍剑待机", "category": "locomotion", "loop": True},
    {"id": "run", "source_clip": "run_run", "label": "Run · 奔跑", "category": "locomotion", "loop": True},
    {"id": "run_chase", "source_clip": "run_chase", "label": "Run Chase · 追击疾跑", "category": "locomotion", "loop": True},
    {"id": "attack", "source_clip": "attack", "label": "Attack 1 · 普攻一", "category": "combat", "loop": True},
    {"id": "attack2", "source_clip": "attack2", "label": "Attack 2 · 普攻二", "category": "combat", "loop": True},
    {"id": "attack_crit", "source_clip": "attack_crit", "label": "Blade Dance · 暴击", "category": "combat", "loop": True},
    {"id": "blade_fury", "source_clip": "attack_spin", "label": "Blade Fury · 剑刃风暴", "category": "ability", "loop": True},
    {"id": "healing_ward", "source_clip": "Healing_ward", "label": "Healing Ward · 治疗守卫", "category": "ability", "loop": True},
    {"id": "omnislash", "source_clip": "omni", "label": "Omnislash · 无敌斩", "category": "ability", "loop": True},
    {"id": "loadout", "source_clip": "loadout_default", "label": "Loadout · 展示待机", "category": "showcase", "loop": True},
    {"id": "spawn", "source_clip": "spawn01", "label": "Spawn · 登场", "category": "showcase", "loop": True},
    {"id": "victory", "source_clip": "victory", "label": "Victory · 胜利", "category": "showcase", "loop": True},
    {"id": "taunt", "source_clip": "taunt_sharp_blade", "label": "Taunt · 磨剑嘲讽", "category": "showcase", "loop": True},
    {"id": "stun", "source_clip": "stun", "label": "Stun · 眩晕", "category": "status", "loop": True},
    {"id": "death", "source_clip": "death", "label": "Death · 阵亡", "category": "status", "loop": True},
]


def _qnorm(q: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    mag = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
    if mag < 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    return (q[0] / mag, q[1] / mag, q[2] / mag, q[3] / mag)


def _qconj(q: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    return (-q[0], -q[1], -q[2], q[3])


def _qmul(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return _qnorm((
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    ))


def _qrot(q: tuple[float, float, float, float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    qx, qy, qz, qw = q
    vx, vy, vz = v
    tx = 2.0 * (qy * vz - qz * vy)
    ty = 2.0 * (qz * vx - qx * vz)
    tz = 2.0 * (qx * vy - qy * vx)
    return (
        vx + qw * tx + (qy * tz - qz * ty),
        vy + qw * ty + (qz * tx - qx * tz),
        vz + qw * tz + (qx * ty - qy * tx),
    )


def _qslerp(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    u: float,
) -> tuple[float, float, float, float]:
    dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
    if dot < 0.0:
        b = (-b[0], -b[1], -b[2], -b[3])
        dot = -dot
    if dot > 0.9995:
        return _qnorm((
            a[0] + u * (b[0] - a[0]),
            a[1] + u * (b[1] - a[1]),
            a[2] + u * (b[2] - a[2]),
            a[3] + u * (b[3] - a[3]),
        ))
    theta0 = math.acos(max(-1.0, min(1.0, dot)))
    sin0 = math.sin(theta0)
    s0 = math.sin((1.0 - u) * theta0) / sin0
    s1 = math.sin(u * theta0) / sin0
    return _qnorm((
        s0 * a[0] + s1 * b[0],
        s0 * a[1] + s1 * b[1],
        s0 * a[2] + s1 * b[2],
        s0 * a[3] + s1 * b[3],
    ))


def _load_glb(path: Path) -> tuple[dict[str, Any], bytes]:
    data = path.read_bytes()
    magic, version, _ = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2:
        raise ValueError(f"Not a glTF 2.0 binary file: {path}")
    jlen, jtype = struct.unpack_from("<I4s", data, 12)
    if jtype != b"JSON":
        raise ValueError("Missing JSON chunk in GLB")
    gltf = json.loads(data[20 : 20 + jlen].decode("utf-8"))
    boff = 20 + jlen
    blen, btype = struct.unpack_from("<I4s", data, boff)
    if btype != b"BIN\x00":
        raise ValueError("Missing BIN chunk in GLB")
    return gltf, data[boff + 8 : boff + 8 + blen]


def _read_accessor(gltf: dict[str, Any], bin_data: bytes, acc_idx: int) -> list[Any]:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = bv.get("byteStride", 0)
    cnt = acc["count"]
    nc = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[acc["type"]]
    ctype = acc["componentType"]
    fmt_char = {5126: "f", 5123: "H", 5125: "I", 5121: "B"}[ctype]
    elem_size = struct.calcsize(f"<{nc}{fmt_char}")
    if stride and stride != elem_size:
        out = []
        for i in range(cnt):
            vals = struct.unpack_from(f"<{nc}{fmt_char}", bin_data, off + i * stride)
            out.append(vals[0] if nc == 1 else vals)
        return out
    vals = struct.unpack_from(f"<{cnt * nc}{fmt_char}", bin_data, off)
    if nc == 1:
        return list(vals)
    return [vals[i * nc : (i + 1) * nc] for i in range(cnt)]


def _sample_vec3(times: list[float], vals: list[tuple[float, float, float]], t: float) -> tuple[float, float, float]:
    if len(times) == 1 or t <= times[0]:
        return vals[0]
    if t >= times[-1]:
        return vals[-1]
    lo, hi = 0, len(times) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if times[mid] <= t:
            lo = mid
        else:
            hi = mid
    dt_seg = times[hi] - times[lo]
    u = (t - times[lo]) / dt_seg if dt_seg > 1e-9 else 0.0
    a, b = vals[lo], vals[hi]
    return (a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1]), a[2] + u * (b[2] - a[2]))


def _sample_quat(
    times: list[float],
    vals: list[tuple[float, float, float, float]],
    t: float,
) -> tuple[float, float, float, float]:
    if len(times) == 1 or t <= times[0]:
        return _qnorm(vals[0])
    if t >= times[-1]:
        return _qnorm(vals[-1])
    lo, hi = 0, len(times) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if times[mid] <= t:
            lo = mid
        else:
            hi = mid
    dt_seg = times[hi] - times[lo]
    u = (t - times[lo]) / dt_seg if dt_seg > 1e-9 else 0.0
    return _qslerp(_qnorm(vals[lo]), _qnorm(vals[hi]), u)


def _pad4(b: bytes, pad_char: bytes = b"\x00") -> bytes:
    rem = len(b) % 4
    return b if rem == 0 else b + pad_char * (4 - rem)


def _vnorm(v: tuple[float, float, float]) -> tuple[float, float, float]:
    m = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / m, v[1] / m, v[2] / m) if m > 1e-12 else (1.0, 0.0, 0.0)


def _vcross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _mat3_to_quat(
    c0: tuple[float, float, float],
    c1: tuple[float, float, float],
    c2: tuple[float, float, float],
) -> tuple[float, float, float, float]:
    """Convert 3x3 column-orthonormal rotation matrix [c0, c1, c2] to unit quaternion (x,y,z,w)."""
    m00, m10, m20 = c0
    m01, m11, m21 = c1
    m02, m12, m22 = c2
    tr = m00 + m11 + m22
    if tr > 0.0:
        s = 0.5 / math.sqrt(tr + 1.0)
        return _qnorm(((m21 - m12) * s, (m02 - m20) * s, (m10 - m01) * s, 0.25 / s))
    if m00 > m11 and m00 > m22:
        s = 2.0 * math.sqrt(1.0 + m00 - m11 - m22)
        return _qnorm((0.25 * s, (m01 + m10) / s, (m02 + m20) / s, (m21 - m12) / s))
    if m11 > m22:
        s = 2.0 * math.sqrt(1.0 + m11 - m00 - m22)
        return _qnorm(((m01 + m10) / s, 0.25 * s, (m12 + m21) / s, (m02 - m20) / s))
    s = 2.0 * math.sqrt(1.0 + m22 - m00 - m11)
    return _qnorm(((m02 + m20) / s, (m12 + m21) / s, 0.25 * s, (m10 - m01) / s))


def _compute_weapon_bind_basis_quat() -> tuple[float, float, float, float]:
    """Measure 05_weapon_lod0.glb bind-pose (blade_tip, cutting_edge, blade_flat) orthonormal basis."""
    b_tip = _vnorm((-0.2666, 0.9638, 0.0058))
    if WEAPON_GLB.is_file():
        wgltf, wbin = _load_glb(WEAPON_GLB)
        pos_acc = wgltf["meshes"][0]["primitives"][0]["attributes"]["POSITION"]
        pts = _read_accessor(wgltf, wbin, pos_acc)
        if pts:
            tip = max(pts, key=lambda p: p[1])
            b_tip = _vnorm((
                tip[0] - RIGHT_PALM_BIND_M[0],
                tip[1] - RIGHT_PALM_BIND_M[1],
                tip[2] - RIGHT_PALM_BIND_M[2],
            ))
    ref_flat = (0.0, 0.0, 1.0)
    b_edge = _vnorm(_vcross(ref_flat, b_tip))
    if b_edge[0] > 0.0:
        b_edge = (-b_edge[0], -b_edge[1], -b_edge[2])
    b_flat = _vnorm(_vcross(b_tip, b_edge))
    return _mat3_to_quat(b_tip, b_edge, b_flat)


def build_official_anim_pack(source_glb: Path) -> dict[str, Any]:
    weapon_bind_rot_inv = _qconj(_compute_weapon_bind_basis_quat())
    src_gltf, src_bin = _load_glb(source_glb)
    src_nodes = src_gltf["nodes"]
    src_name_to_idx = {n.get("name"): i for i, n in enumerate(src_nodes) if "name" in n}
    src_parent: dict[int, int] = {}
    for i, n in enumerate(src_nodes):
        for c in n.get("children", []):
            src_parent[c] = i

    src_skin_bones = len(src_gltf.get("skins", [{}])[0].get("joints", []))

    # Compute bind pose world transforms for all source nodes (in workbench meters)
    bind_world: dict[int, tuple[tuple[float, float, float], tuple[float, float, float, float]]] = {}

    def eval_bind(i: int) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
        if i in bind_world:
            return bind_world[i]
        n = src_nodes[i]
        t = tuple(float(c) * S2V_TO_WORKBENCH_SCALE for c in n.get("translation", [0.0, 0.0, 0.0]))
        r = _qnorm(tuple(float(c) for c in n.get("rotation", [0.0, 0.0, 0.0, 1.0])))
        if i in src_parent:
            pt, pr = eval_bind(src_parent[i])
            rt = _qrot(pr, t)
            wt = (pt[0] + rt[0], pt[1] + rt[1], pt[2] + rt[2])
            wr = _qmul(pr, r)
        else:
            wt, wr = t, r
        bind_world[i] = (wt, wr)
        return bind_world[i]

    for i in range(len(src_nodes)):
        eval_bind(i)

    # Workbench 52-bone hierarchy (identity bind rotation, world positions in meters)
    wb_bones = OFFICIAL_JUGG_52_BONES
    wb_idx_by_name = {name: i for i, (name, _, _) in enumerate(wb_bones)}
    wb_parent_by_name = {name: parent for name, parent, _ in wb_bones}
    wb_world_bind = {name: (p[0] * 0.01, p[1] * 0.01, p[2] * 0.01) for name, _, p in wb_bones}
    wb_local_bind: dict[str, tuple[float, float, float]] = {}
    for name, parent, _ in wb_bones:
        wx, wy, wz = wb_world_bind[name]
        if parent is not None:
            px, py, pz = wb_world_bind[parent]
            wb_local_bind[name] = (wx - px, wy - py, wz - pz)
        else:
            wb_local_bind[name] = (wx, wy, wz)

    # Build glTF node list for the 52 bones
    children_map: dict[str, list[int]] = {}
    for idx_b, (name, parent, _) in enumerate(wb_bones):
        if parent is not None:
            children_map.setdefault(parent, []).append(idx_b)

    out_nodes: list[dict[str, Any]] = []
    for name, _, _ in wb_bones:
        tx, ty, tz = wb_local_bind[name]
        node: dict[str, Any] = {
            "name": name,
            "translation": [round(tx, 6), round(ty, 6), round(tz, 6)],
        }
        if name in children_map:
            node["children"] = children_map[name]
        out_nodes.append(node)

    src_anims_by_name = {a["name"]: a for a in src_gltf.get("animations", [])}

    bin_parts: list[bytes] = []
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    out_animations: list[dict[str, Any]] = []
    manifest_anims: list[dict[str, Any]] = []

    def append_f32_accessor(flat_vals: list[float], acc_type: str, count: int, with_minmax: bool = False) -> int:
        cur_off = sum(len(p) for p in bin_parts)
        raw = _pad4(struct.pack(f"<{len(flat_vals)}f", *flat_vals))
        bin_parts.append(raw)
        bv_idx = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(flat_vals) * 4})
        acc: dict[str, Any] = {
            "bufferView": bv_idx,
            "componentType": 5126,
            "count": count,
            "type": acc_type,
        }
        if with_minmax and acc_type == "SCALAR":
            acc["min"] = [min(flat_vals)]
            acc["max"] = [max(flat_vals)]
        acc_idx = len(accessors)
        accessors.append(acc)
        return acc_idx

    for spec in CORE_ANIM_SPECS:
        src_name = spec["source_clip"]
        if src_name not in src_anims_by_name:
            raise KeyError(f"Expected animation '{src_name}' not found in {source_glb}")
        src_anim = src_anims_by_name[src_name]

        # Parse all source tracks for this clip
        tracks: dict[int, dict[str, tuple[list[float], list[Any]]]] = {}
        max_duration = 0.0
        max_keys = 1
        for ch in src_anim["channels"]:
            smp = src_anim["samplers"][ch["sampler"]]
            nidx = ch["target"]["node"]
            path = ch["target"]["path"]
            if path not in ("translation", "rotation"):
                continue
            ts = _read_accessor(src_gltf, src_bin, smp["input"])
            vs = _read_accessor(src_gltf, src_bin, smp["output"])
            if ts:
                max_duration = max(max_duration, float(ts[-1]))
                max_keys = max(max_keys, len(ts))
            tracks.setdefault(nidx, {})[path] = (ts, vs)

        # Unified sample timeline at native keyframe cadence (capped to ~30 fps for web budget)
        native_fps = round((max_keys - 1) / max_duration, 1) if max_duration > 1e-6 and max_keys > 1 else 30.0
        sample_fps = min(30.0, max(24.0, native_fps))
        num_frames = max(2, int(round(max_duration * sample_fps)) + 1)
        sample_times = [round(max_duration * i / (num_frames - 1), 5) for i in range(num_frames)]

        # Pre-allocate per-bone retargeted arrays
        rot_frames: dict[str, list[tuple[float, float, float, float]]] = {name: [] for name, _, _ in wb_bones}
        pos_frames: dict[str, list[tuple[float, float, float]]] = {name: [] for name, _, _ in wb_bones}

        for t in sample_times:
            # Evaluate source FK world poses at time t
            anim_world: dict[int, tuple[tuple[float, float, float], tuple[float, float, float, float]]] = {}

            def eval_anim(i: int) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
                if i in anim_world:
                    return anim_world[i]
                n = src_nodes[i]
                tr = tracks.get(i, {})
                if "translation" in tr:
                    raw_t = _sample_vec3(tr["translation"][0], tr["translation"][1], t)
                    lt = (raw_t[0] * S2V_TO_WORKBENCH_SCALE, raw_t[1] * S2V_TO_WORKBENCH_SCALE, raw_t[2] * S2V_TO_WORKBENCH_SCALE)
                else:
                    raw_t = n.get("translation", [0.0, 0.0, 0.0])
                    lt = (float(raw_t[0]) * S2V_TO_WORKBENCH_SCALE, float(raw_t[1]) * S2V_TO_WORKBENCH_SCALE, float(raw_t[2]) * S2V_TO_WORKBENCH_SCALE)
                if "rotation" in tr:
                    lr = _sample_quat(tr["rotation"][0], tr["rotation"][1], t)
                else:
                    raw_r = n.get("rotation", [0.0, 0.0, 0.0, 1.0])
                    lr = _qnorm((float(raw_r[0]), float(raw_r[1]), float(raw_r[2]), float(raw_r[3])))

                if i in src_parent:
                    pt, pr = eval_anim(src_parent[i])
                    rt = _qrot(pr, lt)
                    wt = (pt[0] + rt[0], pt[1] + rt[1], pt[2] + rt[2])
                    wr = _qmul(pr, lr)
                else:
                    wt, wr = lt, lr
                anim_world[i] = (wt, wr)
                return anim_world[i]

            # Compute world delta rotation dR = R_anim * inv(R_bind) for each workbench bone
            delta_r_world: dict[str, tuple[float, float, float, float]] = {}
            pos_world: dict[str, tuple[float, float, float]] = {}

            for bname, _, _ in wb_bones:
                sidx = src_name_to_idx.get(bname)
                if sidx is None:
                    delta_r_world[bname] = (0.0, 0.0, 0.0, 1.0)
                    pos_world[bname] = wb_world_bind[bname]
                    continue
                wt, wr = eval_anim(sidx)
                _, br = bind_world[sidx]
                delta_r_world[bname] = _qmul(wr, _qconj(br))
                pos_world[bname] = wt

            # Align sword_1 to official VPK sword_1 (+X tip, +Y edge, +Z flat) and right-hand palm grip
            sw_sidx = src_name_to_idx.get("sword_1")
            if sw_sidx is not None:
                sw_wt, sw_wr = eval_anim(sw_sidx)
                sw_dr = _qmul(sw_wr, weapon_bind_rot_inv)
                delta_r_world["sword_1"] = sw_dr

                wr_pos = pos_world["wrist_R"]
                m0_pos = pos_world["mid_0_R"]
                palm_t = (
                    0.5 * (wr_pos[0] + m0_pos[0]),
                    0.5 * (wr_pos[1] + m0_pos[1]),
                    0.5 * (wr_pos[2] + m0_pos[2]),
                )
                off_w = _qrot(sw_wr, OFFICIAL_PALM_IN_SWORD1_LOCAL)
                grip_off_w = (sw_wt[0] + off_w[0], sw_wt[1] + off_w[1], sw_wt[2] + off_w[2])
                dv = (grip_off_w[0] - palm_t[0], grip_off_w[1] - palm_t[1], grip_off_w[2] - palm_t[2])
                dist_palm = math.sqrt(dv[0] * dv[0] + dv[1] * dv[1] + dv[2] * dv[2])
                if dist_palm > MAX_HELD_GRIP_DRIFT_M:
                    scale_clamp = MAX_HELD_GRIP_DRIFT_M / dist_palm
                    grip_target_w = (
                        palm_t[0] + dv[0] * scale_clamp,
                        palm_t[1] + dv[1] * scale_clamp,
                        palm_t[2] + dv[2] * scale_clamp,
                    )
                else:
                    grip_target_w = grip_off_w

                rot_grip_off = _qrot(sw_dr, WEAPON_GRIP_OFFSET_FROM_SWORD1_BIND_M)
                pos_world["sword_1"] = (
                    grip_target_w[0] - rot_grip_off[0],
                    grip_target_w[1] - rot_grip_off[1],
                    grip_target_w[2] - rot_grip_off[2],
                )

            # Convert world delta rotations & positions into workbench local bone space
            for bname, parent, _ in wb_bones:
                if parent is None:
                    lq = delta_r_world[bname]
                    lt = pos_world[bname]
                else:
                    p_dr = delta_r_world[parent]
                    p_inv = _qconj(p_dr)
                    lq = _qmul(p_inv, delta_r_world[bname])
                    dp = (
                        pos_world[bname][0] - pos_world[parent][0],
                        pos_world[bname][1] - pos_world[parent][1],
                        pos_world[bname][2] - pos_world[parent][2],
                    )
                    lt = _qrot(p_inv, dp)
                rot_frames[bname].append(lq)
                pos_frames[bname].append(lt)

        # Share one time accessor per clip for compact binary size
        t_acc = append_f32_accessor(sample_times, "SCALAR", len(sample_times), with_minmax=True)
        samplers: list[dict[str, Any]] = []
        channels: list[dict[str, Any]] = []
        animated_bones: set[str] = set()

        for bname, _, _ in wb_bones:
            node_idx = wb_idx_by_name[bname]
            # Rotation track (enforce hemisphere continuity for smooth slerp)
            qs = rot_frames[bname]
            fixed_qs: list[tuple[float, float, float, float]] = []
            prev_q: tuple[float, float, float, float] | None = None
            max_rot_dev = 0.0
            for q in qs:
                if prev_q is not None and (prev_q[0] * q[0] + prev_q[1] * q[1] + prev_q[2] * q[2] + prev_q[3] * q[3]) < 0.0:
                    q = (-q[0], -q[1], -q[2], -q[3])
                prev_q = q
                fixed_qs.append(q)
                dev = 1.0 - abs(q[3])
                if dev > max_rot_dev:
                    max_rot_dev = dev

            if max_rot_dev > 1e-5 or bname == "root":
                flat_q = [c for q in fixed_qs for c in q]
                q_acc = append_f32_accessor(flat_q, "VEC4", len(fixed_qs))
                s_idx = len(samplers)
                samplers.append({"input": t_acc, "interpolation": "LINEAR", "output": q_acc})
                channels.append({"sampler": s_idx, "target": {"node": node_idx, "path": "rotation"}})
                animated_bones.add(bname)

            # Translation track (always keep root; keep child bones only if displacement > 0.5 mm)
            ps = pos_frames[bname]
            bp = wb_local_bind[bname]
            max_pos_dev = max(
                math.sqrt((p[0] - bp[0]) ** 2 + (p[1] - bp[1]) ** 2 + (p[2] - bp[2]) ** 2)
                for p in ps
            )
            if bname == "root" or max_pos_dev > 0.0005:
                flat_p = [c for p in ps for c in p]
                p_acc = append_f32_accessor(flat_p, "VEC3", len(ps))
                s_idx = len(samplers)
                samplers.append({"input": t_acc, "interpolation": "LINEAR", "output": p_acc})
                channels.append({"sampler": s_idx, "target": {"node": node_idx, "path": "translation"}})
                animated_bones.add(bname)

        out_animations.append({
            "name": spec["id"],
            "samplers": samplers,
            "channels": channels,
        })
        manifest_anims.append({
            "id": spec["id"],
            "source_clip": src_name,
            "label": spec["label"],
            "category": spec["category"],
            "duration_sec": round(max_duration, 3),
            "fps": round(sample_fps, 1),
            "keyframes": len(sample_times),
            "tracks": len(channels),
            "bones_animated": len(animated_bones),
            "loop": bool(spec["loop"]),
        })

    bin_chunk = b"".join(bin_parts)
    out_gltf: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "dota2-jugg-official-anim-retargeter"},
        "scene": 0,
        "scenes": [{"name": "juggernaut_official_anims", "nodes": [0]}],
        "nodes": out_nodes,
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
        "animations": out_animations,
    }

    json_bytes = _pad4(json.dumps(out_gltf, separators=(",", ":")).encode("utf-8"), b" ")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_chunk)

    OUT_GLB.parent.mkdir(parents=True, exist_ok=True)
    with OUT_GLB.open("wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total_len))
        f.write(struct.pack("<I4s", len(json_bytes), b"JSON"))
        f.write(json_bytes)
        f.write(struct.pack("<I4s", len(bin_chunk), b"BIN\x00"))
        f.write(bin_chunk)

    glb_size_kb = round(OUT_GLB.stat().st_size / 1024.0, 1)

    manifest = {
        "hero": "Juggernaut (Dota 2 Official Skeleton)",
        "source_vpk_asset": "game/dota/pak01_dir.vpk :: models/heroes/juggernaut/juggernaut.vmdl_c",
        "exporter": "ValveResourceFormat / Source2Viewer-CLI -> 52-Bone Workbench Retargeter",
        "skeleton_bones": len(wb_bones),
        "source_skeleton_bones": src_skin_bones,
        "clip_count": len(manifest_anims),
        "glb_path": "models/juggernaut_anims.glb",
        "glb_size_kb": glb_size_kb,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "animations": manifest_anims,
    }
    OUT_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    OUT_MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Update status.json hero_anim_pack metadata in place
    if STATUS_JSON.is_file():
        status_data = json.loads(STATUS_JSON.read_text(encoding="utf-8"))
        status_data["hero_anim_pack"] = {
            "path": "models/juggernaut_anims.glb",
            "manifest_path": "data/jugg_animations.json",
            "size_kb": glb_size_kb,
            "skeleton_bones": len(wb_bones),
            "clip_count": len(manifest_anims),
            "source_vpk_asset": manifest["source_vpk_asset"],
        }
        status_data["project"]["generated_at_utc"] = manifest["generated_at_utc"]
        STATUS_JSON.write_text(json.dumps(status_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Wrote {OUT_GLB.relative_to(REPO_ROOT)}: {glb_size_kb} KB ({len(manifest_anims)} clips, {len(wb_bones)} bones)")
    print(f"Wrote {OUT_MANIFEST.relative_to(REPO_ROOT)}")
    return manifest


def sanitize_existing_anim_glb(glb_path: Path = OUT_GLB) -> dict[str, float]:
    """Sanitize sword_1 translation tracks in an existing 52-bone animation GLB so all
    frames across all 17 clips keep gripToPalmMm <= 15 mm (zero cm-scale flying sword)."""
    gltf, bin_data = _load_glb(glb_path)
    buf = bytearray(bin_data)
    nodes = gltf["nodes"]
    name_to_idx = {n["name"]: i for i, n in enumerate(nodes)}
    parent_of = [-1] * len(nodes)
    for p_idx, node in enumerate(nodes):
        for c_idx in node.get("children", []):
            parent_of[c_idx] = p_idx
    bind_t = [tuple(float(c) for c in n.get("translation", [0.0, 0.0, 0.0])) for n in nodes]
    bind_r = [_qnorm(tuple(float(c) for c in n.get("rotation", [0.0, 0.0, 0.0, 1.0]))) for n in nodes]

    sw_idx = name_to_idx["sword_1"]
    wr_idx = name_to_idx["wrist_R"]
    m0_idx = name_to_idx["mid_0_R"]
    sw_parent = parent_of[sw_idx]

    def fk_world(lt: list[tuple[float, float, float]], lr: list[tuple[float, float, float, float]]):
        wt: list[tuple[float, float, float] | None] = [None] * len(nodes)
        wr: list[tuple[float, float, float, float] | None] = [None] * len(nodes)

        def solve(i: int) -> None:
            if wt[i] is not None:
                return
            p = parent_of[i]
            if p < 0:
                wt[i], wr[i] = lt[i], lr[i]
            else:
                solve(p)
                rt = _qrot(wr[p], lt[i])  # type: ignore[arg-type]
                wt[i] = (wt[p][0] + rt[0], wt[p][1] + rt[1], wt[p][2] + rt[2])  # type: ignore[index]
                wr[i] = _qmul(wr[p], lr[i])  # type: ignore[arg-type]

        for i in range(len(nodes)):
            solve(i)
        return wt, wr

    max_before_by_clip: dict[str, float] = {}
    for anim in gltf.get("animations", []):
        t_tracks: dict[int, list[tuple[float, float, float]]] = {}
        r_tracks: dict[int, list[tuple[float, float, float, float]]] = {}
        sw_t_acc_idx: int | None = None
        for ch in anim["channels"]:
            ni = ch["target"]["node"]
            path = ch["target"]["path"]
            out_idx = anim["samplers"][ch["sampler"]]["output"]
            if path == "translation":
                vals = [tuple(float(c) for c in v) for v in _read_accessor(gltf, bin_data, out_idx)]
                t_tracks[ni] = vals
                if ni == sw_idx:
                    sw_t_acc_idx = out_idx
            elif path == "rotation":
                vals = [_qnorm(tuple(float(c) for c in v)) for v in _read_accessor(gltf, bin_data, out_idx)]
                r_tracks[ni] = vals

        if sw_t_acc_idx is None:
            continue
        sw_vals = list(t_tracks[sw_idx])
        max_before = 0.0
        changed = False
        for f in range(len(sw_vals)):
            lt = [t_tracks[i][min(f, len(t_tracks[i]) - 1)] if i in t_tracks else bind_t[i] for i in range(len(nodes))]
            lr = [r_tracks[i][min(f, len(r_tracks[i]) - 1)] if i in r_tracks else bind_r[i] for i in range(len(nodes))]
            wt, wr = fk_world(lt, lr)
            palm = tuple(0.5 * (wt[wr_idx][k] + wt[m0_idx][k]) for k in range(3))  # type: ignore[index]
            rot_grip_off = _qrot(wr[sw_idx], WEAPON_GRIP_OFFSET_FROM_SWORD1_BIND_M)  # type: ignore[arg-type]
            grip_w = tuple(wt[sw_idx][k] + rot_grip_off[k] for k in range(3))  # type: ignore[index]
            dv = (grip_w[0] - palm[0], grip_w[1] - palm[1], grip_w[2] - palm[2])
            dist = math.sqrt(dv[0] * dv[0] + dv[1] * dv[1] + dv[2] * dv[2])
            max_before = max(max_before, dist * 1000.0)
            if dist > MAX_HELD_GRIP_DRIFT_M:
                scale = MAX_HELD_GRIP_DRIFT_M / dist
                clamped_grip = (palm[0] + dv[0] * scale, palm[1] + dv[1] * scale, palm[2] + dv[2] * scale)
                new_sw_world = (
                    clamped_grip[0] - rot_grip_off[0],
                    clamped_grip[1] - rot_grip_off[1],
                    clamped_grip[2] - rot_grip_off[2],
                )
                p_wt = wt[sw_parent]  # type: ignore[index]
                p_wr = wr[sw_parent]  # type: ignore[index]
                dp = (new_sw_world[0] - p_wt[0], new_sw_world[1] - p_wt[1], new_sw_world[2] - p_wt[2])
                sw_vals[f] = _qrot(_qconj(p_wr), dp)
                changed = True

        max_before_by_clip[anim["name"]] = round(max_before, 2)
        if changed:
            acc = gltf["accessors"][sw_t_acc_idx]
            bv = gltf["bufferViews"][acc["bufferView"]]
            off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
            for f, v in enumerate(sw_vals):
                struct.pack_into("<3f", buf, off + f * 12, v[0], v[1], v[2])

    json_bytes = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    bin_bytes = _pad4(bytes(buf), b"\x00")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    with glb_path.open("wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total_len))
        f.write(struct.pack("<I4s", len(json_bytes), b"JSON"))
        f.write(json_bytes)
        f.write(struct.pack("<I4s", len(bin_bytes), b"BIN\x00"))
        f.write(bin_bytes)
    return max_before_by_clip


def main() -> int:
    parser = argparse.ArgumentParser(description="Build lightweight 52-bone Dota 2 Juggernaut official animation GLB.")
    parser.add_argument("--source-glb", type=Path, default=None, help="Path to full Source2Viewer-CLI exported juggernaut.glb")
    parser.add_argument("--sanitize-existing", action="store_true", help="Sanitize sword_1 translation tracks in existing site/models/juggernaut_anims.glb")
    args = parser.parse_args()
    if args.sanitize_existing:
        res = sanitize_existing_anim_glb(OUT_GLB)
        print(f"Sanitized {OUT_GLB.relative_to(REPO_ROOT)}: {len(res)} clips checked (taunt before={res.get('taunt')} mm)")
        return 0
    if args.source_glb is None:
        parser.error("--source-glb is required unless --sanitize-existing is set")
    build_official_anim_pack(args.source_glb)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
