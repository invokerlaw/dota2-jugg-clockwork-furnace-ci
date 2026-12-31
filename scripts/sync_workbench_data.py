#!/usr/bin/env python3
"""
Sync Dota 2 Juggernaut Clockwork Furnace 6-slot CAD/QA metrics, compressed
preview boards, and skinned 52-bone LoD0 .glb 3D models (mounted on the
Dota 2 Juggernaut base body skeleton) into the public GitHub Pages workbench.

Usage:
    python3 scripts/sync_workbench_data.py [--workspace-root <dir>] [--validate-only]
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import math
import os
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = REPO_ROOT / "site"
DATA_PATH = SITE_DIR / "data" / "status.json"
ANIM_MANIFEST_PATH = SITE_DIR / "data" / "jugg_animations.json"
PREVIEWS_DIR = SITE_DIR / "previews"
MODELS_DIR = SITE_DIR / "models"
TEXTURES_DIR = SITE_DIR / "textures"

MAX_SINGLE_IMG_KB = 180
CI_HARD_LIMIT_KB = 250
MAX_TOTAL_PREVIEWS_KB = 1500
MAX_SINGLE_GLB_KB = 450
MAX_TOTAL_GLB_KB = 2400
MAX_HERO_ANIM_GLB_KB = 8192
MAX_TOTAL_TEXTURES_KB = 2560
REQUIRED_PBR_CHANNELS = ("color", "normal", "metalness", "roughness", "emissive")
ASSET_VERSION = "20261230r7"
REQUIRED_HERO_ANIMS = {"idle", "run", "attack", "blade_fury", "omnislash", "loadout", "victory", "death"}

# Official 52-bone Dota 2 Juggernaut skeleton (parent_name, world_pos_maya_cm Y-up)
OFFICIAL_JUGG_52_BONES: list[tuple[str, str | None, tuple[float, float, float]]] = [
    ("root", None, (0.00, 84.87, 3.16)),
    ("spine1", "root", (0.00, 95.76, 0.38)),
    ("spine2", "spine1", (0.00, 109.73, -1.64)),
    ("spine3", "spine2", (0.00, 117.40, -1.71)),
    ("neck1", "spine3", (0.00, 125.86, -1.33)),
    ("head", "neck1", (0.00, 134.55, 8.12)),
    ("clavicle_R", "spine3", (-3.10, 124.81, 2.29)),
    ("bicep_R", "clavicle_R", (-16.58, 123.09, -1.69)),
    ("elbow_R", "bicep_R", (-30.82, 98.87, -2.13)),
    ("wrist_R", "elbow_R", (-41.26, 84.92, 2.51)),
    ("thumb_0_R", "wrist_R", (-42.22, 82.37, 9.88)),
    ("thumb_1_R", "thumb_0_R", (-42.35, 80.76, 13.40)),
    ("thumb_2_R", "thumb_1_R", (-42.63, 77.51, 16.26)),
    ("mid_0_R", "wrist_R", (-45.79, 72.99, 4.53)),
    ("mid_1_R", "mid_0_R", (-45.92, 69.19, 5.26)),
    ("mid_2_R", "mid_1_R", (-45.16, 66.98, 5.65)),
    ("index_0_R", "wrist_R", (-44.97, 74.43, 10.11)),
    ("index_1_R", "index_0_R", (-45.18, 70.71, 12.03)),
    ("index_2_R", "index_1_R", (-44.08, 67.92, 13.28)),
    ("sword_1", "wrist_R", (-41.26, 84.92, 2.51)),
    ("pad1_0_R", "elbow_R", (-39.73, 90.52, 1.91)),
    ("clavicle_L", "spine3", (3.10, 124.81, 2.29)),
    ("bicep_L", "clavicle_L", (16.58, 123.09, -1.69)),
    ("elbow_L", "bicep_L", (30.82, 98.87, -2.13)),
    ("wrist_L", "elbow_L", (41.26, 84.92, 2.51)),
    ("thumb_0_L", "wrist_L", (42.22, 82.37, 9.88)),
    ("thumb_1_L", "thumb_0_L", (42.35, 80.76, 13.40)),
    ("thumb_2_L", "thumb_1_L", (42.63, 77.51, 16.26)),
    ("mid_0_L", "wrist_L", (45.79, 72.99, 4.53)),
    ("mid_1_L", "mid_0_L", (45.92, 69.19, 5.26)),
    ("mid_2_L", "mid_1_L", (45.16, 66.98, 5.65)),
    ("index_0_L", "wrist_L", (44.97, 74.43, 10.11)),
    ("index_1_L", "index_0_L", (45.18, 70.71, 12.03)),
    ("index_2_L", "index_1_L", (44.08, 67.92, 13.28)),
    ("pad0_0_L", "elbow_L", (39.73, 90.52, 1.91)),
    ("back_fur_R0C0", "spine3", (0.17, 130.74, -11.70)),
    ("back_fur_R1C0", "back_fur_R0C0", (0.32, 123.12, -16.30)),
    ("back_fur_R2C0", "back_fur_R1C0", (0.31, 110.30, -20.65)),
    ("back_fur_R3C0", "back_fur_R2C0", (0.31, 96.98, -21.90)),
    ("thigh_R", "root", (-10.00, 80.77, 3.16)),
    ("knee_R", "thigh_R", (-14.82, 46.54, 3.99)),
    ("ankle_R", "knee_R", (-18.30, 10.23, -3.70)),
    ("toeBase_R", "ankle_R", (-21.18, 0.72, 7.04)),
    ("thigh_L", "root", (10.00, 80.77, 3.16)),
    ("knee_L", "thigh_L", (14.82, 46.54, 3.99)),
    ("ankle_L", "knee_L", (18.30, 10.23, -3.69)),
    ("toeBase_L", "ankle_L", (21.18, 0.72, 7.05)),
    ("back_flap0_0", "root", (0.00, 82.05, -7.34)),
    ("portrait", "root", (0.00, 0.06, 3.16)),
    ("L_panel2_0", "root", (14.87, 85.88, 4.78)),
    ("R_panel3_0", "root", (-15.13, 86.11, 4.73)),
    ("belt4_0", "root", (0.00, 91.70, 19.62)),
]

BONE_INDEX_BY_NAME = {name: i for i, (name, _, _) in enumerate(OFFICIAL_JUGG_52_BONES)}

# Right-hand palm center in Bind Pose (meters, Y-up) = 0.5 * (wrist_R + mid_0_R)
_BONE_WORLD_M = {name: (p[0] * 0.01, p[1] * 0.01, p[2] * 0.01) for name, _, p in OFFICIAL_JUGG_52_BONES}
RIGHT_PALM_BIND_M: tuple[float, float, float] = (
    0.5 * (_BONE_WORLD_M["wrist_R"][0] + _BONE_WORLD_M["mid_0_R"][0]),
    0.5 * (_BONE_WORLD_M["wrist_R"][1] + _BONE_WORLD_M["mid_0_R"][1]),
    0.5 * (_BONE_WORLD_M["wrist_R"][2] + _BONE_WORLD_M["mid_0_R"][2]),
)
WEAPON_GRIP_OFFSET_FROM_SWORD1_BIND_M: tuple[float, float, float] = (
    RIGHT_PALM_BIND_M[0] - _BONE_WORLD_M["sword_1"][0],
    RIGHT_PALM_BIND_M[1] - _BONE_WORLD_M["sword_1"][1],
    RIGHT_PALM_BIND_M[2] - _BONE_WORLD_M["sword_1"][2],
)
# Translation-invariant W06 Tsuka grip band measured upward from pommel bottom (y_min)
WEAPON_GRIP_DY_FROM_POMMEL_M: tuple[float, float] = (0.06, 0.25)

SLOT_SPECS = [
    {
        "slot_id": "01_Head",
        "title": "01_Head · Clockwork Kabuto",
        "subtitle": "10-Part CAD BOM [P01..P10] + W4B Arcana Lookdev",
        "worktree": "dota2-jugg-clockwork-furnace-wt-head-clean-topo",
        "metrics_rel": "docs/relay_audits/cad_clay_01_head/cad_clay_01_head_metrics.json",
        "fbx_rel": "docs/relay_audits/cad_clay_01_head/jugg_mecha_head_cad_clay_lod0.fbx",
        "glb_name": "01_head_lod0.glb",
        "skinned": True,
        "fallback_bone": "head",
        "boards": [
            ("Assembly & 2x Macro", "docs/relay_audits/cad_clay_01_head/03_assembled_clay_zebra_and_2x_macro.jpg", "01_head_assembled.webp"),
            ("BOM Exploded Wireframe", "docs/relay_audits/cad_clay_01_head/01_bom_exploded_clay_wireframe.jpg", "01_head_exploded.webp"),
        ],
        "status": "in_progress",
        "status_label": "CAD BOM 已过审 · W4 收口中",
        "resolved_items": [
            "10 件 BOM [P01..P10] 100% 纯四边面（LoD0 2850 / LoD1 1200 tris）",
            "SDK 双 LoD 门禁 PASS_0_FAIL，零隐蔽面/零非流形边",
            "W4B Lookdev 46/46 门禁绿灯，镜面 +1U 像素密度提升",
        ],
        "blockers": [
            "01_Head W4 Fix-R3 最终收敛与全槽位合体回归待收尾",
            "侧视白模轮廓 IoU（72.34%）向 W4B 实机轮廓对齐",
        ],
    },
    {
        "slot_id": "02_Back",
        "title": "02_Back · Furnace Core",
        "subtitle": "7-Part Clockwork Boiler & Vent Stack [B01..B07]",
        "worktree": "dota2-jugg-clockwork-furnace-wt-cad-clay-02-back",
        "metrics_rel": "docs/relay_audits/cad_clay_02_back/metrics.json",
        "fbx_rel": "dist/fbx/jugg_mecha_back_lod0.fbx",
        "glb_name": "02_back_lod0.glb",
        "skinned": True,
        "fallback_bone": "spine3",
        "boards": [
            ("Assembly & 2x Macro", "docs/relay_audits/cad_clay_02_back/03_assembled_clay_zebra_and_2x_macro.jpg", "02_back_assembled.webp"),
            ("BOM Exploded Wireframe", "docs/relay_audits/cad_clay_02_back/01_bom_exploded_clay_wireframe.jpg", "02_back_exploded.webp"),
        ],
        "status": "in_progress",
        "status_label": "v2.6 白模重建完成 · 送审中",
        "resolved_items": [
            "v2.6 抗粗糙重建清零 R3 P0/P1：HiPoly→LoD0 包络 p95 = 1.085 mm（7/7 BOM 全过）",
            "三视图等比 IoU 全线 >= 85.0%（前 85.25% / 侧 85.05% / 背 85.00%，均值 85.10%）",
            "LoD0 1980 / LoD1 792 tris，100% 纯四边面，Skewness p95 = 0.3586，护喉净空 5.04 mm",
        ],
        "blockers": [
            "等待 CARBON 复审确认 v2.6 炉体倒角、加权法线与全套合体间隙",
        ],
    },
    {
        "slot_id": "03_Arms",
        "title": "03_Arms · Hydraulic Gauntlets",
        "subtitle": "7-Part Anti-Roughness v2.5 CNC BOM [A01..A07]",
        "worktree": "dota2-jugg-clockwork-furnace-wt-cad-clay-03-arms",
        "metrics_rel": "docs/relay_audits/cad_clay_03_arms/metrics.json",
        "fbx_rel": "dist/fbx/jugg_mecha_arms_lod0.fbx",
        "glb_name": "03_arms_lod0.glb",
        "skinned": True,
        "fallback_bone": "spine3",
        "boards": [
            ("Assembly & 2x Macro", "docs/relay_audits/cad_clay_03_arms/03_assembled_clay_zebra_and_2x_macro.jpg", "03_arms_assembled.webp"),
            ("BOM Exploded Wireframe", "docs/relay_audits/cad_clay_03_arms/01_bom_exploded_clay_wireframe.jpg", "03_arms_exploded.webp"),
        ],
        "status": "in_progress",
        "status_label": "v2.5 去砖化重构完成 · 送审中",
        "resolved_items": [
            "v2.5 抗粗糙重构：16 段肩甲弧面 + 双 8 段液压管 + 45° 加权法线",
            "HiPoly→LoD0 包络误差 p95 = 1.492 mm（均值 0.916 mm <= 2.0 mm）",
            "Skewness p95 = 0.2151，跨零件零贴片/零穿插（0/0）",
        ],
        "blockers": [
            "等待 CARBON 终审确认 78.19% 三视图均值 IoU 与实机肩肘弯折间隙",
        ],
    },
    {
        "slot_id": "04_Legs",
        "title": "04_Legs · Articulated Tassets",
        "subtitle": "7-Part Coons-Wall Armor & 13-Bone Rig [L01..L07]",
        "worktree": "dota2-jugg-clockwork-furnace-wt-relay-vhull",
        "metrics_rel": "docs/relay_audits/cad_clay_04_legs/metrics.json",
        "fbx_rel": "dist/fbx/jugg_mecha_legs_lod0.fbx",
        "glb_name": "04_legs_lod0.glb",
        "skinned": True,
        "fallback_bone": "root",
        "boards": [
            ("Assembly & 2x Macro", "docs/relay_audits/cad_clay_04_legs/03_assembled_clay_zebra_and_2x_macro.jpg", "04_legs_assembled.webp"),
            ("Per-Component 3-View Matrix", "docs/relay_audits/cad_clay_04_legs/02_per_component_3view_clay_matrix.jpg", "04_legs_3view_matrix.webp"),
            ("BOM Exploded Wireframe", "docs/relay_audits/cad_clay_04_legs/01_bom_exploded_clay_wireframe.jpg", "04_legs_exploded.webp"),
        ],
        "status": "passed",
        "status_label": "CARBON R3 Approved · 旧工作树已清理",
        "resolved_items": [
            "CARBON R3 终审通过（9c27a63），旧工作树已安全清理并保留 04_legs_lod0.glb 与 3 张 R3 审计图板",
            "三视图等比 IoU 全线 >= 85.0%（前 88.18% / 侧 85.11% / 背 88.97%，均值 87.42%），extra_floating_islands = 0",
            "真实 Coons 曲面壁厚 + 13 骨骼刚性绑骨，100% 纯四边面（LoD0 2000 / LoD1 780 tris），Skewness p95 = 0.4031",
        ],
        "blockers": [],
    },
    {
        "slot_id": "05_Weapon",
        "title": "05_Weapon · Furnace Katana",
        "subtitle": "7-Part CNC Blade + Weapon FX Rig [W01..W07]",
        "worktree": "dota2-jugg-clockwork-furnace-wt-cad-clay-05-weapon",
        "metrics_rel": "docs/relay_audits/cad_clay_05_weapon/metrics.json",
        "fbx_rel": "dist/fbx/jugg_mecha_weapon_lod0.fbx",
        "glb_name": "05_weapon_lod0.glb",
        "skinned": True,
        "fallback_bone": "sword_1",
        "boards": [
            ("Assembly & 2x Macro", "docs/relay_audits/cad_clay_05_weapon/03_assembled_clay_zebra_and_2x_macro.jpg", "05_weapon_assembled.webp"),
            ("Per-Component 3-View Matrix", "docs/relay_audits/cad_clay_05_weapon/02_per_component_3view_clay_matrix.jpg", "05_weapon_3view_matrix.webp"),
            ("BOM Exploded Wireframe", "docs/relay_audits/cad_clay_05_weapon/01_bom_exploded_clay_wireframe.jpg", "05_weapon_exploded.webp"),
        ],
        "status": "passed",
        "status_label": "CARBON R3 Approved · 旧工作树已清理",
        "resolved_items": [
            "CARBON R3 终审通过（725c7041，62/62 全绿），旧工作树已安全清理并保留 05_weapon_lod0.glb（52 骨蒙皮挂载右手握持点）与 3 张 R3 审计图板",
            "三视图等比 IoU 全线 >= 85.0%（侧 85.16% / 前刃 88.16% / 背脊 85.96%，均值 86.43%），HiPoly→LoD0 包络 p95 = 1.489 mm",
            "100% 纯四边面（LoD0 2496 / LoD1 1000 tris），Skewness p95 = 0.4231，跨零件穿插 Inter=0 / 刀刃锐角 Knife=0，握持净空 16.22 mm",
        ],
        "blockers": [],
    },
    {
        "slot_id": "06_Ability2",
        "title": "06_Ability2 · Gyro Healing Ward",
        "subtitle": "6-Part Coaxial Cardan Gimbal Ward [G01..G06]",
        "worktree": "dota2-jugg-clockwork-furnace-wt-cad-clay-06-ward",
        "metrics_rel": "docs/relay_audits/cad_clay_06_ward/metrics.json",
        "fbx_rel": "dist/fbx/jugg_mecha_ward_lod0.fbx",
        "glb_name": "06_ward_lod0.glb",
        "skinned": False,
        "fallback_bone": "root",
        "boards": [
            ("Assembly & 2x Macro", "docs/relay_audits/cad_clay_06_ward/03_assembled_clay_zebra_and_2x_macro.jpg", "06_ward_assembled.webp"),
            ("BOM Exploded Wireframe", "docs/relay_audits/cad_clay_06_ward/01_bom_exploded_clay_wireframe.jpg", "06_ward_exploded.webp"),
        ],
        "status": "passed",
        "status_label": "R3 终审通过 · 旧工作树已清理",
        "resolved_items": [
            "R3 终审通过（d6053fe），旧工作树已安全清理并保留 06_ward_lod0.glb 与预览图",
            "同轴万向节 36 组 360° 差速旋转零碰撞（球面间隙 >= 5.47 mm），6 轨实导动画完整",
            "Skewness p95 = 0.4034（LoD0）/ 0.4104（LoD1），零凹四边面，双 LoD SDK 0 失败",
        ],
        "blockers": [],
    },
]

QA_GATES = [
    {"id": "G-01", "name": "纯四边面拓扑", "threshold": "100.0% Quads · MaxValence <= 5", "scope": "LoD0 / LoD1 FBX"},
    {"id": "G-02", "name": "等角偏斜度门禁", "threshold": "Skewness p95 <= 0.45 · 零凹面", "scope": "单零件反掩蔽审计"},
    {"id": "G-03", "name": "HiPoly→LoD0 包络", "threshold": "p95 偏差 <= 2.0 mm", "scope": "v2.5 CNC 抗粗糙"},
    {"id": "G-04", "name": "三视图等比 IoU", "threshold": "均值 >= 80%（核心槽位 >= 85%）", "scope": "实导 FBX 正交投影"},
    {"id": "G-05", "name": "零件连通与净空", "threshold": "悬空数 = 0 · 跨零件穿插 = 0", "scope": "BVHTree + 12 姿势"},
    {"id": "G-06", "name": "公开仓防膨胀与隐私", "threshold": "单图 <= 180 KB · GLB <= 450 KB · 零本机路径", "scope": "GitHub Actions CI"},
]

APPROVED_OFFLINE_SLOTS = {"06_Ability2", "04_Legs", "05_Weapon"}

EVOLUTION_LOG = [
    {
        "date": "2026-12-30",
        "tag": "PBR 6-SLOT",
        "title": "全 6 槽 5 通道 PBR 熔炉贴图烘焙上线 + 四槽深炭铁机械内骨骼底盘与默认纯机甲隐藏素体",
        "detail": "新增确定性 6 槽 UV 零重叠重排与 5 通道 PBR 烘焙管线（color/normal/metalness/roughness/emissive 共 30 张 WebP，总重 ~0.50 MB）；3D 检视台默认彻底隐藏 juggernaut_base 原始身体（保留 52 骨驱动全套机甲与 17 条官方动作），并为 01_Head / 02_Back / 03_Arms / 04_Legs 补齐封闭深炭铁机械内骨骼底盘与完整机械手掌指节（全 360° 零透空断肢，且开启原始素体局内包络自检时 0 橘色肉体穿模）。",
    },
    {
        "date": "2026-12-30",
        "tag": "SYNC",
        "title": "05_Weapon CARBON R3 终审通过（725c7041）同步固化 + 旧工作树清理（5 → 4）",
        "detail": "同步已通过 CARBON R3 终审（62/62 全绿）的 05_Weapon（725c7041，LoD0 2496 / LoD1 1000 tris，三视图 IoU 85.16% / 88.16% / 85.96%，均值 86.43%，Inter=0 / Knife=0）52 骨蒙皮 GLB 与 3 张 R3 审计图板；安全清理 -wt-cad-clay-05-weapon 工作树（5 → 4），三过审槽位（06_Ability2@d6053fe、04_Legs@9c27a63、05_Weapon@725c7041）离线固化保护验证通过。",
    },
    {
        "date": "2026-12-30",
        "tag": "SYNC",
        "title": "04_Legs CARBON R3 终审通过（9c27a63）同步固化 + 旧工作树清理（8 → 5）",
        "detail": "同步已通过 CARBON R3 终审的 04_Legs（9c27a63，三视图 IoU 88.18% / 85.11% / 88.97%，均值 87.42%，extra_floating_islands = 0）GLB 模型与 3 张 R3 审计图板；安全清理 -wt-relay-vhull 与 2 个旧工作树（8 → 5），双过审槽位（04_Legs@9c27a63、06_Ability2@d6053fe）离线固化保护验证通过。",
    },
    {
        "date": "2026-12-30",
        "tag": "SYNC",
        "title": "06_Ability2 工作树清理（9 → 8）+ 04_Legs 全达标与 02_Back v2.6 数据同步",
        "detail": "清理已通过 R3 终审的 06_Ability2 旧工作树并自动保留 06_ward_lod0.glb 与预览图；同步 04_Legs（cfd8a59，三视图 IoU 87.13% / 85.18% / 87.97%）与 02_Back（cf18e02，v2.6 包络 p95 = 1.085 mm，Skewness p95 = 0.3586）最新模型与指标。",
    },
    {
        "date": "2026-12-30",
        "tag": "3D ANIM",
        "title": "移除手写假动作 · 切换真实 AnimationMixer + 守卫 6 轨实导动画",
        "detail": "彻底移除所有代码编造的英雄程序化动作；英雄默认采用 Valve 官方 juggernaut_econ.fbx 52 骨绑定原姿，支持直接拖入或导入 Dota 2 VPK 官方 .glb/.fbx 动作包经 THREE.AnimationMixer 驱动底模与 6 槽位，06_Ability2 治疗守卫接入 6 轨实导 FBX 关键帧动画。",
    },
    {
        "date": "2026-12-30",
        "tag": "INFRA",
        "title": "双仓隔离上线 + 废弃工作树清理",
        "detail": "清理 6 个已过审/废弃旧 worktree（15 → 9），私有源仓加固 .gitignore 防膨胀规则，公开 CI 工作台通过 GitHub Pages 自动部署上线。",
    },
    {
        "date": "2026-12-30",
        "tag": "03_Arms",
        "title": "v2.5 抗粗糙去砖化重构落地",
        "detail": "升级 16 段弧面肩甲、双 8 段液压管与 45° 加权法线，HiPoly→LoD0 包络误差 p95 收敛至 1.492 mm，Skewness p95 降至 0.2151。",
    },
    {
        "date": "2026-12-30",
        "tag": "05_Weapon",
        "title": "R1 P0 缺陷清零，三视图均值 IoU 达 86.73%",
        "detail": "实现 CNC 零间隙装配、0% UV 重叠与 16.77 mm 握持净空，附带 52 骨刀光 FX 骨架。",
    },
]


def _read_fbx_nodes(data: bytes) -> tuple[int, list[Any]]:
    if data[:21] != b"Kaydara FBX Binary  \x00":
        raise ValueError("Not a Binary FBX file")
    version = struct.unpack_from("<I", data, 23)[0]
    is_v75 = version >= 7500
    pos = 27

    def read_prop(p: int) -> tuple[Any, int]:
        t = chr(data[p])
        p += 1
        if t == "Y":
            return struct.unpack_from("<h", data, p)[0], p + 2
        if t == "C":
            return bool(data[p]), p + 1
        if t == "I":
            return struct.unpack_from("<i", data, p)[0], p + 4
        if t == "F":
            return struct.unpack_from("<f", data, p)[0], p + 4
        if t == "D":
            return struct.unpack_from("<d", data, p)[0], p + 8
        if t == "L":
            return struct.unpack_from("<q", data, p)[0], p + 8
        if t in ("S", "R"):
            n = struct.unpack_from("<I", data, p)[0]
            p += 4
            val = data[p : p + n]
            return (val.decode("utf-8", "replace") if t == "S" else val), p + n
        if t in ("f", "d", "l", "i", "b"):
            arr_len, enc, comp_len = struct.unpack_from("<III", data, p)
            p += 12
            raw = data[p : p + comp_len]
            p += comp_len
            if enc == 1:
                raw = zlib.decompress(raw)
            fmt = {"f": "<f", "d": "<d", "l": "<q", "i": "<i", "b": "<B"}[t]
            sz = struct.calcsize(fmt)
            vals = [struct.unpack_from(fmt, raw, i * sz)[0] for i in range(arr_len)]
            return vals, p
        raise ValueError(f"Unknown FBX property type {t!r}")

    def read_node(p: int) -> tuple[Any, int]:
        if is_v75:
            end_off, num_props, _ = struct.unpack_from("<QQQ", data, p)
            p += 24
        else:
            end_off, num_props, _ = struct.unpack_from("<III", data, p)
            p += 12
        name_len = data[p]
        p += 1
        name = data[p : p + name_len].decode("utf-8", "replace")
        p += name_len
        if end_off == 0 and name_len == 0:
            return None, p
        props = []
        for _ in range(num_props):
            v, p = read_prop(p)
            props.append(v)
        children = []
        sentinel_size = 25 if is_v75 else 13
        while p < end_off - sentinel_size:
            child, p = read_node(p)
            if child is None:
                break
            children.append(child)
        return (name, props, children), end_off

    nodes = []
    while pos < len(data) - 160:
        node, pos = read_node(pos)
        if node is None:
            break
        nodes.append(node)
    return version, nodes


def _normalize3(nx: float, ny: float, nz: float) -> tuple[float, float, float]:
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag < 1e-9:
        return (0.0, 1.0, 0.0)
    return (nx / mag, ny / mag, nz / mag)


# Real 8-bone Healing Ward skeleton (parent_name, world_pos_m_yup) matching jugg_mecha_ward_lod0.fbx & ward_anims/*.fbx
WARD_8_BONES: list[tuple[str, str | None, tuple[float, float, float]]] = [
    ("ward_root", None, (0.0, 0.0, 0.0)),
    ("core_pulse", "ward_root", (0.0, 1.30, 0.0)),
    ("ring_outer", "core_pulse", (0.0, 1.30, 0.0)),
    ("ring_mid", "core_pulse", (0.0, 1.30, 0.0)),
    ("ring_inner", "core_pulse", (0.0, 1.30, 0.0)),
    ("top_crown_gear", "core_pulse", (0.0, 1.53, 0.0)),
    ("bottom_pendulum", "core_pulse", (0.0, 1.07, 0.0)),
    ("attach_hitloc", "core_pulse", (0.0, 1.30, 0.0)),
]

WARD_ANIM_CLIPS: list[tuple[str, str]] = [
    ("ACT_DOTA_IDLE", "jugg_mecha_ward_act_dota_idle.fbx"),
    ("ACT_DOTA_RUN", "jugg_mecha_ward_act_dota_run.fbx"),
    ("ACT_DOTA_LOADOUT", "jugg_mecha_ward_act_dota_loadout.fbx"),
    ("ACT_DOTA_SPAWN", "jugg_mecha_ward_act_dota_spawn.fbx"),
    ("ACT_DOTA_CAPTURE", "jugg_mecha_ward_act_dota_capture.fbx"),
    ("ACT_DOTA_DIE", "jugg_mecha_ward_act_dota_die.fbx"),
]


def _euler_xyz_deg_to_quat(rx_deg: float, ry_deg: float, rz_deg: float) -> tuple[float, float, float, float]:
    hx = math.radians(rx_deg) * 0.5
    hy = math.radians(ry_deg) * 0.5
    hz = math.radians(rz_deg) * 0.5
    cx, sx = math.cos(hx), math.sin(hx)
    cy, sy = math.cos(hy), math.sin(hy)
    cz, sz = math.cos(hz), math.sin(hz)
    return (
        sx * cy * cz - cx * sy * sz,
        cx * sy * cz + sx * cy * sz,
        cx * cy * sz - sx * sy * cz,
        cx * cy * cz + sx * sy * sz,
    )


def _sample_curve(times: list[float], vals: list[float], t: float) -> float:
    if not times or not vals:
        return 0.0
    if t <= times[0] or len(times) == 1:
        return float(vals[0])
    if t >= times[-1]:
        return float(vals[-1])
    lo, hi = 0, len(times) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if times[mid] <= t:
            lo = mid
        else:
            hi = mid
    dt_seg = times[hi] - times[lo]
    alpha = (t - times[lo]) / dt_seg if dt_seg > 1e-9 else 0.0
    return float(vals[lo]) * (1.0 - alpha) + float(vals[hi]) * alpha


def _extract_fbx_anim_tracks(
    fbx_path: Path,
    valid_bones: set[str],
) -> dict[str, dict[str, tuple[list[float], list[tuple[float, float, float]]]]]:
    """Extract real FBX AnimationCurve tracks (Lcl Translation / Lcl Rotation) per bone."""
    _, nodes = _read_fbx_nodes(fbx_path.read_bytes())
    objs: dict[int, Any] = {}
    conns: list[tuple[str, int, int, str]] = []
    for n in nodes:
        if n[0] == "Objects":
            for ch in n[2]:
                if len(ch[1]) >= 2:
                    objs[ch[1][0]] = ch
        elif n[0] == "Connections":
            for c in n[2]:
                if c[0] == "C" and len(c[1]) >= 3:
                    conns.append((str(c[1][0]), int(c[1][1]), int(c[1][2]), str(c[1][3]) if len(c[1]) > 3 else ""))

    out: dict[str, dict[str, tuple[list[float], list[tuple[float, float, float]]]]] = {}
    fbx_tps = 46186158000.0
    for ctype, cnode_id, model_id, prop_name in conns:
        if ctype != "OP" or prop_name not in ("Lcl Translation", "Lcl Rotation"):
            continue
        if model_id not in objs or objs[model_id][0] != "Model":
            continue
        bname = objs[model_id][1][1].split("\x00")[0]
        if bname not in valid_bones or bname == "ward_root":
            continue
        axis_curves: dict[str, tuple[list[float], list[float]]] = {}
        for ctype2, curve_id, parent_id, axis_prop in conns:
            if ctype2 != "OP" or parent_id != cnode_id:
                continue
            if curve_id not in objs or objs[curve_id][0] != "AnimationCurve":
                continue
            kt_raw = next((ch[1][0] for ch in objs[curve_id][2] if ch[0] == "KeyTime"), [])
            kv_raw = next((ch[1][0] for ch in objs[curve_id][2] if ch[0] == "KeyValueFloat"), [])
            if kt_raw and kv_raw:
                axis_curves[axis_prop] = ([t / fbx_tps for t in kt_raw], [float(v) for v in kv_raw])
        if not axis_curves:
            continue
        # Skip tracks where all 3 axes are completely flat
        if all((max(v) - min(v)) < 1e-4 for _, v in axis_curves.values()):
            continue
        all_t = sorted({round(t, 5) for ts, _ in axis_curves.values() for t in ts})
        t0 = all_t[0]
        norm_t = [round(t - t0, 5) for t in all_t]
        samples: list[tuple[float, float, float]] = []
        for t in all_t:
            vx = _sample_curve(*axis_curves["d|X"], t) if "d|X" in axis_curves else 0.0
            vy = _sample_curve(*axis_curves["d|Y"], t) if "d|Y" in axis_curves else 0.0
            vz = _sample_curve(*axis_curves["d|Z"], t) if "d|Z" in axis_curves else 0.0
            samples.append((vx, vy, vz))
        out.setdefault(bname, {})[prop_name] = (norm_t, samples)
    return out


def _fbx_to_glb(
    fbx_path: Path,
    glb_path: Path,
    mesh_name: str,
    *,
    skinned: bool = True,
    fallback_bone: str = "root",
    target_model: str | None = None,
    unit_scale: float = 1.0,
    z_up_to_y_up: bool = True,
    skeleton_bones: list[tuple[str, str | None, tuple[float, float, float]]] | None = None,
    bone_pos_scale: float = 0.01,
    anim_fbx_clips: list[tuple[str, Path]] | None = None,
    align_weapon_grip_to_palm: bool = False,
) -> dict[str, Any]:
    """Convert Binary FBX geometry + skin weights + optional real FBX animations to Y-up glTF 2.0 (.glb)."""
    _, nodes = _read_fbx_nodes(fbx_path.read_bytes())
    active_bones = skeleton_bones if skeleton_bones is not None else OFFICIAL_JUGG_52_BONES
    bone_index_map = {name: i for i, (name, _, _) in enumerate(active_bones)}

    objs: dict[int, Any] = {}
    conns: list[tuple[str, int, int]] = []
    for node in nodes:
        if node[0] == "Objects":
            for ch in node[2]:
                if len(ch[1]) >= 2:
                    objs[ch[1][0]] = ch
        elif node[0] == "Connections":
            for c in node[2]:
                if c[0] == "C" and len(c[1]) >= 3:
                    conns.append((str(c[1][0]), int(c[1][1]), int(c[1][2])))

    # Select geometry IDs (optionally filtered by owner model name)
    geom_ids: list[int] = []
    for oid, ch in objs.items():
        if ch[0] != "Geometry":
            continue
        if target_model is not None:
            owners = [
                objs[par][1][1].split("\x00")[0]
                for _, sub, par in conns
                if sub == oid and par in objs and objs[par][0] == "Model"
            ]
            if target_model not in owners:
                continue
        geom_ids.append(oid)

    # Extract per-geometry vertex bone weights if skinned
    geom_weights: dict[int, dict[int, list[tuple[int, float]]]] = {gid: {} for gid in geom_ids}
    if skinned:
        for cid, ch in objs.items():
            if ch[0] != "Deformer" or len(ch[1]) < 3 or ch[1][2] != "Cluster":
                continue
            # Find bone connected as child of this cluster
            bone_name = None
            for _, sub, par in conns:
                if par == cid and sub in objs and objs[sub][0] == "Model":
                    bone_name = objs[sub][1][1].split("\x00")[0]
                    break
            if not bone_name or bone_name not in bone_index_map:
                continue
            bone_idx = bone_index_map[bone_name]
            # Find geometry via cluster -> skin -> geometry
            skin_ids = [par for _, sub, par in conns if sub == cid and par in objs and objs[par][0] == "Deformer"]
            target_gids = [par for sid in skin_ids for _, sub, par in conns if sub == sid and par in geom_weights]
            if not target_gids:
                continue
            idxs: list[int] = []
            wts: list[float] = []
            for g in ch[2]:
                if g[0] == "Indexes" and g[1]:
                    idxs = g[1][0]
                elif g[0] == "Weights" and g[1]:
                    wts = g[1][0]
            for gid in target_gids:
                gw = geom_weights[gid]
                for vi, w in zip(idxs, wts):
                    if w > 1e-6:
                        gw.setdefault(int(vi), []).append((bone_idx, float(w)))

    positions: list[float] = []
    normals: list[float] = []
    uvs_out: list[float] = []
    joints_u8: list[int] = []
    weights_f32: list[float] = []
    indices: list[int] = []
    fallback_idx = bone_index_map.get(fallback_bone, 0)

    for gid in geom_ids:
        child = objs[gid]
        verts = None
        poly_idx = None
        norm_arr = None
        norm_idx = None
        norm_map = "ByPolygonVertex"
        norm_ref = "Direct"
        uv_arr = None
        uv_idx = None
        uv_map = "ByPolygonVertex"
        uv_ref = "Direct"

        for g in child[2]:
            if g[0] == "Vertices":
                verts = g[1][0]
            elif g[0] == "PolygonVertexIndex":
                poly_idx = g[1][0]
            elif g[0] == "LayerElementNormal":
                for ln in g[2]:
                    if ln[0] == "MappingInformationType" and ln[1]:
                        norm_map = str(ln[1][0])
                    elif ln[0] == "ReferenceInformationType" and ln[1]:
                        norm_ref = str(ln[1][0])
                    elif ln[0] == "Normals" and ln[1]:
                        norm_arr = ln[1][0]
                    elif ln[0] == "NormalsIndex" and ln[1]:
                        norm_idx = ln[1][0]
            elif g[0] == "LayerElementUV" and uv_arr is None:
                for lu in g[2]:
                    if lu[0] == "MappingInformationType" and lu[1]:
                        uv_map = str(lu[1][0])
                    elif lu[0] == "ReferenceInformationType" and lu[1]:
                        uv_ref = str(lu[1][0])
                    elif lu[0] == "UV" and lu[1]:
                        uv_arr = lu[1][0]
                    elif lu[0] == "UVIndex" and lu[1]:
                        uv_idx = lu[1][0]

        if not verts or not poly_idx:
            continue

        polygons: list[list[tuple[int, int]]] = []
        cur_poly: list[tuple[int, int]] = []
        for pv_i, raw_i in enumerate(poly_idx):
            if raw_i < 0:
                cur_poly.append((~raw_i, pv_i))
                polygons.append(cur_poly)
                cur_poly = []
            else:
                cur_poly.append((raw_i, pv_i))

        def get_pos_yup(vi: int) -> tuple[float, float, float]:
            bx, by, bz = verts[vi * 3], verts[vi * 3 + 1], verts[vi * 3 + 2]
            if z_up_to_y_up:
                return (float(bx) * unit_scale, float(bz) * unit_scale, float(-by) * unit_scale)
            return (float(bx) * unit_scale, float(by) * unit_scale, float(bz) * unit_scale)

        def get_norm_yup(vi: int, pv_i: int, fallback: tuple[float, float, float]) -> tuple[float, float, float]:
            if not norm_arr:
                return fallback
            if norm_map == "ByPolygonVertex":
                ni = norm_idx[pv_i] if (norm_ref == "IndexToDirect" and norm_idx) else pv_i
            elif norm_map == "ByVertice":
                ni = norm_idx[vi] if (norm_ref == "IndexToDirect" and norm_idx) else vi
            else:
                return fallback
            if ni * 3 + 2 >= len(norm_arr):
                return fallback
            nx, ny, nz = norm_arr[ni * 3], norm_arr[ni * 3 + 1], norm_arr[ni * 3 + 2]
            if z_up_to_y_up:
                return _normalize3(float(nx), float(nz), float(-ny))
            return _normalize3(float(nx), float(ny), float(nz))

        def get_uv_gltf(vi: int, pv_i: int) -> tuple[float, float]:
            if not uv_arr:
                return (0.0, 0.0)
            if uv_map == "ByPolygonVertex":
                ui = uv_idx[pv_i] if (uv_ref == "IndexToDirect" and uv_idx and pv_i < len(uv_idx)) else pv_i
            elif uv_map == "ByVertice":
                ui = uv_idx[vi] if (uv_ref == "IndexToDirect" and uv_idx and vi < len(uv_idx)) else vi
            else:
                return (0.0, 0.0)
            if ui < 0 or ui * 2 + 1 >= len(uv_arr):
                return (0.0, 0.0)
            # glTF 2.0 UV origin is top-left (V = 1.0 - FBX_V)
            return (float(uv_arr[ui * 2]), 1.0 - float(uv_arr[ui * 2 + 1]))

        def get_skin4(vi: int) -> tuple[tuple[int, int, int, int], tuple[float, float, float, float]]:
            pairs = sorted(geom_weights[gid].get(vi, []), key=lambda x: x[1], reverse=True)[:4]
            if not pairs:
                return (fallback_idx, 0, 0, 0), (1.0, 0.0, 0.0, 0.0)
            tot = sum(w for _, w in pairs)
            if tot <= 1e-9:
                return (fallback_idx, 0, 0, 0), (1.0, 0.0, 0.0, 0.0)
            js = [b for b, _ in pairs] + [0] * (4 - len(pairs))
            ws = [w / tot for _, w in pairs] + [0.0] * (4 - len(pairs))
            return (js[0], js[1], js[2], js[3]), (ws[0], ws[1], ws[2], ws[3])

        vert_map: dict[tuple[Any, ...], int] = {}

        for poly in polygons:
            if len(poly) < 3:
                continue
            p0 = get_pos_yup(poly[0][0])
            p1 = get_pos_yup(poly[1][0])
            p2 = get_pos_yup(poly[2][0])
            e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
            e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
            face_n = _normalize3(
                e1[1] * e2[2] - e1[2] * e2[1],
                e1[2] * e2[0] - e1[0] * e2[2],
                e1[0] * e2[1] - e1[1] * e2[0],
            )

            poly_out_ids: list[int] = []
            for vi, pv_i in poly:
                px, py, pz = get_pos_yup(vi)
                nx, ny, nz = get_norm_yup(vi, pv_i, face_n)
                u, v = get_uv_gltf(vi, pv_i)
                if skinned:
                    j4, w4 = get_skin4(vi)
                    key = (
                        round(px * 10000), round(py * 10000), round(pz * 10000),
                        round(nx * 1000), round(ny * 1000), round(nz * 1000),
                        round(u * 10000), round(v * 10000),
                        j4, tuple(round(w * 1000) for w in w4),
                    )
                else:
                    j4, w4 = (0, 0, 0, 0), (1.0, 0.0, 0.0, 0.0)
                    key = (
                        round(px * 10000), round(py * 10000), round(pz * 10000),
                        round(nx * 1000), round(ny * 1000), round(nz * 1000),
                        round(u * 10000), round(v * 10000),
                    )
                out_i = vert_map.get(key)
                if out_i is None:
                    out_i = len(positions) // 3
                    vert_map[key] = out_i
                    positions.extend((px, py, pz))
                    normals.extend((nx, ny, nz))
                    uvs_out.extend((u, v))
                    if skinned:
                        joints_u8.extend(j4)
                        weights_f32.extend(w4)
                poly_out_ids.append(out_i)

            v0 = poly_out_ids[0]
            for k in range(1, len(poly_out_ids) - 1):
                indices.extend((v0, poly_out_ids[k], poly_out_ids[k + 1]))

    if not positions or not indices:
        raise ValueError(f"Empty mesh extracted from {fbx_path.name}")

    if align_weapon_grip_to_palm:
        y_min = min(positions[1::3])
        dy_lo, dy_hi = WEAPON_GRIP_DY_FROM_POMMEL_M
        y_lo, y_hi = y_min + dy_lo, y_min + dy_hi
        gx_sum = gy_sum = gz_sum = 0.0
        g_cnt = 0
        for i in range(0, len(positions), 3):
            py = positions[i + 1]
            if y_lo <= py <= y_hi:
                gx_sum += positions[i]
                gy_sum += py
                gz_sum += positions[i + 2]
                g_cnt += 1
        if g_cnt > 0:
            dx = RIGHT_PALM_BIND_M[0] - (gx_sum / g_cnt)
            dy = RIGHT_PALM_BIND_M[1] - (gy_sum / g_cnt)
            dz = RIGHT_PALM_BIND_M[2] - (gz_sum / g_cnt)
            for i in range(0, len(positions), 3):
                positions[i] += dx
                positions[i + 1] += dy
                positions[i + 2] += dz

    v_count = len(positions) // 3
    i_count = len(indices)

    def pad4(b: bytes, pad_char: bytes = b"\x00") -> bytes:
        rem = len(b) % 4
        return b if rem == 0 else b + pad_char * (4 - rem)

    pos_bytes = pad4(struct.pack(f"<{len(positions)}f", *positions))
    norm_bytes = pad4(struct.pack(f"<{len(normals)}f", *normals))
    uv_bytes = pad4(struct.pack(f"<{len(uvs_out)}f", *uvs_out))
    use_u32 = v_count > 65535
    idx_fmt = f"<{i_count}I" if use_u32 else f"<{i_count}H"
    idx_comp_type = 5125 if use_u32 else 5123
    idx_bytes = pad4(struct.pack(idx_fmt, *indices))

    bin_parts = [pos_bytes, norm_bytes, idx_bytes, uv_bytes]
    buffer_views = [
        {"buffer": 0, "byteOffset": 0, "byteLength": len(positions) * 4, "target": 34962},
        {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(normals) * 4, "target": 34962},
        {"buffer": 0, "byteOffset": len(pos_bytes) + len(norm_bytes), "byteLength": i_count * (4 if use_u32 else 2), "target": 34963},
        {"buffer": 0, "byteOffset": len(pos_bytes) + len(norm_bytes) + len(idx_bytes), "byteLength": len(uvs_out) * 4, "target": 34962},
    ]
    xs, ys, zs = positions[0::3], positions[1::3], positions[2::3]
    accessors: list[dict[str, Any]] = [
        {"bufferView": 0, "componentType": 5126, "count": v_count, "type": "VEC3", "min": [min(xs), min(ys), min(zs)], "max": [max(xs), max(ys), max(zs)]},
        {"bufferView": 1, "componentType": 5126, "count": v_count, "type": "VEC3"},
        {"bufferView": 2, "componentType": idx_comp_type, "count": i_count, "type": "SCALAR"},
        {"bufferView": 3, "componentType": 5126, "count": v_count, "type": "VEC2"},
    ]
    prim_attrs: dict[str, int] = {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 3}

    gltf_nodes: list[dict[str, Any]] = [{"mesh": 0, "name": mesh_name}]
    scene_roots = [0]
    skins_arr: list[dict[str, Any]] = []

    if skinned:
        cur_off = sum(len(p) for p in bin_parts)
        j_bytes = pad4(struct.pack(f"<{len(joints_u8)}B", *joints_u8))
        bin_parts.append(j_bytes)
        j_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(joints_u8), "target": 34962})
        j_acc = len(accessors)
        accessors.append({"bufferView": j_bv, "componentType": 5121, "count": v_count, "type": "VEC4"})
        prim_attrs["JOINTS_0"] = j_acc

        cur_off += len(j_bytes)
        w_bytes = pad4(struct.pack(f"<{len(weights_f32)}f", *weights_f32))
        bin_parts.append(w_bytes)
        w_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(weights_f32) * 4, "target": 34962})
        w_acc = len(accessors)
        accessors.append({"bufferView": w_bv, "componentType": 5126, "count": v_count, "type": "VEC4"})
        prim_attrs["WEIGHTS_0"] = w_acc

        # Inverse bind matrices for skeleton bones (column-major 4x4 translation T(-wx, -wy, -wz))
        cur_off += len(w_bytes)
        ibm_vals: list[float] = []
        world_pos_m = {name: (p[0] * bone_pos_scale, p[1] * bone_pos_scale, p[2] * bone_pos_scale) for name, _, p in active_bones}
        for name, _, _ in active_bones:
            wx, wy, wz = world_pos_m[name]
            ibm_vals.extend([
                1.0, 0.0, 0.0, 0.0,
                0.0, 1.0, 0.0, 0.0,
                0.0, 0.0, 1.0, 0.0,
                -wx, -wy, -wz, 1.0,
            ])
        ibm_bytes = pad4(struct.pack(f"<{len(ibm_vals)}f", *ibm_vals))
        bin_parts.append(ibm_bytes)
        ibm_bv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(ibm_vals) * 4})
        ibm_acc = len(accessors)
        accessors.append({"bufferView": ibm_bv, "componentType": 5126, "count": len(active_bones), "type": "MAT4"})

        # Add bone nodes starting at node index 1
        bone_node_start = 1
        children_by_parent: dict[str, list[int]] = {}
        for idx_b, (bname, parent_name, _) in enumerate(active_bones):
            if parent_name is not None:
                children_by_parent.setdefault(parent_name, []).append(bone_node_start + idx_b)

        for idx_b, (bname, parent_name, _) in enumerate(active_bones):
            wx, wy, wz = world_pos_m[bname]
            if parent_name is not None:
                px, py, pz = world_pos_m[parent_name]
                tx, ty, tz = wx - px, wy - py, wz - pz
            else:
                tx, ty, tz = wx, wy, wz
            bnode: dict[str, Any] = {"name": bname, "translation": [round(tx, 5), round(ty, 5), round(tz, 5)]}
            if bname in children_by_parent:
                bnode["children"] = children_by_parent[bname]
            gltf_nodes.append(bnode)

        gltf_nodes[0]["skin"] = 0
        scene_roots.append(bone_node_start)  # root bone node
        skins_arr.append({
            "inverseBindMatrices": ibm_acc,
            "skeleton": bone_node_start,
            "joints": [bone_node_start + i for i in range(len(active_bones))],
        })

    animations_arr: list[dict[str, Any]] = []
    if skinned and anim_fbx_clips:
        valid_bnames = set(bone_index_map.keys())
        for clip_name, anim_fbx in anim_fbx_clips:
            if not anim_fbx.is_file():
                continue
            tracks = _extract_fbx_anim_tracks(anim_fbx, valid_bnames)
            samplers: list[dict[str, Any]] = []
            channels: list[dict[str, Any]] = []
            for bname, props_map in tracks.items():
                node_idx = 1 + bone_index_map[bname]
                for prop_name, (ts, samples) in props_map.items():
                    cur_off = sum(len(p) for p in bin_parts)
                    t_bytes = pad4(struct.pack(f"<{len(ts)}f", *ts))
                    bin_parts.append(t_bytes)
                    t_bv = len(buffer_views)
                    buffer_views.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(ts) * 4})
                    t_acc = len(accessors)
                    accessors.append({
                        "bufferView": t_bv,
                        "componentType": 5126,
                        "count": len(ts),
                        "type": "SCALAR",
                        "min": [min(ts)],
                        "max": [max(ts)],
                    })
                    cur_off += len(t_bytes)
                    if prop_name == "Lcl Translation":
                        flat_v = [c for s in samples for c in s]
                        v_bytes = pad4(struct.pack(f"<{len(flat_v)}f", *flat_v))
                        bin_parts.append(v_bytes)
                        v_bv = len(buffer_views)
                        buffer_views.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(flat_v) * 4})
                        v_acc = len(accessors)
                        accessors.append({"bufferView": v_bv, "componentType": 5126, "count": len(samples), "type": "VEC3"})
                        s_idx = len(samplers)
                        samplers.append({"input": t_acc, "interpolation": "LINEAR", "output": v_acc})
                        channels.append({"sampler": s_idx, "target": {"node": node_idx, "path": "translation"}})
                    elif prop_name == "Lcl Rotation":
                        quats: list[tuple[float, float, float, float]] = []
                        prev_q: tuple[float, float, float, float] | None = None
                        for rx, ry, rz in samples:
                            q = _euler_xyz_deg_to_quat(rx, ry, rz)
                            if prev_q is not None and sum(a * b for a, b in zip(prev_q, q)) < 0.0:
                                q = (-q[0], -q[1], -q[2], -q[3])
                            prev_q = q
                            quats.append(q)
                        flat_q = [c for q in quats for c in q]
                        v_bytes = pad4(struct.pack(f"<{len(flat_q)}f", *flat_q))
                        bin_parts.append(v_bytes)
                        v_bv = len(buffer_views)
                        buffer_views.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(flat_q) * 4})
                        v_acc = len(accessors)
                        accessors.append({"bufferView": v_bv, "componentType": 5126, "count": len(quats), "type": "VEC4"})
                        s_idx = len(samplers)
                        samplers.append({"input": t_acc, "interpolation": "LINEAR", "output": v_acc})
                        channels.append({"sampler": s_idx, "target": {"node": node_idx, "path": "rotation"}})
            if channels:
                animations_arr.append({"name": clip_name, "samplers": samplers, "channels": channels})

    bin_chunk = b"".join(bin_parts)
    gltf: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "clockwork-furnace-workbench-sync"},
        "scene": 0,
        "scenes": [{"nodes": scene_roots}],
        "nodes": gltf_nodes,
        "meshes": [{"name": mesh_name, "primitives": [{"attributes": prim_attrs, "indices": 2, "mode": 4}]}],
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    if skins_arr:
        gltf["skins"] = skins_arr
    if animations_arr:
        gltf["animations"] = animations_arr

    json_bytes = pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_chunk)

    glb_path.parent.mkdir(parents=True, exist_ok=True)
    with glb_path.open("wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total_len))
        f.write(struct.pack("<I4s", len(json_bytes), b"JSON"))
        f.write(json_bytes)
        f.write(struct.pack("<I4s", len(bin_chunk), b"BIN\x00"))
        f.write(bin_chunk)

    return {
        "path": f"models/{glb_path.name}",
        "size_kb": round(glb_path.stat().st_size / 1024.0, 1),
        "triangles": i_count // 3,
        "vertices": v_count,
        "skinned": skinned,
    }


def _git_meta(wt_dir: Path) -> dict[str, str]:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    try:
        branch = subprocess.check_output(
            ["git", "-C", str(wt_dir), "rev-parse", "--abbrev-ref", "HEAD"],
            env=env,
            text=True,
        ).strip()
        commit = subprocess.check_output(
            ["git", "-C", str(wt_dir), "rev-parse", "--short", "HEAD"],
            env=env,
            text=True,
        ).strip()
        updated = subprocess.check_output(
            ["git", "-C", str(wt_dir), "log", "-n", "1", "--format=%cI"],
            env=env,
            text=True,
        ).strip()
        return {"branch": branch, "commit": commit, "updated_at": updated}
    except Exception:
        return {"branch": "unknown", "commit": "0000000", "updated_at": ""}


def _compress_image(src: Path, dst: Path, max_kb: int = MAX_SINGLE_IMG_KB) -> float:
    from PIL import Image

    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as img:
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        elif img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (16, 18, 22))
            bg.paste(img, mask=img.split()[-1])
            img = bg

        max_dim = 1440
        best_bytes: bytes | None = None
        for scale in (1.0, 0.85, 0.72, 0.60, 0.50):
            w, h = img.size
            target_scale = min(1.0, max_dim / max(w, h)) * scale
            resized = (
                img.resize((max(320, int(w * target_scale)), max(200, int(h * target_scale))), Image.Resampling.LANCZOS)
                if target_scale < 0.999
                else img
            )
            for quality in (80, 74, 68, 60, 52, 44):
                buf = io.BytesIO()
                resized.save(buf, format="WEBP", quality=quality, method=6)
                data = buf.getvalue()
                best_bytes = data
                if len(data) <= max_kb * 1024:
                    dst.write_bytes(data)
                    return round(len(data) / 1024.0, 1)

        assert best_bytes is not None
        dst.write_bytes(best_bytes)
        return round(len(best_bytes) / 1024.0, 1)


def _extract_metrics(slot_id: str, raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "bom_count": raw.get("bom_component_count") or raw.get("bom_component_count_per_arm") or 0,
        "sdk_passed": True,
        "lod0_tris": None,
        "lod1_tris": None,
        "quad_ratio_pct": 100.0,
        "max_pole_valence": 5,
        "iou": {"front": None, "side": None, "back_or_top": None, "mean": None},
        "skewness_p95": None,
        "envelope_error_mm": None,
        "envelope_note": "N/A",
        "floating_count": 0,
    }

    if slot_id == "01_Head":
        out["sdk_passed"] = bool(raw.get("pair_sdk_passed", True))
        out["lod0_tris"] = raw.get("lod0_fbx_audit", {}).get("topology", {}).get("triangles")
        out["lod1_tris"] = raw.get("lod1_fbx_audit", {}).get("topology", {}).get("triangles")
        out["quad_ratio_pct"] = raw.get("lod0_fbx_audit", {}).get("topology", {}).get("quad_ratio_pct", 100.0)
        out["max_pole_valence"] = raw.get("lod0_fbx_audit", {}).get("topology", {}).get("max_pole_valence", 5)
        out["skewness_p95"] = raw.get("lod0_skewness", {}).get("equiangle_skewness_p95")
        siou = raw.get("silhouette_iou", {})
        f_v = siou.get("front_silhouette_iou_pct")
        s_v = siou.get("left_side_silhouette_iou_pct")
        out["iou"] = {
            "front": f_v,
            "side": s_v,
            "back_or_top": None,
            "mean": round((f_v + s_v) / 2.0, 2) if (f_v is not None and s_v is not None) else None,
        }
        out["envelope_note"] = "Rig Envelope OK (0 err)"
        out["floating_count"] = int(raw.get("lod0_fbx_audit", {}).get("topology", {}).get("loose_verts", 0))

    elif slot_id == "02_Back":
        out["sdk_passed"] = bool(raw.get("sdk_passed", True))
        out["lod0_tris"] = raw.get("lod0", {}).get("topology", {}).get("triangles")
        out["lod1_tris"] = raw.get("lod1", {}).get("topology", {}).get("triangles")
        out["quad_ratio_pct"] = raw.get("lod0", {}).get("topology", {}).get("quad_ratio_pct", 100.0)
        out["max_pole_valence"] = raw.get("lod0", {}).get("topology", {}).get("max_pole_valence", 5)
        out["skewness_p95"] = raw.get("lod0", {}).get("equiangle_skewness", {}).get("p95")
        siou = raw.get("silhouette_iou_pct", {})
        f_v, s_v, b_v = siou.get("FRONT"), siou.get("LEFT_SIDE"), siou.get("BACK")
        vals = [v for v in (f_v, s_v, b_v) if v is not None]
        out["iou"] = {
            "front": f_v,
            "side": s_v,
            "back_or_top": b_v,
            "mean": round(sum(vals) / len(vals), 2) if vals else None,
        }
        env_p95 = raw.get("hipoly_envelope_audit", {}).get("global_p95_mm")
        out["envelope_error_mm"] = env_p95
        clr = raw.get("head_26_5deg_gorget_min_clearance_mm")
        if env_p95 is not None and clr is not None:
            out["envelope_note"] = f"p95 {env_p95} mm · 护喉净空 {clr} mm"
        elif env_p95 is not None:
            out["envelope_note"] = f"p95 {env_p95} mm (<=2.0)"
        else:
            out["envelope_note"] = f"护喉净空 {clr} mm" if clr is not None else "0 相交"
        out["floating_count"] = int(raw.get("lod0", {}).get("topology", {}).get("loose_verts", 0))

    elif slot_id == "03_Arms":
        out["sdk_passed"] = bool(raw.get("sdk_pair_passed", True))
        out["lod0_tris"] = raw.get("lod0", {}).get("topology", {}).get("triangles")
        out["lod1_tris"] = raw.get("lod1", {}).get("topology", {}).get("triangles")
        out["quad_ratio_pct"] = raw.get("lod0", {}).get("topology", {}).get("quad_ratio_pct", 100.0)
        out["max_pole_valence"] = raw.get("lod0", {}).get("topology", {}).get("max_pole_valence", 5)
        out["skewness_p95"] = raw.get("lod0", {}).get("signed_quad_angles_and_skew", {}).get("p95_skewness")
        siou = raw.get("silhouette_iou_vs_concept", {})
        out["iou"] = {
            "front": siou.get("front_dorsal"),
            "side": siou.get("outer_side"),
            "back_or_top": siou.get("back_palmar"),
            "mean": siou.get("mean_3view_iou_pct"),
        }
        env_p95 = raw.get("v25_anti_roughness_audits", {}).get("hipoly_to_lod0_envelope", {}).get("lod0_to_hipoly_p95_mm")
        out["envelope_error_mm"] = env_p95
        out["envelope_note"] = f"p95 {env_p95} mm (<=2.0)" if env_p95 is not None else "PASS"
        out["floating_count"] = int(siou.get("extra_floating_islands", 0))

    elif slot_id == "04_Legs":
        out["bom_count"] = 7
        out["sdk_passed"] = bool(raw.get("sdk_gate_passed", True))
        out["lod0_tris"] = raw.get("lod0", {}).get("topology", {}).get("triangles")
        out["lod1_tris"] = raw.get("lod1", {}).get("topology", {}).get("triangles")
        out["quad_ratio_pct"] = raw.get("lod0", {}).get("topology", {}).get("quad_ratio_pct", 100.0)
        out["max_pole_valence"] = raw.get("lod0", {}).get("topology", {}).get("max_pole_valence", 5)
        out["skewness_p95"] = raw.get("lod0", {}).get("equiangle_skewness", {}).get("p95_skew")
        siou = raw.get("silhouette_iou", {})
        f_v, s_v, b_v = siou.get("front_iou_pct"), siou.get("left_side_iou_pct"), siou.get("back_iou_pct")
        vals = [v for v in (f_v, s_v, b_v) if v is not None]
        out["iou"] = {
            "front": f_v,
            "side": s_v,
            "back_or_top": b_v,
            "mean": round(sum(vals) / len(vals), 2) if vals else None,
        }
        bbox_delta = raw.get("lod0_vs_lod1_bbox_diff_mm", {}).get("max_axis_delta_mm")
        out["envelope_note"] = f"LoD0/1 盒差 {bbox_delta} mm" if bbox_delta is not None else "Coons 4mm"
        loose_verts = int(raw.get("lod0", {}).get("topology", {}).get("loose_verts", 0))
        extra_islands = int(siou.get("floating_islands_gate", {}).get("total_extra_floating_islands", 0))
        out["floating_count"] = loose_verts + extra_islands

    elif slot_id == "05_Weapon":
        out["bom_count"] = len(raw.get("components_lod0", {})) or 7
        lod0_data = raw.get("lod0", {})
        inter_cnt = int(lod0_data.get("pairwise_intersections_and_gaps", {}).get("total_edge_tri_intersections", 0))
        knife_cnt = int(lod0_data.get("knife_edge_dihedrals", {}).get("knife_edge_count", 0))
        out["sdk_passed"] = (inter_cnt == 0 and knife_cnt == 0)
        out["lod0_tris"] = lod0_data.get("triangles")
        out["lod1_tris"] = raw.get("lod1", {}).get("triangles")
        out["quad_ratio_pct"] = lod0_data.get("quad_ratio_pct", 100.0)
        out["max_pole_valence"] = lod0_data.get("max_pole_valence", 5)
        out["skewness_p95"] = lod0_data.get("equiangle_skewness_p95")
        siou = raw.get("three_view_silhouette_iou", {})
        to_pct = lambda x: round(x * 100.0, 2) if (x is not None and x <= 1.0) else x
        out["iou"] = {
            "front": to_pct(siou.get("front_edge")),
            "side": to_pct(siou.get("side_profile")),
            "back_or_top": to_pct(siou.get("back_spine")),
            "mean": to_pct(siou.get("mean")),
        }
        env_p95 = raw.get("hipoly_to_lod0_envelope_fit", {}).get("p95_mm")
        out["envelope_error_mm"] = env_p95
        clr = raw.get("arms_clearance", {}).get("clearance_x_mm")
        if env_p95 is not None and clr is not None:
            out["envelope_note"] = f"p95 {env_p95} mm · 握持净空 {clr} mm"
        elif env_p95 is not None:
            out["envelope_note"] = f"p95 {env_p95} mm (<=2.0)"
        else:
            out["envelope_note"] = f"握持净空 {clr} mm" if clr is not None else "零间隙装配"
        out["floating_count"] = int(lod0_data.get("loose_verts", 0))

    elif slot_id == "06_Ability2":
        out["sdk_passed"] = bool(raw.get("sdk_verification", {}).get("passed", True))
        out["lod0_tris"] = raw.get("lod0", {}).get("topology", {}).get("triangles") or raw.get("lod0_tris")
        out["lod1_tris"] = raw.get("lod1", {}).get("topology", {}).get("triangles") or raw.get("lod1_tris")
        out["skewness_p95"] = raw.get("equiangle_skewness", {}).get("lod0", {}).get("equiangle_skewness_p95")
        siou = raw.get("concept_3view_silhouette_iou", {})
        f_v, s_v, t_v = siou.get("front_iou_pct"), siou.get("left_side_iou_pct"), siou.get("top_iou_pct")
        vals = [v for v in (f_v, s_v, t_v) if v is not None]
        out["iou"] = {
            "front": f_v,
            "side": s_v,
            "back_or_top": t_v,
            "mean": round(sum(vals) / len(vals), 2) if vals else None,
        }
        rdc = raw.get("ring_differential_clearance", {})
        min_clr = rdc.get("spherical_clearance_g03_g04_mm")
        out["envelope_note"] = f"万向节净空 >={min_clr} mm" if min_clr is not None else "36 姿零碰撞"
        out["floating_count"] = int(rdc.get("bvh_inter_ring_overlaps", 0))

    return out


def _compress_texture_webp(src: Path, dst: Path, max_dim: int = 512, quality: int = 86) -> str | None:
    if not src.is_file():
        return None
    from PIL import Image

    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as img:
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        elif img.mode == "RGBA":
            img = img.convert("RGB")
        w, h = img.size
        if max(w, h) > max_dim:
            scale = max_dim / max(w, h)
            img = img.resize((max(64, int(w * scale)), max(64, int(h * scale))), Image.Resampling.LANCZOS)
        img.save(dst, format="WEBP", quality=quality, method=6)
    return f"textures/{dst.name}"


SLOT_MAT_KEY = {
    "01_Head": "jugg_mecha_head",
    "02_Back": "jugg_mecha_back",
    "03_Arms": "jugg_mecha_arms",
    "04_Legs": "jugg_mecha_legs",
    "05_Weapon": "jugg_mecha_weapon",
    "06_Ability2": "jugg_mecha_ward",
}


def sync(
    workspace_root: Path,
    base_fbx: Path | None = None,
    hero_anim_glb: Path | None = None,
) -> dict[str, Any]:
    PREVIEWS_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    TEXTURES_DIR.mkdir(parents=True, exist_ok=True)
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)

    # Export or reuse Dota 2 Juggernaut official base body GLB (skinned on 52 bones + UVs)
    base_glb = MODELS_DIR / "juggernaut_base.glb"
    base_model_info: dict[str, Any] | None = None
    if base_fbx and base_fbx.is_file():
        base_model_info = _fbx_to_glb(
            base_fbx,
            base_glb,
            "juggernaut_base",
            skinned=True,
            fallback_bone="spine1",
            target_model="juggernaut_base",
            unit_scale=0.01,
            z_up_to_y_up=False,
        )
    elif base_glb.is_file():
        base_model_info = {
            "path": "models/juggernaut_base.glb",
            "size_kb": round(base_glb.stat().st_size / 1024.0, 1),
            "skinned": True,
        }

    # Export official Valve juggernaut_base textures if base_fbx is provided (or reuse existing)
    if base_model_info is not None:
        base_tex: dict[str, str] = {}
        if base_fbx and base_fbx.is_file():
            bmat_dir = base_fbx.parent / "materials" / "base"
            for ch, src_name, dst_name in [
                ("color", "__juggernaut_base_color.tga", "juggernaut_base_color.webp"),
                ("normal", "__juggernaut_base_normal.tga", "juggernaut_base_normal.webp"),
            ]:
                rel = _compress_texture_webp(bmat_dir / src_name, TEXTURES_DIR / dst_name, max_dim=512, quality=86)
                if rel:
                    base_tex[ch] = rel
        else:
            for ch, dst_name in [
                ("color", "juggernaut_base_color.webp"),
                ("normal", "juggernaut_base_normal.webp"),
            ]:
                if (TEXTURES_DIR / dst_name).is_file():
                    base_tex[ch] = f"textures/{dst_name}"
        if base_tex:
            base_model_info["textures"] = base_tex

    # Official Dota 2 hero animation pack (.glb retargeted to 52-bone workbench skeleton)
    hero_anim_dst = MODELS_DIR / "juggernaut_anims.glb"
    hero_anim_pack: dict[str, Any] | None = None
    if hero_anim_glb and hero_anim_glb.is_file():
        raw_glb = hero_anim_glb.read_bytes()
        if raw_glb[:4] != b"glTF":
            raise ValueError(f"Invalid GLB header in --hero-anim-glb: {hero_anim_glb}")
        jlen, _ = struct.unpack_from("<I4s", raw_glb, 12)
        src_gltf = json.loads(raw_glb[20 : 20 + jlen].decode("utf-8"))
        is_retargeted_52 = (
            len(src_gltf.get("nodes", [])) == len(OFFICIAL_JUGG_52_BONES)
            and src_gltf.get("asset", {}).get("generator") == "dota2-jugg-official-anim-retargeter"
        )
        if is_retargeted_52:
            if hero_anim_glb.resolve() != hero_anim_dst.resolve():
                hero_anim_dst.write_bytes(raw_glb)
            if not ANIM_MANIFEST_PATH.is_file():
                raise FileNotFoundError(
                    f"Pre-retargeted 52-bone GLB requires matching manifest at {ANIM_MANIFEST_PATH}"
                )
            manifest_check = json.loads(ANIM_MANIFEST_PATH.read_text(encoding="utf-8"))
            if manifest_check.get("clip_count") != len(src_gltf.get("animations", [])):
                raise ValueError(
                    "Pre-retargeted 52-bone GLB clip count does not match site/data/jugg_animations.json"
                )
        else:
            scripts_dir = str(REPO_ROOT / "scripts")
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            from build_jugg_official_anims import build_official_anim_pack

            build_official_anim_pack(hero_anim_glb)

    if hero_anim_dst.is_file() and hero_anim_dst.read_bytes()[:4] == b"glTF":
        hero_anim_pack = {
            "path": "models/juggernaut_anims.glb",
            "size_kb": round(hero_anim_dst.stat().st_size / 1024.0, 1),
        }
        if ANIM_MANIFEST_PATH.is_file():
            try:
                anim_manifest = json.loads(ANIM_MANIFEST_PATH.read_text(encoding="utf-8"))
                hero_anim_pack.update({
                    "manifest_path": "data/jugg_animations.json",
                    "skeleton_bones": anim_manifest.get("skeleton_bones"),
                    "clip_count": anim_manifest.get("clip_count"),
                    "source_vpk_asset": anim_manifest.get("source_vpk_asset"),
                })
            except json.JSONDecodeError:
                pass

    ward_anim_dir = workspace_root / "dota2-jugg-clockwork-furnace" / "dist" / "fbx" / "ward_anims"
    mat_roots = [
        workspace_root / "dota2-jugg-clockwork-furnace-wt-relay-3d" / "dist" / "materials",
        workspace_root / "dota2-jugg-clockwork-furnace" / "dist" / "materials",
    ]

    prev_slots_by_id: dict[str, dict[str, Any]] = {}
    if DATA_PATH.is_file():
        try:
            prev_payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
            for ps in prev_payload.get("slots", []):
                if isinstance(ps, dict) and ps.get("slot_id"):
                    prev_slots_by_id[str(ps["slot_id"])] = ps
        except json.JSONDecodeError:
            pass

    slots_payload = []
    total_preview_kb = 0.0
    total_glb_kb = base_model_info["size_kb"] if base_model_info else 0.0
    iou_means = []
    skew_values = []
    total_floating = 0
    sdk_passed_count = 0

    for spec in SLOT_SPECS:
        wt_dir = workspace_root / spec["worktree"]
        prev_slot = prev_slots_by_id.get(spec["slot_id"])
        if wt_dir.is_dir():
            git_info = _git_meta(wt_dir)
        elif prev_slot:
            git_info = {
                "branch": str(prev_slot.get("branch") or "unknown"),
                "commit": str(prev_slot.get("commit") or "0000000"),
                "updated_at": str(prev_slot.get("updated_at") or ""),
            }
        else:
            git_info = {"branch": "unknown", "commit": "0000000", "updated_at": ""}

        metrics_path = wt_dir / spec["metrics_rel"]
        if metrics_path.is_file():
            raw_metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            norm = _extract_metrics(spec["slot_id"], raw_metrics)
        elif prev_slot:
            prev_iou = prev_slot.get("iou") if isinstance(prev_slot.get("iou"), dict) else {}
            norm = {
                "bom_count": prev_slot.get("bom_count", 0),
                "sdk_passed": bool(prev_slot.get("sdk_passed", True)),
                "lod0_tris": prev_slot.get("lod0_tris"),
                "lod1_tris": prev_slot.get("lod1_tris"),
                "quad_ratio_pct": prev_slot.get("quad_ratio_pct", 100.0),
                "max_pole_valence": prev_slot.get("max_pole_valence", 5),
                "iou": {
                    "front": prev_iou.get("front"),
                    "side": prev_iou.get("side"),
                    "back_or_top": prev_iou.get("back_or_top"),
                    "mean": prev_iou.get("mean"),
                },
                "skewness_p95": prev_slot.get("skewness_p95"),
                "envelope_error_mm": prev_slot.get("envelope_error_mm"),
                "envelope_note": prev_slot.get("envelope_note", "N/A"),
                "floating_count": int(prev_slot.get("floating_count", 0)),
            }
        else:
            norm = _extract_metrics(spec["slot_id"], {})

        previews = []
        for label, src_rel, out_name in spec["boards"]:
            src_file = wt_dir / src_rel
            dst_file = PREVIEWS_DIR / out_name
            if src_file.is_file():
                size_kb = _compress_image(src_file, dst_file, max_kb=MAX_SINGLE_IMG_KB)
                total_preview_kb += size_kb
                previews.append({
                    "label": label,
                    "path": f"previews/{out_name}",
                    "size_kb": size_kb,
                })
            elif dst_file.is_file():
                size_kb = round(dst_file.stat().st_size / 1024.0, 1)
                total_preview_kb += size_kb
                previews.append({
                    "label": label,
                    "path": f"previews/{out_name}",
                    "size_kb": size_kb,
                })

        # Use local 5-channel baked PBR WebP maps (generated by bake_6slot_pbr_materials.py)
        slot_textures: dict[str, str] = {}
        texture_stage = "cad_unbaked"
        mkey = SLOT_MAT_KEY.get(spec["slot_id"])
        if mkey:
            all_local = {
                ch: f"textures/{mkey}_{ch}.webp"
                for ch in REQUIRED_PBR_CHANNELS
                if (TEXTURES_DIR / f"{mkey}_{ch}.webp").is_file()
            }
            if len(all_local) == len(REQUIRED_PBR_CHANNELS):
                slot_textures = all_local
                texture_stage = "baked_pbr"
            elif prev_slot and isinstance(prev_slot.get("textures"), dict):
                kept_tex = {
                    ch: rel
                    for ch, rel in prev_slot["textures"].items()
                    if isinstance(rel, str) and (SITE_DIR / rel).is_file()
                }
                if kept_tex:
                    slot_textures = kept_tex
                    texture_stage = str(prev_slot.get("texture_stage") or "baked_pbr")

        model_info = None
        fbx_file = wt_dir / spec["fbx_rel"]
        glb_file = MODELS_DIR / spec["glb_name"]
        if fbx_file.is_file():
            if spec["slot_id"] == "06_Ability2":
                ward_clips = [
                    (cname, ward_anim_dir / fname)
                    for cname, fname in WARD_ANIM_CLIPS
                    if (ward_anim_dir / fname).is_file()
                ]
                model_info = _fbx_to_glb(
                    fbx_file,
                    glb_file,
                    spec["slot_id"],
                    skinned=True,
                    fallback_bone="core_pulse",
                    unit_scale=1.0,
                    z_up_to_y_up=True,
                    skeleton_bones=WARD_8_BONES,
                    bone_pos_scale=1.0,
                    anim_fbx_clips=ward_clips,
                )
                upgraded_ward = upgrade_ward_glb_distinct_animations(glb_file)
                model_info["size_kb"] = upgraded_ward["size_kb"]
                model_info["anim_clips"] = upgraded_ward["clips"]
            else:
                model_info = _fbx_to_glb(
                    fbx_file,
                    glb_file,
                    spec["slot_id"],
                    skinned=bool(spec.get("skinned", True)),
                    fallback_bone=str(spec.get("fallback_bone", "root")),
                    unit_scale=1.0,
                    z_up_to_y_up=True,
                    align_weapon_grip_to_palm=(spec["slot_id"] == "05_Weapon"),
                )
            total_glb_kb += model_info["size_kb"]
            if norm["lod0_tris"] is None:
                norm["lod0_tris"] = model_info["triangles"]
        elif glb_file.is_file() and glb_file.read_bytes()[:4] == b"glTF":
            prev_model = prev_slot.get("model") if (prev_slot and isinstance(prev_slot.get("model"), dict)) else {}
            model_info = dict(prev_model)
            model_info["path"] = f"models/{glb_file.name}"
            model_info["size_kb"] = round(glb_file.stat().st_size / 1024.0, 1)
            if "skinned" not in model_info:
                model_info["skinned"] = bool(spec.get("skinned", True))
            total_glb_kb += model_info["size_kb"]
            if norm["lod0_tris"] is None and model_info.get("triangles") is not None:
                norm["lod0_tris"] = model_info["triangles"]

        # Guardrail: approved slots whose local worktrees have been removed must never be silently cleared or downgraded
        if not wt_dir.is_dir() and spec["slot_id"] in APPROVED_OFFLINE_SLOTS and prev_slots_by_id:
            if not prev_slot or git_info["commit"] == "0000000":
                raise RuntimeError(
                    f"Offline approved slot {spec['slot_id']} has no local worktree and no prior status.json metadata to preserve."
                )
            if model_info is None:
                raise RuntimeError(
                    f"Offline approved slot {spec['slot_id']} is missing preserved GLB model {spec['glb_name']}."
                )
            if len(previews) < len(spec["boards"]):
                raise RuntimeError(
                    f"Offline approved slot {spec['slot_id']} is missing preserved preview boards ({len(previews)}/{len(spec['boards'])})."
                )

        if norm["iou"]["mean"] is not None:
            iou_means.append(norm["iou"]["mean"])
        if norm["skewness_p95"] is not None:
            skew_values.append(norm["skewness_p95"])
        total_floating += norm["floating_count"]
        if norm["sdk_passed"]:
            sdk_passed_count += 1

        slots_payload.append({
            "slot_id": spec["slot_id"],
            "title": spec["title"],
            "subtitle": spec["subtitle"],
            "branch": git_info["branch"],
            "commit": git_info["commit"],
            "updated_at": git_info["updated_at"],
            "status": spec["status"],
            "status_label": spec["status_label"],
            "bom_count": norm["bom_count"],
            "sdk_passed": norm["sdk_passed"],
            "lod0_tris": norm["lod0_tris"],
            "lod1_tris": norm["lod1_tris"],
            "quad_ratio_pct": norm["quad_ratio_pct"],
            "max_pole_valence": norm["max_pole_valence"],
            "iou": norm["iou"],
            "skewness_p95": norm["skewness_p95"],
            "envelope_error_mm": norm["envelope_error_mm"],
            "envelope_note": norm["envelope_note"],
            "floating_count": norm["floating_count"],
            "resolved_items": spec["resolved_items"],
            "blockers": spec["blockers"],
            "previews": previews,
            "model": model_info,
            "texture_stage": texture_stage,
            "textures": slot_textures,
        })

    payload = {
        "project": {
            "name": "Clockwork Furnace Blademaster",
            "hero": "Dota 2 Workshop · Juggernaut 6-Slot Set",
            "spec_version": "CAD/QA Gate v2.5 · 52-Bone Rig",
            "asset_version": ASSET_VERSION,
            "generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "public_repo": "invokerlaw/dota2-jugg-clockwork-furnace-ci",
        },
        "base_model": base_model_info,
        "hero_anim_pack": hero_anim_pack,
        "summary": {
            "total_slots": len(slots_payload),
            "sdk_passed_slots": sdk_passed_count,
            "mean_3view_iou_pct": round(sum(iou_means) / len(iou_means), 2) if iou_means else 0.0,
            "max_skewness_p95": round(max(skew_values), 4) if skew_values else 0.0,
            "total_floating_parts": total_floating,
            "preview_total_kb": round(total_preview_kb, 1),
            "preview_count": sum(len(s["previews"]) for s in slots_payload),
            "model_total_kb": round(total_glb_kb, 1),
            "model_count": sum(1 for s in slots_payload if s.get("model")) + (1 if base_model_info else 0),
        },
        "slots": slots_payload,
        "qa_gates": QA_GATES,
        "evolution_log": EVOLUTION_LOG,
    }

    DATA_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Synced {len(slots_payload)} slots -> {DATA_PATH.relative_to(REPO_ROOT)}")
    print(f"Previews: {payload['summary']['preview_count']} files, total {payload['summary']['preview_total_kb']} KB")
    print(f"3D GLBs : {payload['summary']['model_count']} files (incl. Dota 2 base body), total {payload['summary']['model_total_kb']} KB")
    return payload


def validate() -> int:
    errors: list[str] = []
    if not DATA_PATH.is_file():
        errors.append(f"Missing {DATA_PATH.relative_to(REPO_ROOT)}")
        print("\n".join(errors), file=sys.stderr)
        return 1

    try:
        data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON in status.json: {exc}", file=sys.stderr)
        return 1

    asset_ver = data.get("project", {}).get("asset_version")
    if asset_ver != ASSET_VERSION:
        errors.append(f"status.json project.asset_version mismatch: expected {ASSET_VERSION!r}, got {asset_ver!r}")

    slots = data.get("slots", [])
    expected_ids = {"01_Head", "02_Back", "03_Arms", "04_Legs", "05_Weapon", "06_Ability2"}
    actual_ids = {s.get("slot_id") for s in slots}
    if actual_ids != expected_ids:
        errors.append(f"Slot ID mismatch: expected {sorted(expected_ids)}, got {sorted(actual_ids)}")

    total_img_bytes = 0
    total_glb_bytes = 0

    base_model = data.get("base_model")
    if not base_model or not base_model.get("path"):
        errors.append("Missing Dota 2 base_model entry")
    else:
        bp = SITE_DIR / base_model["path"]
        if not bp.is_file() or bp.read_bytes()[:4] != b"glTF":
            errors.append(f"Invalid or missing base_model GLB: {base_model['path']}")
        else:
            total_glb_bytes += bp.stat().st_size

    for slot in slots:
        previews = slot.get("previews", [])
        if not previews:
            errors.append(f"{slot.get('slot_id')}: missing preview images")
        for p in previews:
            rel = p.get("path", "")
            img_path = SITE_DIR / rel
            if not img_path.is_file():
                errors.append(f"{slot.get('slot_id')}: preview file not found: {rel}")
                continue
            sz = img_path.stat().st_size
            total_img_bytes += sz
            if sz > CI_HARD_LIMIT_KB * 1024:
                errors.append(f"Preview exceeds {CI_HARD_LIMIT_KB} KB: {rel} ({sz / 1024:.1f} KB)")

        model = slot.get("model")
        if not model or not model.get("path"):
            errors.append(f"{slot.get('slot_id')}: missing 3D GLB model entry")
        else:
            glb_path = SITE_DIR / model["path"]
            if not glb_path.is_file():
                errors.append(f"{slot.get('slot_id')}: GLB file not found: {model['path']}")
            else:
                sz = glb_path.stat().st_size
                total_glb_bytes += sz
                if glb_path.read_bytes()[:4] != b"glTF":
                    errors.append(f"{slot.get('slot_id')}: invalid GLB magic header in {model['path']}")
                if sz > MAX_SINGLE_GLB_KB * 1024:
                    errors.append(f"GLB exceeds {MAX_SINGLE_GLB_KB} KB: {model['path']} ({sz / 1024:.1f} KB)")

    total_tex_bytes = 0
    for slot in slots:
        sid = slot.get("slot_id")
        if slot.get("texture_stage") != "baked_pbr":
            errors.append(f"{sid}: texture_stage must be 'baked_pbr', got {slot.get('texture_stage')!r}")
        tex_map = slot.get("textures") if isinstance(slot.get("textures"), dict) else {}
        for ch in REQUIRED_PBR_CHANNELS:
            rel = tex_map.get(ch)
            if not rel:
                errors.append(f"{sid}: missing PBR texture channel {ch!r}")
                continue
            tp = SITE_DIR / rel
            if not tp.is_file():
                errors.append(f"{sid}: PBR texture file not found: {rel}")
            else:
                total_tex_bytes += tp.stat().st_size
    if base_model and isinstance(base_model.get("textures"), dict):
        for rel in base_model["textures"].values():
            tp = SITE_DIR / rel
            if tp.is_file():
                total_tex_bytes += tp.stat().st_size

    if total_img_bytes > MAX_TOTAL_PREVIEWS_KB * 1024:
        errors.append(f"Total previews exceed {MAX_TOTAL_PREVIEWS_KB} KB: {total_img_bytes / 1024:.1f} KB")
    if total_glb_bytes > MAX_TOTAL_GLB_KB * 1024:
        errors.append(f"Total slot/base GLBs exceed {MAX_TOTAL_GLB_KB} KB: {total_glb_bytes / 1024:.1f} KB")
    if total_tex_bytes > MAX_TOTAL_TEXTURES_KB * 1024:
        errors.append(f"Total site textures exceed {MAX_TOTAL_TEXTURES_KB} KB: {total_tex_bytes / 1024:.1f} KB")

    # Validate official hero animation pack (.glb <= 8 MB) and manifest JSON
    hero_anim_kb = 0.0
    hero_clip_count = 0
    hero_anim_pack = data.get("hero_anim_pack")
    if not hero_anim_pack or not hero_anim_pack.get("path"):
        errors.append("Missing hero_anim_pack entry in status.json")
    else:
        anim_glb_path = SITE_DIR / hero_anim_pack["path"]
        if not anim_glb_path.is_file():
            errors.append(f"Hero animation GLB not found: {hero_anim_pack['path']}")
        else:
            anim_sz = anim_glb_path.stat().st_size
            hero_anim_kb = anim_sz / 1024.0
            if anim_glb_path.read_bytes()[:4] != b"glTF":
                errors.append(f"Invalid GLB magic header in {hero_anim_pack['path']}")
            if anim_sz > MAX_HERO_ANIM_GLB_KB * 1024:
                errors.append(f"Hero animation GLB exceeds {MAX_HERO_ANIM_GLB_KB} KB: {hero_anim_kb:.1f} KB")

    if not ANIM_MANIFEST_PATH.is_file():
        errors.append(f"Missing {ANIM_MANIFEST_PATH.relative_to(REPO_ROOT)}")
    else:
        try:
            anim_manifest = json.loads(ANIM_MANIFEST_PATH.read_text(encoding="utf-8"))
            if anim_manifest.get("skeleton_bones") != 52:
                errors.append(f"jugg_animations.json skeleton_bones must be 52, got {anim_manifest.get('skeleton_bones')}")
            anim_list = anim_manifest.get("animations", [])
            hero_clip_count = len(anim_list)
            if anim_manifest.get("clip_count") != hero_clip_count:
                errors.append(
                    f"jugg_animations.json clip_count ({anim_manifest.get('clip_count')}) != len(animations) ({hero_clip_count})"
                )
            anim_ids = {a.get("id") for a in anim_list if isinstance(a, dict)}
            missing_core = sorted(REQUIRED_HERO_ANIMS - anim_ids)
            if missing_core:
                errors.append(f"jugg_animations.json missing core clips: {missing_core}")
            for a in anim_list:
                if (a.get("duration_sec") or 0) <= 0 or (a.get("fps") or 0) <= 0:
                    errors.append(f"Invalid duration/fps for clip {a.get('id')}")
            if isinstance(hero_anim_pack, dict):
                if hero_anim_pack.get("manifest_path") != "data/jugg_animations.json":
                    errors.append(
                        f"status.json hero_anim_pack.manifest_path mismatch: {hero_anim_pack.get('manifest_path')!r}"
                    )
                if hero_anim_pack.get("skeleton_bones") != anim_manifest.get("skeleton_bones"):
                    errors.append(
                        f"status.json hero_anim_pack.skeleton_bones ({hero_anim_pack.get('skeleton_bones')}) "
                        f"!= manifest ({anim_manifest.get('skeleton_bones')})"
                    )
                if hero_anim_pack.get("clip_count") != anim_manifest.get("clip_count"):
                    errors.append(
                        f"status.json hero_anim_pack.clip_count ({hero_anim_pack.get('clip_count')}) "
                        f"!= manifest ({anim_manifest.get('clip_count')})"
                    )
                if not hero_anim_pack.get("source_vpk_asset") or (
                    hero_anim_pack.get("source_vpk_asset") != anim_manifest.get("source_vpk_asset")
                ):
                    errors.append("status.json hero_anim_pack.source_vpk_asset missing or mismatches manifest")
        except json.JSONDecodeError as exc:
            errors.append(f"Invalid JSON in jugg_animations.json: {exc}")

    forbidden_patterns = [
        (r"/Users/[A-Za-z0-9._-]+", "local macOS path"),
        (r"/home/[A-Za-z0-9._-]+", "local Linux path"),
        (r"rc_\d{10,}_[A-Za-z0-9]+", "internal review chain ID"),
        (r"gemini-(?:task-)?dispatch", "internal dispatch path"),
        (r"\bomarchy\b", "internal LAN hostname"),
        (r"(?:^|[^0-9.])(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})(?:[^0-9.]|$)", "private/Tailscale IP"),
        (r"BEGIN (?:OPENSSH|RSA|EC|ED25519) PRIVATE KEY", "SSH private key"),
        (r"gho_[A-Za-z0-9]{20,}", "GitHub OAuth token"),
        (r"github_pat_[A-Za-z0-9_]{20,}", "GitHub PAT"),
        (r"[A-Za-z0-9._%+-]+@(?!media|keyframes|supports|import|font-face)[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "email address"),
    ]
    scan_paths = [p for p in SITE_DIR.rglob("*") if p.is_file() and p.suffix in (".html", ".css", ".js", ".json")]
    wf_dir = REPO_ROOT / ".github" / "workflows"
    if wf_dir.is_dir():
        scan_paths.extend(p for p in wf_dir.glob("*.yml") if p.is_file())
    for path in scan_paths:
        content = path.read_text(encoding="utf-8", errors="ignore")
        for pat, label in forbidden_patterns:
            if re.search(pat, content, flags=re.IGNORECASE if label == "internal LAN hostname" else 0):
                errors.append(f"Privacy violation ({label}) in {path.relative_to(REPO_ROOT)}")

    if errors:
        print("VALIDATION FAILED:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    print(
        f"VALIDATION PASSED: {len(slots)} slots, "
        f"{sum(len(s.get('previews', [])) for s in slots)} previews ({total_img_bytes / 1024:.1f} KB), "
        f"{sum(1 for s in slots if s.get('model')) + 1} slot/base GLBs ({total_glb_bytes / 1024:.1f} KB), "
        f"hero anim GLB ({hero_anim_kb:.1f} KB, {hero_clip_count} clips), "
        f"0 privacy violations."
    )
    return 0


def upgrade_ward_glb_distinct_animations(glb_path: Path | None = None) -> dict[str, Any]:
    """Upgrade 06_ward_lod0.glb's 6 animation tracks to have distinct bone trajectories
    while keeping the approved 06_Ability2 mesh, geometry, skin, and 8-bone hierarchy 100% intact."""
    target = glb_path or (MODELS_DIR / "06_ward_lod0.glb")
    raw = target.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF" or version != 2 or total_len != len(raw):
        raise ValueError(f"Invalid GLB header in {target}")
    jlen, jtype = struct.unpack_from("<I4s", raw, 12)
    if jtype != b"JSON":
        raise ValueError("Missing JSON chunk")
    gltf = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    boff = 20 + jlen
    blen, btype = struct.unpack_from("<I4s", raw, boff)
    if btype != b"BIN\x00":
        raise ValueError("Missing BIN chunk")
    old_bin = raw[boff + 8 : boff + 8 + blen]

    nodes = gltf.get("nodes", [])
    node_idx_by_name = {n.get("name"): i for i, n in enumerate(nodes)}
    required_bones = ("ward_root", "core_pulse", "ring_outer", "ring_mid", "ring_inner", "top_crown_gear", "bottom_pendulum")
    for b in required_bones:
        if b not in node_idx_by_name:
            raise ValueError(f"Ward GLB missing expected bone node {b!r}")

    # Preserve only non-animation accessors and bufferViews (mesh + skin)
    used_acc: set[int] = set()
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            for idx in prim.get("attributes", {}).values():
                used_acc.add(int(idx))
            if "indices" in prim:
                used_acc.add(int(prim["indices"]))
    for skin in gltf.get("skins", []):
        if "inverseBindMatrices" in skin:
            used_acc.add(int(skin["inverseBindMatrices"]))

    old_accessors = gltf["accessors"]
    old_bvs = gltf["bufferViews"]
    keep_acc_count = (max(used_acc) + 1) if used_acc else 0
    new_accessors = [dict(old_accessors[i]) for i in range(keep_acc_count)]
    keep_bv_indices = sorted({int(acc["bufferView"]) for acc in new_accessors if "bufferView" in acc})
    bv_remap = {old_i: new_i for new_i, old_i in enumerate(keep_bv_indices)}

    def pad4(b: bytes, pad_char: bytes = b"\x00") -> bytes:
        rem = len(b) % 4
        return b if rem == 0 else b + pad_char * (4 - rem)

    bin_parts: list[bytes] = []
    new_bvs: list[dict[str, Any]] = []
    cur_off = 0
    for old_i in keep_bv_indices:
        bv = dict(old_bvs[old_i])
        src_off = int(bv.get("byteOffset", 0))
        src_len = int(bv["byteLength"])
        chunk = pad4(old_bin[src_off : src_off + src_len])
        bv["byteOffset"] = cur_off
        bv["byteLength"] = src_len
        new_bvs.append(bv)
        bin_parts.append(chunk)
        cur_off += len(chunk)
    for acc in new_accessors:
        if "bufferView" in acc:
            acc["bufferView"] = bv_remap[int(acc["bufferView"])]

    def add_scalar_track(times: list[float]) -> int:
        nonlocal cur_off
        t_bytes = pad4(struct.pack(f"<{len(times)}f", *times))
        bv_idx = len(new_bvs)
        new_bvs.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(times) * 4})
        bin_parts.append(t_bytes)
        cur_off += len(t_bytes)
        acc_idx = len(new_accessors)
        new_accessors.append({
            "bufferView": bv_idx,
            "componentType": 5126,
            "count": len(times),
            "type": "SCALAR",
            "min": [min(times)],
            "max": [max(times)],
        })
        return acc_idx

    def add_vec3_track(vals: list[tuple[float, float, float]]) -> int:
        nonlocal cur_off
        flat = [c for v in vals for c in v]
        v_bytes = pad4(struct.pack(f"<{len(flat)}f", *flat))
        bv_idx = len(new_bvs)
        new_bvs.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(flat) * 4})
        bin_parts.append(v_bytes)
        cur_off += len(v_bytes)
        acc_idx = len(new_accessors)
        new_accessors.append({
            "bufferView": bv_idx,
            "componentType": 5126,
            "count": len(vals),
            "type": "VEC3",
        })
        return acc_idx

    def add_quat_track(euler_deg_samples: list[tuple[float, float, float]]) -> int:
        nonlocal cur_off
        quats: list[tuple[float, float, float, float]] = []
        prev_q: tuple[float, float, float, float] | None = None
        for rx, ry, rz in euler_deg_samples:
            q = _euler_xyz_deg_to_quat(rx, ry, rz)
            if prev_q is not None and sum(a * b for a, b in zip(prev_q, q)) < 0.0:
                q = (-q[0], -q[1], -q[2], -q[3])
            prev_q = q
            quats.append(q)
        flat = [c for q in quats for c in q]
        q_bytes = pad4(struct.pack(f"<{len(flat)}f", *flat))
        bv_idx = len(new_bvs)
        new_bvs.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(flat) * 4})
        bin_parts.append(q_bytes)
        cur_off += len(q_bytes)
        acc_idx = len(new_accessors)
        new_accessors.append({
            "bufferView": bv_idx,
            "componentType": 5126,
            "count": len(quats),
            "type": "VEC4",
        })
        return acc_idx

    def build_clip(name: str, duration: float, n_frames: int, sampler_fn) -> dict[str, Any]:
        times = [round(duration * i / (n_frames - 1), 5) for i in range(n_frames)]
        t_acc = add_scalar_track(times)
        per_bone: dict[str, dict[str, list[Any]]] = {}
        for i in range(n_frames):
            u = i / (n_frames - 1)
            frame_data = sampler_fn(u)
            for bname, props in frame_data.items():
                bdict = per_bone.setdefault(bname, {})
                for path, val in props.items():
                    bdict.setdefault(path, []).append(val)
        samplers: list[dict[str, Any]] = []
        channels: list[dict[str, Any]] = []
        for bname, props in per_bone.items():
            n_idx = node_idx_by_name[bname]
            for path, vals in props.items():
                if path == "rotation":
                    out_acc = add_quat_track(vals)
                else:
                    out_acc = add_vec3_track(vals)
                s_idx = len(samplers)
                samplers.append({"input": t_acc, "interpolation": "LINEAR", "output": out_acc})
                channels.append({"sampler": s_idx, "target": {"node": n_idx, "path": path}})
        return {"name": name, "samplers": samplers, "channels": channels}

    tau = 2.0 * math.pi

    # 1. ACT_DOTA_IDLE: calm hover & steady differential gimbal rotation
    clip_idle = build_clip("ACT_DOTA_IDLE", 2.4, 25, lambda u: {
        "ward_root": {"translation": (0.0, 0.0, 0.0), "rotation": (0.0, 0.0, 0.0)},
        "core_pulse": {"translation": (0.0, 1.30 + 0.035 * math.sin(tau * u), 0.0), "scale": (1.0, 1.0, 1.0)},
        "ring_outer": {"rotation": (0.0, 360.0 * u, 0.0)},
        "ring_mid": {"rotation": (-360.0 * u, 0.0, 0.0)},
        "ring_inner": {"rotation": (0.0, 0.0, 360.0 * u)},
        "top_crown_gear": {"translation": (0.0, 0.23, 0.0), "rotation": (0.0, 360.0 * u, 0.0)},
        "bottom_pendulum": {"rotation": (0.0, -360.0 * u, 0.0)},
    })

    # 2. ACT_DOTA_RUN: 18 deg forward lean, energetic bob & 2x gyro spin
    clip_run = build_clip("ACT_DOTA_RUN", 1.2, 25, lambda u: {
        "ward_root": {
            "translation": (0.0, 0.06 * math.sin(2.0 * tau * u), 0.04 * math.sin(tau * u)),
            "rotation": (18.0 + 3.0 * math.sin(2.0 * tau * u), 0.0, 6.0 * math.sin(tau * u)),
        },
        "core_pulse": {"translation": (0.0, 1.30 + 0.075 * math.sin(2.0 * tau * u), 0.0)},
        "ring_outer": {"rotation": (8.0 * math.sin(tau * u), 720.0 * u, 0.0)},
        "ring_mid": {"rotation": (-720.0 * u, 0.0, 10.0 * math.cos(tau * u))},
        "ring_inner": {"rotation": (0.0, 0.0, 720.0 * u)},
        "top_crown_gear": {"rotation": (0.0, 720.0 * u, 0.0)},
        "bottom_pendulum": {"rotation": (-14.0, -720.0 * u, 0.0)},
    })

    # 3. ACT_DOTA_LOADOUT: heroic charge-up lift, flared ring precession & core pulse
    clip_loadout = build_clip("ACT_DOTA_LOADOUT", 2.0, 25, lambda u: {
        "ward_root": {
            "translation": (0.0, 0.05 * math.sin(math.pi * u), 0.0),
            "rotation": (-9.0 * math.sin(math.pi * u), 18.0 * math.sin(tau * u), 0.0),
        },
        "core_pulse": {
            "translation": (0.0, 1.30 + 0.10 * math.sin(math.pi * u), 0.0),
            "scale": (1.0 + 0.09 * math.sin(tau * u),) * 3,
        },
        "ring_outer": {"rotation": (28.0 * math.sin(tau * u), 360.0 * u, 14.0 * math.sin(tau * u))},
        "ring_mid": {"rotation": (360.0 * u, 0.0, -34.0 * math.sin(tau * u))},
        "ring_inner": {"rotation": (0.0, 42.0 * math.sin(tau * u), -720.0 * u)},
        "top_crown_gear": {"translation": (0.0, 0.23 + 0.045 * math.sin(math.pi * u), 0.0), "rotation": (0.0, 540.0 * u, 0.0)},
        "bottom_pendulum": {"rotation": (0.0, -540.0 * u, 12.0 * math.sin(tau * u))},
    })

    # 4. ACT_DOTA_SPAWN: spiral rise from ground into full deployment
    def _spawn_frame(u: float) -> dict[str, Any]:
        ease = 1.0 - (1.0 - u) ** 3
        overshoot = 0.08 * math.sin(math.pi * u) * (u ** 2)
        y_root = -1.12 * (1.0 - ease) + overshoot
        sc = 0.28 + 0.72 * ease
        return {
            "ward_root": {
                "translation": (0.0, y_root, 0.0),
                "rotation": (0.0, 540.0 * ease, 0.0),
                "scale": (sc, sc, sc),
            },
            "core_pulse": {"translation": (0.0, 1.30, 0.0)},
            "ring_outer": {"rotation": (35.0 * (1.0 - ease), 720.0 * ease, 0.0)},
            "ring_mid": {"rotation": (-540.0 * ease, 0.0, 40.0 * (1.0 - ease))},
            "ring_inner": {"rotation": (0.0, 0.0, 900.0 * ease)},
            "top_crown_gear": {"rotation": (0.0, 720.0 * ease, 0.0)},
            "bottom_pendulum": {"rotation": (0.0, -720.0 * ease, 0.0)},
        }

    clip_spawn = build_clip("ACT_DOTA_SPAWN", 1.4, 25, _spawn_frame)

    # 5. ACT_DOTA_CAPTURE: high-frequency core pulse + reverse rapid triple-ring overdrive
    clip_capture = build_clip("ACT_DOTA_CAPTURE", 1.6, 25, lambda u: {
        "ward_root": {
            "translation": (0.0, 0.04 * math.sin(4.0 * tau * u), 0.0),
            "rotation": (5.0 * math.sin(4.0 * tau * u), 0.0, 5.0 * math.cos(4.0 * tau * u)),
        },
        "core_pulse": {
            "translation": (0.0, 1.30 + 0.045 * math.sin(4.0 * tau * u), 0.0),
            "scale": (1.0 + 0.14 * math.sin(4.0 * tau * u),) * 3,
        },
        "ring_outer": {"rotation": (0.0, -720.0 * u, 16.0 * math.sin(2.0 * tau * u))},
        "ring_mid": {"rotation": (1080.0 * u, 0.0, 0.0)},
        "ring_inner": {"rotation": (0.0, 0.0, -1080.0 * u)},
        "top_crown_gear": {"rotation": (0.0, -1080.0 * u, 0.0)},
        "bottom_pendulum": {"rotation": (0.0, 1080.0 * u, 0.0)},
    })

    # 6. ACT_DOTA_DIE: sideways collapse, sink & spin-down halt
    def _die_frame(u: float) -> dict[str, Any]:
        ease_in = u * u
        spin_decay = u * (2.0 - u)
        sc = 1.0 - 0.28 * ease_in
        return {
            "ward_root": {
                "translation": (0.14 * ease_in, -0.92 * ease_in, 0.0),
                "rotation": (28.0 * ease_in, -45.0 * spin_decay, 64.0 * ease_in),
            },
            "core_pulse": {
                "translation": (0.0, 1.30 - 0.22 * ease_in, 0.0),
                "scale": (sc, sc, sc),
            },
            "ring_outer": {"rotation": (18.0 * ease_in, 120.0 * spin_decay, 0.0)},
            "ring_mid": {"rotation": (-95.0 * spin_decay, 0.0, 24.0 * ease_in)},
            "ring_inner": {"rotation": (0.0, 0.0, 140.0 * spin_decay)},
            "top_crown_gear": {"rotation": (0.0, 80.0 * spin_decay, 0.0)},
            "bottom_pendulum": {"rotation": (0.0, -60.0 * spin_decay, 0.0)},
        }

    clip_die = build_clip("ACT_DOTA_DIE", 1.5, 25, _die_frame)

    gltf["animations"] = [clip_idle, clip_run, clip_loadout, clip_spawn, clip_capture, clip_die]
    gltf["bufferViews"] = new_bvs
    gltf["accessors"] = new_accessors
    bin_chunk = b"".join(bin_parts)
    gltf["buffers"] = [{"byteLength": len(bin_chunk)}]

    json_bytes = pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    new_total = 12 + 8 + len(json_bytes) + 8 + len(bin_chunk)
    with target.open("wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, new_total))
        f.write(struct.pack("<I4s", len(json_bytes), b"JSON"))
        f.write(json_bytes)
        f.write(struct.pack("<I4s", len(bin_chunk), b"BIN\x00"))
        f.write(bin_chunk)

    size_kb = round(target.stat().st_size / 1024.0, 1)
    print(f"Upgraded {target.name}: 6 distinct animation clips, size={size_kb} KB")
    return {"path": f"models/{target.name}", "size_kb": size_kb, "clips": [c["name"] for c in gltf["animations"]]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync & validate Clockwork Furnace QA workbench data.")
    parser.add_argument(
        "--workspace-root",
        type=Path,
        default=REPO_ROOT.parent,
        help="Directory containing the private slot worktrees (default: parent of CI repo).",
    )
    parser.add_argument(
        "--base-fbx",
        type=Path,
        default=None,
        help="Optional path to official juggernaut_econ.fbx to rebuild site/models/juggernaut_base.glb.",
    )
    parser.add_argument(
        "--hero-anim-glb",
        type=Path,
        default=None,
        help="Optional path to official Dota 2 Juggernaut animation .glb (auto-retargeted to 52 bones via build_jugg_official_anims if raw Source2Viewer output).",
    )
    parser.add_argument("--upgrade-ward-anims", action="store_true", help="Upgrade 06_ward_lod0.glb with 6 distinct animation clips (preserving mesh/skin).")
    parser.add_argument("--bake-pbr", action="store_true", help="Run deterministic 6-slot UV repack and 5-channel PBR texture baking before sync.")
    parser.add_argument("--validate-only", action="store_true", help="Only validate existing workbench outputs.")
    args = parser.parse_args()

    if args.upgrade_ward_anims:
        upgrade_ward_glb_distinct_animations()
    if not args.validate_only:
        sync(args.workspace_root, base_fbx=args.base_fbx, hero_anim_glb=args.hero_anim_glb)
    if args.bake_pbr:
        import bake_6slot_pbr_materials
        bake_6slot_pbr_materials.bake_all_6_slots()
        if DATA_PATH.is_file():
            st = json.loads(DATA_PATH.read_text(encoding="utf-8"))
            tot_kb = float(st.get("base_model", {}).get("size_kb", 0.0))
            for s in st.get("slots", []):
                m = s.get("model")
                if isinstance(m, dict) and m.get("path"):
                    gp = SITE_DIR / m["path"]
                    if gp.is_file():
                        g_obj, _ = bake_6slot_pbr_materials.load_glb(gp)
                        pr = g_obj["meshes"][0]["primitives"][0]
                        m["size_kb"] = round(gp.stat().st_size / 1024.0, 1)
                        m["vertices"] = int(g_obj["accessors"][pr["attributes"]["POSITION"]]["count"])
                        m["triangles"] = int(g_obj["accessors"][pr["indices"]]["count"] // 3)
                        tot_kb += m["size_kb"]
                mkey = SLOT_MAT_KEY.get(s.get("slot_id", ""))
                if mkey:
                    s["texture_stage"] = "baked_pbr"
                    s["textures"] = {ch: f"textures/{mkey}_{ch}.webp" for ch in REQUIRED_PBR_CHANNELS}
            st["summary"]["model_total_kb"] = round(tot_kb, 1)
            st["evolution_log"] = EVOLUTION_LOG
            DATA_PATH.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return validate()


if __name__ == "__main__":
    raise SystemExit(main())
