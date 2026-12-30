import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { FBXLoader } from "three/addons/loaders/FBXLoader.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";

const SLOT_COLORS = {
  "01_Head": 0xd9a24b,
  "02_Back": 0xc87f38,
  "03_Arms": 0xc99642,
  "04_Legs": 0xb8863d,
  "05_Weapon": 0xe3b868,
  "06_Ability2": 0xd49b44,
};

const CATEGORY_LABELS = {
  locomotion: "基础与移动",
  combat: "普通攻击与暴击",
  ability: "核心技能",
  showcase: "展示与结算",
  status: "状态与受击",
};

function normalizeBoneKey(rawTrackNode) {
  let name = String(rawTrackNode || "").trim();
  // Strip common prefixes from Source 2 Viewer / Blender / Maya / FBX exports
  name = name.replace(/^.*[|:\/]/, "");
  name = name.replace(/^ValveBiped\./i, "");
  return name;
}

class Workbench3DViewer {
  constructor() {
    this.canvasWrap = document.getElementById("viewer3d-canvas");
    if (!this.canvasWrap) return;
    window.__WORKBENCH_VIEWER__ = this;
    this.assetVersion =
      window.__WORKBENCH_ASSET_VER__ ||
      document.querySelector('meta[name="workbench-asset-version"]')?.content ||
      "20261230r5";

    this.hudEl = document.getElementById("viewer3d-hud");
    this.loadingEl = document.getElementById("viewer3d-loading");
    this.noticeEl = document.getElementById("v3d-anim-notice");
    this.dropzoneEl = document.getElementById("v3d-dropzone");
    this.animSelectEl = document.getElementById("v3d-anim-select");
    this.timelineEl = document.getElementById("v3d-timeline");
    this.timeReadoutEl = document.getElementById("v3d-time-readout");
    this.isScrubbing = false;
    this.scrubAtEnd = false;

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.15;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.canvasWrap.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x0b0e13);
    this.scene.fog = new THREE.FogExp2(0x0b0e13, 0.085);

    const pmrem = new THREE.PMREMGenerator(this.renderer);
    this.scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    pmrem.dispose();

    this.camera = new THREE.PerspectiveCamera(38, 16 / 9, 0.05, 40);
    this.camera.position.set(1.75, 1.44, 2.75);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.07;
    this.controls.target.set(0.28, 0.96, 0);
    this.controls.minDistance = 0.45;
    this.controls.maxDistance = 8.0;
    this.controls.maxPolarAngle = Math.PI * 0.54;

    this._setupLightsAndStage();

    this.gltfLoader = new GLTFLoader();
    this.fbxLoader = new FBXLoader();
    this.textureLoader = new THREE.TextureLoader();
    this.texCache = new Map();
    this.baseTextures = null;

    this.heroGroup = new THREE.Group();
    this.scene.add(this.heroGroup);

    this.wardGroup = new THREE.Group();
    this.wardGroup.position.set(0.86, 0, 0.08);
    this.scene.add(this.wardGroup);

    // Hero official 52-bone skeleton + real AnimationMixer + SkeletonHelper
    this.heroRoot = null;
    this.masterSkeleton = null;
    this.skeletonHelper = null;
    this.bonesByName = {};
    this.bonesByLower = {};
    this.restPose = {};
    this.baseMesh = null;
    this.heroMixer = null;
    this.heroClips = new Map(); // clipName -> THREE.AnimationClip
    this.heroAnimManifest = null;
    this.heroClipMetaById = new Map(); // clipId -> manifest item
    this.heroActiveAction = null;

    // Ward real 8-bone skeleton + real AnimationMixer (6 baked FBX clips)
    this.wardRoot = null;
    this.wardMixer = null;
    this.wardClips = new Map(); // clipName -> THREE.AnimationClip
    this.wardActiveAction = null;
    this.wardRestPose = {};

    this.slotEntries = new Map(); // slot_id -> { mesh, wireMesh, meta, visible }

    this.state = {
      heroAnim: "bind",
      heroAnimSource: "官方绑定原姿 (Bind Pose)",
      wardAnim: "ACT_DOTA_IDLE",
      playing: true,
      speed: 1.0,
      shader: "pbr",
      baseMode: "solid",
      showSkeleton: false,
      autoSpin: false,
      focusSlot: "all",
    };

    this.clock = new THREE.Clock();

    this._resize();
    window.addEventListener("resize", () => this._resize());
    window.addEventListener("workbench:data-ready", (ev) => this.loadFromStatus(ev.detail));
    window.addEventListener("workbench:select3d", (ev) => this.focusOnSlot(ev.detail.slotId));

    this._wireUi();
    this._wireAnimImport();
    this._animate();

    if (window.__WORKBENCH_DATA__) {
      this.loadFromStatus(window.__WORKBENCH_DATA__);
    }
  }

  _setupLightsAndStage() {
    const hemi = new THREE.HemisphereLight(0xfff1d6, 0x1b2333, 0.75);
    this.scene.add(hemi);

    const key = new THREE.DirectionalLight(0xffdfad, 2.2);
    key.position.set(2.4, 3.8, 2.6);
    key.castShadow = true;
    key.shadow.mapSize.set(1024, 1024);
    key.shadow.camera.near = 0.5;
    key.shadow.camera.far = 12;
    const d = 2.0;
    key.shadow.camera.left = -d;
    key.shadow.camera.right = d;
    key.shadow.camera.top = d;
    key.shadow.camera.bottom = -d;
    this.scene.add(key);

    const rim = new THREE.DirectionalLight(0xe8622c, 1.35);
    rim.position.set(-2.5, 2.2, -2.4);
    this.scene.add(rim);

    const fill = new THREE.DirectionalLight(0x74a5ff, 0.65);
    fill.position.set(-2.2, 1.2, 2.0);
    this.scene.add(fill);

    const grid = new THREE.GridHelper(6, 24, 0x6f5327, 0x1e2530);
    grid.position.y = 0.001;
    this.scene.add(grid);

    const plinthGeo = new THREE.CylinderGeometry(1.25, 1.34, 0.05, 48);
    const plinthMat = new THREE.MeshStandardMaterial({
      color: 0x141820,
      metalness: 0.65,
      roughness: 0.42,
    });
    const plinth = new THREE.Mesh(plinthGeo, plinthMat);
    plinth.position.y = -0.025;
    plinth.receiveShadow = true;
    this.scene.add(plinth);

    const ringGeo = new THREE.RingGeometry(1.18, 1.24, 64);
    const ringMat = new THREE.MeshBasicMaterial({
      color: 0xd49a3a,
      side: THREE.DoubleSide,
      transparent: true,
      opacity: 0.45,
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.003;
    this.scene.add(ring);
  }

  _withVer(url) {
    if (!url || url.startsWith("blob:") || url.startsWith("data:")) return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}v=${encodeURIComponent(this.assetVersion)}`;
  }

  _resize() {
    const w = this.canvasWrap.clientWidth || 800;
    const h = this.canvasWrap.clientHeight || 500;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
  }

  _setPlaybackSpeed(val) {
    const clamped = Math.max(0.25, Math.min(1.5, Number(val) || 1.0));
    this.state.speed = clamped;
    const speedInput = document.getElementById("v3d-speed");
    const speedLabel = document.getElementById("v3d-speed-val");
    if (speedInput) speedInput.value = String(clamped);
    if (speedLabel) speedLabel.textContent = `${clamped.toFixed(2)}x`;
    document.querySelectorAll("[data-speed]").forEach((btn) => {
      const target = parseFloat(btn.dataset.speed);
      btn.classList.toggle("active", Math.abs(target - clamped) < 0.02);
    });
  }

  _wireUi() {
    const playBtn = document.getElementById("v3d-play");
    if (playBtn) {
      playBtn.addEventListener("click", () => {
        this.state.playing = !this.state.playing;
        playBtn.textContent = this.state.playing ? "⏸ 暂停" : "▶ 播放";
        playBtn.classList.toggle("active", this.state.playing);
      });
    }

    const speedInput = document.getElementById("v3d-speed");
    if (speedInput) {
      speedInput.addEventListener("input", () => this._setPlaybackSpeed(parseFloat(speedInput.value)));
    }

    document.querySelectorAll("[data-speed]").forEach((btn) => {
      btn.addEventListener("click", () => this._setPlaybackSpeed(parseFloat(btn.dataset.speed)));
    });

    if (this.animSelectEl) {
      this.animSelectEl.addEventListener("change", () => {
        this.playHeroClip(this.animSelectEl.value);
      });
    }

    if (this.timelineEl) {
      const endScrub = () => {
        this.isScrubbing = false;
      };
      const scrubTo = (normVal) => {
        if (!this.heroActiveAction || !this.heroMixer) return;
        const clip = this.heroActiveAction.getClip();
        const dur = clip?.duration || 0;
        if (dur <= 0) return;
        const clampedNorm = Math.max(0, Math.min(1, Number.isFinite(normVal) ? normVal : 0));
        const atEnd = clampedNorm >= 1 - 1e-6;
        this.scrubAtEnd = atEnd;
        const targetTime = atEnd ? Math.max(0, dur - 1e-4) : clampedNorm * dur;
        this.heroActiveAction.time = targetTime;
        this.heroMixer.update(0);
        this._syncTimelineUi();
      };
      this.timelineEl.addEventListener("pointerdown", () => {
        this.isScrubbing = true;
      });
      window.addEventListener("pointerup", endScrub);
      window.addEventListener("pointercancel", endScrub);
      window.addEventListener("blur", endScrub);
      this.timelineEl.addEventListener("change", endScrub);
      this.timelineEl.addEventListener("input", () => {
        scrubTo(parseFloat(this.timelineEl.value));
      });
    }

    const skelBtn = document.getElementById("v3d-skeleton-toggle");
    if (skelBtn) {
      skelBtn.addEventListener("click", () => {
        this.state.showSkeleton = !this.state.showSkeleton;
        skelBtn.classList.toggle("active", this.state.showSkeleton);
        if (this.skeletonHelper) {
          this.skeletonHelper.visible = this.state.showSkeleton;
        }
      });
    }

    const resetCamBtn = document.getElementById("v3d-reset-cam");
    if (resetCamBtn) {
      resetCamBtn.addEventListener("click", () => {
        this.state.focusSlot = "all";
        this.setCameraPreset("iso");
      });
    }

    document.querySelectorAll("[data-base-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.state.baseMode = btn.dataset.baseMode;
        document.querySelectorAll("[data-base-mode]").forEach((b) => b.classList.toggle("active", b === btn));
        this._applyBaseMaterial();
      });
    });

    document.querySelectorAll("[data-shader]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.state.shader = btn.dataset.shader;
        document.querySelectorAll("[data-shader]").forEach((b) => b.classList.toggle("active", b === btn));
        this._applySlotMaterials();
      });
    });

    document.querySelectorAll("[data-cam]").forEach((btn) => {
      btn.addEventListener("click", () => this.setCameraPreset(btn.dataset.cam));
    });

    const spinBtn = document.getElementById("v3d-spin");
    if (spinBtn) {
      spinBtn.addEventListener("click", () => {
        this.state.autoSpin = !this.state.autoSpin;
        this.controls.autoRotate = this.state.autoSpin;
        this.controls.autoRotateSpeed = 2.0;
        spinBtn.classList.toggle("active", this.state.autoSpin);
      });
    }

    const equipAll = document.getElementById("v3d-equip-all");
    if (equipAll) {
      equipAll.addEventListener("click", () => {
        this.state.focusSlot = "all";
        for (const entry of this.slotEntries.values()) {
          entry.visible = true;
          entry.mesh.visible = true;
          if (entry.wireMesh) entry.wireMesh.visible = this.state.shader === "wireframe";
        }
        this._syncEquipButtons();
        this.setCameraPreset("iso");
        this._updateHud();
      });
    }

    const focusWard = document.getElementById("v3d-focus-ward");
    if (focusWard) {
      focusWard.addEventListener("click", () => this.focusOnSlot("06_Ability2"));
    }
  }

  _wireAnimImport() {
    const fileInput = document.getElementById("v3d-anim-file");
    if (fileInput) {
      fileInput.addEventListener("change", (ev) => {
        const file = ev.target.files?.[0];
        if (file) this.importOfficialAnimationFile(file);
        fileInput.value = "";
      });
    }

    if (this.dropzoneEl) {
      const prevent = (e) => {
        e.preventDefault();
        e.stopPropagation();
      };
      ["dragenter", "dragover"].forEach((evt) => {
        this.dropzoneEl.addEventListener(evt, (e) => {
          prevent(e);
          this.dropzoneEl.classList.add("drag-over");
        });
      });
      ["dragleave", "drop"].forEach((evt) => {
        this.dropzoneEl.addEventListener(evt, (e) => {
          prevent(e);
          this.dropzoneEl.classList.remove("drag-over");
        });
      });
      this.dropzoneEl.addEventListener("drop", (e) => {
        const file = e.dataTransfer?.files?.[0];
        if (file) this.importOfficialAnimationFile(file);
      });
    }
  }

  async importOfficialAnimationFile(file) {
    if (!this.heroRoot || !this.masterSkeleton) return;
    const ext = file.name.split(".").pop()?.toLowerCase() || "";
    const url = URL.createObjectURL(file);
    try {
      if (this.noticeEl) this.noticeEl.textContent = `正在解析官方动作文件 ${file.name} ...`;
      let rawClips = [];
      if (ext === "glb" || ext === "gltf") {
        const gltf = await this.gltfLoader.loadAsync(url);
        rawClips = gltf.animations || [];
      } else if (ext === "fbx") {
        const fbx = await this.fbxLoader.loadAsync(url);
        rawClips = fbx.animations || [];
      } else {
        throw new Error(`不支持的格式 .${ext}，请导入 .glb / .gltf / .fbx`);
      }

      this.heroAnimManifest = null;
      this.heroClipMetaById.clear();
      const loadedCount = this._bindOfficialHeroClips(rawClips, file.name);
      if (loadedCount === 0) {
        if (this.noticeEl) {
          this.noticeEl.textContent = `未在 ${file.name} 中找到与主宰 52 骨（root / spine1 / bicep_R 等）匹配的真实动画轨道。请确认导出时勾选了 Animations。`;
        }
      }
    } catch (err) {
      if (this.noticeEl) this.noticeEl.textContent = `官方动作导入失败: ${err.message}`;
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  _bindOfficialHeroClips(rawClips, sourceName) {
    this.heroClips.clear();
    let matchedBonesTotal = 0;

    for (const clip of rawClips) {
      const remappedTracks = [];
      const matchedSet = new Set();

      for (const track of clip.tracks) {
        const dotIdx = track.name.lastIndexOf(".");
        if (dotIdx <= 0) continue;
        const rawNode = track.name.slice(0, dotIdx);
        const prop = track.name.slice(dotIdx + 1);
        if (prop !== "quaternion" && prop !== "position" && prop !== "scale") continue;

        const cleanName = normalizeBoneKey(rawNode);
        const targetBone = this.bonesByName[cleanName] || this.bonesByLower[cleanName.toLowerCase()];
        if (!targetBone) continue;

        const cloned = track.clone();
        cloned.name = `${targetBone.name}.${prop}`;
        if (prop === "position" && targetBone.name === "root") {
          let maxAbs = 0;
          for (let i = 0; i < cloned.values.length; i++) {
            const v = Math.abs(cloned.values[i]);
            if (v > maxAbs) maxAbs = v;
          }
          if (maxAbs > 15.0) {
            for (let i = 0; i < cloned.values.length; i++) cloned.values[i] *= 0.01;
          }
        }
        remappedTracks.push(cloned);
        matchedSet.add(targetBone.name);
      }

      if (remappedTracks.length > 0) {
        const clipName = clip.name || `Clip_${this.heroClips.size + 1}`;
        const retargeted = new THREE.AnimationClip(clipName, clip.duration, remappedTracks);
        this.heroClips.set(clipName, retargeted);
        matchedBonesTotal = Math.max(matchedBonesTotal, matchedSet.size);
      }
    }

    this._renderHeroAnimBar();

    if (this.heroClips.size > 0) {
      const names = Array.from(this.heroClips.keys());
      const preferred =
        names.find((n) => n === "idle") ||
        names.find((n) => /idle/i.test(n) && !/rare|injured/i.test(n)) ||
        names.find((n) => /loadout|run/i.test(n)) ||
        names[0];
      this.state.heroAnimSource = `${sourceName} (${matchedBonesTotal}/52 骨匹配)`;
      this.playHeroClip(preferred);
      if (this.noticeEl) {
        this.noticeEl.textContent = `已加载 Dota 2 主宰官方动作包 ${sourceName}：共 ${this.heroClips.size} 条实导动画轨道，命中 ${matchedBonesTotal} / 52 根骨骼，正由 THREE.AnimationMixer 实时驱动底模与 6 槽位。`;
      }
    }
    this._updateAnimMetaUi();
    return this.heroClips.size;
  }

  _getClipLabel(clipName) {
    if (clipName === "bind") return "Bind Pose · 官方原姿";
    const meta = this.heroClipMetaById.get(clipName);
    return meta?.label || clipName;
  }

  _renderHeroAnimBar() {
    const animBar = document.getElementById("v3d-anim-bar");
    const clipNames = Array.from(this.heroClips.keys());

    if (this.animSelectEl) {
      const selectFrag = document.createDocumentFragment();
      const bindOpt = document.createElement("option");
      bindOpt.value = "bind";
      bindOpt.textContent = "Bind Pose · 官方绑定原姿";
      selectFrag.appendChild(bindOpt);

      if (clipNames.length > 0) {
        const grouped = new Map();
        for (const name of clipNames) {
          const meta = this.heroClipMetaById.get(name);
          const cat = meta?.category || "other";
          if (!grouped.has(cat)) grouped.set(cat, []);
          grouped.get(cat).push({ name, meta });
        }
        for (const [cat, items] of grouped.entries()) {
          const grp = document.createElement("optgroup");
          grp.label = CATEGORY_LABELS[cat] || "其他动作";
          for (const { name, meta } of items) {
            const opt = document.createElement("option");
            opt.value = name;
            const dur = meta ? ` (${meta.duration_sec.toFixed(2)}s)` : "";
            opt.textContent = `${this._getClipLabel(name)}${dur}`;
            grp.appendChild(opt);
          }
          selectFrag.appendChild(grp);
        }
      }
      this.animSelectEl.replaceChildren(selectFrag);
      this.animSelectEl.value = this.state.heroAnim;
    }

    if (!animBar) return;

    if (clipNames.length === 0) {
      const pill = document.createElement("span");
      pill.className = "pill pill-muted";
      pill.textContent = "当前仅官方 Bind Pose（可导入 .glb / .fbx 动作包）";
      animBar.replaceChildren(pill);
      return;
    }

    const barFrag = document.createDocumentFragment();
    const createBtn = (animKey, label) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `v3d-btn${this.state.heroAnim === animKey ? " active" : ""}`;
      btn.dataset.heroAnim = animKey;
      btn.textContent = label;
      btn.addEventListener("click", () => this.playHeroClip(animKey));
      return btn;
    };
    barFrag.appendChild(createBtn("bind", "Bind Pose"));
    for (const name of clipNames) {
      barFrag.appendChild(createBtn(name, this._getClipLabel(name)));
    }
    animBar.replaceChildren(barFrag);
  }

  _updateAnimMetaUi() {
    const bonesEl = document.getElementById("meta-bones");
    const countEl = document.getElementById("meta-count");
    const durEl = document.getElementById("meta-duration");
    const fpsEl = document.getElementById("meta-fps");
    const sizeEl = document.getElementById("meta-size");
    const srcEl = document.getElementById("meta-source");

    const meta = this.heroClipMetaById.get(this.state.heroAnim);
    const activeClip = this.heroClips.get(this.state.heroAnim);
    const boneCount = this.heroAnimManifest?.skeleton_bones || Object.keys(this.bonesByName).length || 52;
    const totalClips = this.heroClips.size;

    if (bonesEl) bonesEl.textContent = `${boneCount} 骨`;
    if (countEl) countEl.textContent = `${totalClips} 条`;
    if (durEl) {
      const dur = meta?.duration_sec ?? activeClip?.duration ?? 0;
      durEl.textContent = this.state.heroAnim === "bind" ? "静态原姿" : `${dur.toFixed(2)}s`;
    }
    if (fpsEl) {
      const fps = meta?.fps ?? 30.0;
      fpsEl.textContent = this.state.heroAnim === "bind" ? "--" : `${fps.toFixed(1)} fps`;
    }
    if (sizeEl) {
      const kb = this.heroAnimManifest?.glb_size_kb ?? this.data?.hero_anim_pack?.size_kb;
      sizeEl.textContent = kb ? `${(kb / 1024).toFixed(2)} MB (${kb.toFixed(0)} KB)` : "自定义导入";
    }
    if (srcEl) {
      srcEl.textContent = this.heroAnimManifest?.source_vpk_asset || this.state.heroAnimSource;
    }
  }

  _syncTimelineUi() {
    if (!this.timelineEl || !this.timeReadoutEl) return;
    if (!this.heroActiveAction || this.state.heroAnim === "bind") {
      this.scrubAtEnd = false;
      this.timelineEl.value = "0";
      this.timelineEl.disabled = true;
      this.timeReadoutEl.textContent = "Bind Pose · 静态原姿";
      return;
    }
    this.timelineEl.disabled = false;
    const clip = this.heroActiveAction.getClip();
    const dur = clip?.duration || 0;
    const meta = this.heroClipMetaById.get(this.state.heroAnim);
    const fps = meta?.fps || 30;
    const totalFrames = meta?.keyframes || Math.max(1, Math.round(dur * fps));

    let t = 0;
    let curFrame = 0;
    let normPos = 0;
    if (dur > 0) {
      if (this.scrubAtEnd) {
        t = dur;
        curFrame = totalFrames;
        normPos = 1;
      } else {
        t = ((this.heroActiveAction.time % dur) + dur) % dur;
        curFrame = Math.min(totalFrames, Math.round((t / dur) * (totalFrames - 1)) + 1);
        normPos = t / dur;
      }
    }

    if (!this.isScrubbing && dur > 0) {
      this.timelineEl.value = normPos.toFixed(4);
    }
    this.timeReadoutEl.textContent = `${t.toFixed(2)}s / ${dur.toFixed(2)}s · F${curFrame}/${totalFrames}`;
  }

  playHeroClip(clipName) {
    this.state.heroAnim = clipName;
    this.scrubAtEnd = false;
    if (this.heroActiveAction) {
      this.heroActiveAction.stop();
      this.heroActiveAction = null;
    }
    this._resetHeroBones();

    if (clipName !== "bind" && this.heroMixer && this.heroClips.has(clipName)) {
      if (!this.state.playing) {
        this.state.playing = true;
        const playBtn = document.getElementById("v3d-play");
        if (playBtn) {
          playBtn.textContent = "⏸ 暂停";
          playBtn.classList.add("active");
        }
      }
      const action = this.heroMixer.clipAction(this.heroClips.get(clipName));
      action.stop().reset().play();
      this.heroActiveAction = action;
      this.heroMixer.update(0);
      if (this.heroRoot) this.heroRoot.updateMatrixWorld(true);
    }

    if (this.animSelectEl && this.animSelectEl.value !== clipName) {
      this.animSelectEl.value = clipName;
    }

    document.querySelectorAll("[data-hero-anim]").forEach((b) => {
      b.classList.toggle("active", b.dataset.heroAnim === clipName);
    });
    this._updateAnimMetaUi();
    this._syncTimelineUi();
    this._updateHud();
  }

  _renderWardAnimBar() {
    const bar = document.getElementById("v3d-ward-anim-bar");
    if (!bar) return;

    const names = Array.from(this.wardClips.keys());
    const frag = document.createDocumentFragment();
    const createBtn = (animKey, label) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `v3d-btn${this.state.wardAnim === animKey ? " active" : ""}`;
      btn.dataset.wardAnim = animKey;
      btn.textContent = label;
      btn.addEventListener("click", () => this.playWardClip(animKey));
      return btn;
    };
    for (const name of names) {
      frag.appendChild(createBtn(name, name));
    }
    frag.appendChild(createBtn("bind", "守卫原姿 Bind"));
    bar.replaceChildren(frag);
  }

  playWardClip(clipName) {
    this.state.wardAnim = clipName;
    const wardEntry = this.slotEntries.get("06_Ability2");
    if (wardEntry && !wardEntry.visible) {
      wardEntry.visible = true;
      wardEntry.mesh.visible = true;
      this._syncEquipButtons();
    }
    if (this.wardActiveAction) {
      this.wardActiveAction.stop();
      this.wardActiveAction = null;
    }
    if (this.wardRoot) {
      this.wardRoot.traverse((obj) => {
        if (obj.isBone && this.wardRestPose[obj.name]) {
          obj.position.copy(this.wardRestPose[obj.name].pos);
          obj.quaternion.copy(this.wardRestPose[obj.name].quat);
        }
      });
    }

    if (clipName !== "bind" && this.wardMixer && this.wardClips.has(clipName)) {
      if (!this.state.playing) {
        this.state.playing = true;
        const playBtn = document.getElementById("v3d-play");
        if (playBtn) {
          playBtn.textContent = "⏸ 暂停";
          playBtn.classList.add("active");
        }
      }
      const action = this.wardMixer.clipAction(this.wardClips.get(clipName));
      action.stop().reset().play();
      this.wardActiveAction = action;
    }

    document.querySelectorAll("[data-ward-anim]").forEach((b) => {
      b.classList.toggle("active", b.dataset.wardAnim === clipName);
    });
    this._updateHud();
  }

  async loadFromStatus(data) {
    this.data = data;
    if (this.loadingEl) this.loadingEl.textContent = "正在加载 Dota 2 主宰底模、52 骨蒙皮与官方动作包...";

    try {
      // 1. Load official Dota 2 Juggernaut base body & establish master 52-bone skeleton
      if (data.base_model && data.base_model.path) {
        const baseGltf = await this.gltfLoader.loadAsync(this._withVer(`./${data.base_model.path}`));
        this.heroRoot = baseGltf.scene;
        this.heroGroup.add(this.heroRoot);
        this.heroRoot.updateMatrixWorld(true);

        this.heroRoot.traverse((obj) => {
          if (obj.isSkinnedMesh) {
            this.baseMesh = obj;
            this.baseMesh.castShadow = true;
            this.baseMesh.receiveShadow = true;
            this.baseMesh.frustumCulled = false;
            this.masterSkeleton = obj.skeleton;
          }
          if (obj.isBone) {
            this.bonesByName[obj.name] = obj;
            this.bonesByLower[obj.name.toLowerCase()] = obj;
            this.restPose[obj.name] = {
              pos: obj.position.clone(),
              quat: obj.quaternion.clone(),
            };
          }
        });
        this.heroRoot.updateMatrixWorld(true);
        this.heroMixer = new THREE.AnimationMixer(this.heroRoot);
        this.skeletonHelper = new THREE.SkeletonHelper(this.heroRoot);
        this.skeletonHelper.visible = this.state.showSkeleton;
        this.skeletonHelper.material.depthTest = false;
        this.skeletonHelper.renderOrder = 999;
        this.scene.add(this.skeletonHelper);

        this.baseTextures = data.base_model.textures || null;
        this._applyBaseMaterial();
      }

      // 2. Load all 6 Clockwork Furnace LoD0 slots in parallel
      const equipBar = document.getElementById("v3d-equip-bar");
      await Promise.all(
        data.slots.map(async (slot) => {
          if (!slot.model || !slot.model.path) return;
          const gltf = await this.gltfLoader.loadAsync(this._withVer(`./${slot.model.path}`));
          let targetMesh = null;
          gltf.scene.traverse((obj) => {
            if (obj.isMesh && !targetMesh) targetMesh = obj;
          });
          if (!targetMesh) return;

          targetMesh.castShadow = true;
          targetMesh.receiveShadow = true;
          targetMesh.frustumCulled = false;

          let wireMesh = null;
          if (slot.slot_id === "06_Ability2") {
            this.wardRoot = gltf.scene;
            this.wardGroup.add(this.wardRoot);
            this.wardRoot.traverse((obj) => {
              if (obj.isBone) {
                this.wardRestPose[obj.name] = {
                  pos: obj.position.clone(),
                  quat: obj.quaternion.clone(),
                };
              }
            });
            if (targetMesh.isSkinnedMesh && targetMesh.skeleton) {
              wireMesh = new THREE.SkinnedMesh(
                targetMesh.geometry,
                new THREE.MeshBasicMaterial({ color: 0xffd07b, wireframe: true, transparent: true, opacity: 0.42 })
              );
              wireMesh.bind(targetMesh.skeleton, new THREE.Matrix4());
              wireMesh.frustumCulled = false;
              wireMesh.visible = false;
              this.wardRoot.add(wireMesh);
            }
            if (gltf.animations && gltf.animations.length > 0) {
              this.wardMixer = new THREE.AnimationMixer(this.wardRoot);
              for (const clip of gltf.animations) {
                this.wardClips.set(clip.name, clip);
              }
              this._renderWardAnimBar();
              const defaultWard = this.wardClips.has("ACT_DOTA_IDLE")
                ? "ACT_DOTA_IDLE"
                : gltf.animations[0].name;
              this.playWardClip(defaultWard);
            }
          } else {
            if (this.heroRoot) this.heroRoot.updateMatrixWorld(true);
            if (targetMesh.isSkinnedMesh && this.masterSkeleton) {
              targetMesh.bind(this.masterSkeleton, new THREE.Matrix4());
            }
            this.heroGroup.add(targetMesh);

            if (targetMesh.isSkinnedMesh && this.masterSkeleton) {
              wireMesh = new THREE.SkinnedMesh(
                targetMesh.geometry,
                new THREE.MeshBasicMaterial({ color: 0xffd07b, wireframe: true, transparent: true, opacity: 0.42 })
              );
              wireMesh.bind(this.masterSkeleton, new THREE.Matrix4());
              wireMesh.frustumCulled = false;
              wireMesh.visible = false;
              this.heroGroup.add(wireMesh);
            }
          }

          this.slotEntries.set(slot.slot_id, {
            mesh: targetMesh,
            wireMesh,
            meta: slot,
            visible: true,
          });
        })
      );

      // 3. Auto-load bundled official hero animation manifest + GLB pack
      if (data.hero_anim_pack && data.hero_anim_pack.path) {
        try {
          const manifestPath = data.hero_anim_pack.manifest_path || "data/jugg_animations.json";
          const [manifestRes, animGltf] = await Promise.all([
            fetch(this._withVer(`./${manifestPath}`), { cache: "no-store" })
              .then((r) => (r.ok ? r.json() : null))
              .catch(() => null),
            this.gltfLoader.loadAsync(this._withVer(`./${data.hero_anim_pack.path}`)),
          ]);
          if (manifestRes && Array.isArray(manifestRes.animations)) {
            this.heroAnimManifest = manifestRes;
            this.heroClipMetaById.clear();
            for (const item of manifestRes.animations) {
              this.heroClipMetaById.set(item.id, item);
            }
          }
          this._bindOfficialHeroClips(animGltf.animations || [], data.hero_anim_pack.path);
        } catch (animErr) {
          console.warn("Official hero_anim_pack load failed:", animErr);
          this._renderHeroAnimBar();
        }
      } else {
        this._renderHeroAnimBar();
      }

      // Build equip toggle chips
      if (equipBar) {
        const frag = document.createDocumentFragment();
        for (const s of data.slots) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "v3d-chip active";
          btn.dataset.equip = s.slot_id;
          btn.title = "点击切换穿戴 / 双击聚焦";
          btn.textContent = s.slot_id;
          btn.addEventListener("click", () => {
            const entry = this.slotEntries.get(s.slot_id);
            if (!entry) return;
            entry.visible = !entry.visible;
            entry.mesh.visible = entry.visible;
            if (entry.wireMesh) entry.wireMesh.visible = entry.visible && this.state.shader === "wireframe";
            btn.classList.toggle("active", entry.visible);
            this._updateHud();
          });
          btn.addEventListener("dblclick", () => this.focusOnSlot(s.slot_id));
          frag.appendChild(btn);
        }
        equipBar.replaceChildren(frag);
      }

      this._applySlotMaterials();
      if (this.loadingEl) this.loadingEl.style.display = "none";
      this._updateHud();
    } catch (err) {
      if (this.loadingEl) {
        this.loadingEl.textContent = `3D 模型加载失败: ${err.message}`;
      }
    }
  }

  _syncEquipButtons() {
    document.querySelectorAll("[data-equip]").forEach((btn) => {
      const entry = this.slotEntries.get(btn.dataset.equip);
      if (entry) btn.classList.toggle("active", entry.visible);
    });
  }

  _loadTex(relPath, isColor = false) {
    if (!relPath) return null;
    const key = `${relPath}|${isColor ? "srgb" : "lin"}`;
    if (this.texCache.has(key)) return this.texCache.get(key);
    const tex = this.textureLoader.load(this._withVer(`./${relPath}`));
    tex.flipY = false;
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
    tex.anisotropy = Math.min(4, this.renderer.capabilities.getMaxAnisotropy());
    if (isColor) tex.colorSpace = THREE.SRGBColorSpace;
    this.texCache.set(key, tex);
    return tex;
  }

  _applyBaseMaterial() {
    if (!this.baseMesh) return;
    if (this.state.baseMode === "hidden") {
      this.baseMesh.visible = false;
      return;
    }
    this.baseMesh.visible = true;
    if (this.state.baseMode === "xray") {
      this.baseMesh.material = new THREE.MeshStandardMaterial({
        color: 0x58a6ff,
        roughness: 0.4,
        metalness: 0.1,
        transparent: true,
        opacity: 0.32,
        depthWrite: false,
      });
    } else {
      const map = this.baseTextures?.color ? this._loadTex(this.baseTextures.color, true) : null;
      const normalMap = this.baseTextures?.normal ? this._loadTex(this.baseTextures.normal, false) : null;
      this.baseMesh.material = new THREE.MeshStandardMaterial({
        color: map ? 0xffffff : 0x8b6752,
        map,
        normalMap,
        normalScale: new THREE.Vector2(0.85, 0.85),
        roughness: 0.68,
        metalness: 0.08,
      });
    }
  }

  _applySlotMaterials() {
    for (const [slotId, entry] of this.slotEntries.entries()) {
      const mode = this.state.shader;
      if (mode === "pbr") {
        const isBaked = entry.meta.texture_stage === "baked_pbr" && entry.meta.textures?.color;
        if (isBaked) {
          const t = entry.meta.textures;
          const map = this._loadTex(t.color, true);
          const normalMap = t.normal ? this._loadTex(t.normal, false) : null;
          const metalnessMap = t.metalness ? this._loadTex(t.metalness, false) : null;
          const emissiveMap = t.emissive ? this._loadTex(t.emissive, true) : null;
          entry.mesh.material = new THREE.MeshStandardMaterial({
            color: 0xffffff,
            map,
            normalMap,
            normalScale: new THREE.Vector2(1.0, 1.0),
            metalnessMap,
            metalness: metalnessMap ? 0.9 : 0.75,
            roughness: 0.40,
            emissive: emissiveMap ? new THREE.Color(0xff8a3d) : new THREE.Color(0x000000),
            emissiveMap,
            emissiveIntensity: emissiveMap ? 1.15 : 0.0,
          });
        } else {
          entry.mesh.material = new THREE.MeshStandardMaterial({
            color: SLOT_COLORS[slotId] || 0xc99642,
            roughness: 0.34,
            metalness: 0.76,
          });
        }
      } else if (mode === "clay") {
        entry.mesh.material = new THREE.MeshStandardMaterial({
          color: 0xdce1e8,
          roughness: 0.56,
          metalness: 0.08,
        });
      } else if (mode === "wireframe") {
        entry.mesh.material = new THREE.MeshStandardMaterial({
          color: 0x242b36,
          roughness: 0.65,
          metalness: 0.2,
          polygonOffset: true,
          polygonOffsetFactor: 1,
          polygonOffsetUnits: 1,
        });
      } else if (mode === "normal") {
        entry.mesh.material = new THREE.MeshNormalMaterial({ flatShading: false });
      } else {
        entry.mesh.material = new THREE.MeshStandardMaterial({
          color: SLOT_COLORS[slotId] || 0xd49a3a,
          roughness: 0.32,
          metalness: 0.78,
        });
      }
      if (entry.wireMesh) {
        entry.wireMesh.visible = entry.visible && mode === "wireframe";
      }
    }
  }

  focusOnSlot(slotId) {
    this.state.focusSlot = slotId;
    const section = document.getElementById("section-3d");
    if (section) section.scrollIntoView({ behavior: "smooth", block: "start" });

    const entry = this.slotEntries.get(slotId);
    if (!entry) return;
    entry.visible = true;
    entry.mesh.visible = true;
    if (entry.wireMesh) entry.wireMesh.visible = this.state.shader === "wireframe";
    this._syncEquipButtons();

    const targets = {
      "01_Head": { t: [0, 1.54, 0.02], p: [0.48, 1.58, 0.72] },
      "02_Back": { t: [0, 1.22, -0.05], p: [-0.88, 1.35, -1.05] },
      "03_Arms": { t: [0, 1.05, 0], p: [0.95, 1.25, 1.28] },
      "04_Legs": { t: [0, 0.52, 0], p: [0.92, 0.68, 1.35] },
      "05_Weapon": { t: [-0.44, 1.08, 0.04], p: [-0.08, 1.24, 1.48] },
      "06_Ability2": { t: [0.86, 1.30, 0.08], p: [1.55, 1.38, 1.15] },
    };
    const cfg = targets[slotId];
    if (cfg) {
      this.controls.target.set(...cfg.t);
      this.camera.position.set(...cfg.p);
      this.controls.update();
    }
    this._updateHud();
  }

  setCameraPreset(preset) {
    const t = [0, 0.96, 0];
    if (preset === "front") {
      this.controls.target.set(...t);
      this.camera.position.set(0, 1.15, 2.75);
    } else if (preset === "side") {
      this.controls.target.set(...t);
      this.camera.position.set(2.75, 1.15, 0);
    } else if (preset === "back") {
      this.controls.target.set(...t);
      this.camera.position.set(0, 1.18, -2.75);
    } else {
      this.controls.target.set(0.28, 0.96, 0);
      this.camera.position.set(1.75, 1.44, 2.75);
    }
    this.controls.update();
  }

  _updateHud() {
    if (!this.hudEl) return;
    let activeTris = 0;
    let activeCount = 0;
    for (const entry of this.slotEntries.values()) {
      if (entry.visible) {
        activeCount++;
        activeTris += entry.meta.model?.triangles || 0;
      }
    }
    const entries = [
      ["底模: ", "juggernaut_base (52 骨)"],
      ["已穿戴: ", `${activeCount} / 6`],
      ["英雄动作: ", this._getClipLabel(this.state.heroAnim)],
      ["守卫动画: ", this.state.wardAnim],
      ["实时面数: ", `${activeTris.toLocaleString("en-US")} tris`],
    ];
    const frag = document.createDocumentFragment();
    for (const [prefix, val] of entries) {
      const span = document.createElement("span");
      span.appendChild(document.createTextNode(prefix));
      const strong = document.createElement("strong");
      strong.textContent = String(val);
      span.appendChild(strong);
      frag.appendChild(span);
    }
    this.hudEl.replaceChildren(frag);
  }

  _resetHeroBones() {
    for (const [name, bone] of Object.entries(this.bonesByName)) {
      const rest = this.restPose[name];
      if (!rest) continue;
      bone.position.copy(rest.pos);
      bone.quaternion.copy(rest.quat);
    }
    if (this.heroRoot) this.heroRoot.updateMatrixWorld(true);
  }

  getRigDiagnostics() {
    if (this.heroRoot) this.heroRoot.updateMatrixWorld(true);
    if (this.masterSkeleton) this.masterSkeleton.update();
    const worldPos = (name) => {
      const b = this.bonesByName[name];
      if (!b) return null;
      const v = new THREE.Vector3();
      b.getWorldPosition(v);
      return [v.x, v.y, v.z];
    };
    const wristR = worldPos("wrist_R");
    const mid0R = worldPos("mid_0_R");
    const sword1 = worldPos("sword_1");
    const head = worldPos("head");
    const palm = wristR && mid0R ? [0.5 * (wristR[0] + mid0R[0]), 0.5 * (wristR[1] + mid0R[1]), 0.5 * (wristR[2] + mid0R[2])] : null;

    let weaponGripWorld = null;
    let gripToPalmMm = null;
    const weaponEntry = this.slotEntries.get("05_Weapon");
    if (weaponEntry?.mesh?.isSkinnedMesh) {
      const mesh = weaponEntry.mesh;
      mesh.updateMatrixWorld(true);
      const posAttr = mesh.geometry.attributes.position;
      let yMin = Infinity;
      for (let i = 0; i < posAttr.count; i++) {
        const y = posAttr.getY(i);
        if (y < yMin) yMin = y;
      }
      const sum = new THREE.Vector3();
      const tmp = new THREE.Vector3();
      let cnt = 0;
      for (let i = 0; i < posAttr.count; i++) {
        const dy = posAttr.getY(i) - yMin;
        if (dy >= 0.06 && dy <= 0.25) {
          mesh.getVertexPosition(i, tmp);
          tmp.applyMatrix4(mesh.matrixWorld);
          sum.add(tmp);
          cnt++;
        }
      }
      if (cnt > 0) {
        sum.divideScalar(cnt);
        weaponGripWorld = [sum.x, sum.y, sum.z];
        if (palm) {
          const dx = sum.x - palm[0];
          const dy = sum.y - palm[1];
          const dz = sum.z - palm[2];
          gripToPalmMm = Math.sqrt(dx * dx + dy * dy + dz * dz) * 1000.0;
        }
      }
    }
    return {
      heroAnim: this.state.heroAnim,
      clipCount: this.heroClips.size,
      playing: this.state.playing,
      wrist_R: wristR,
      mid_0_R: mid0R,
      sword_1: sword1,
      head,
      rightPalm: palm,
      weaponGripWorld,
      gripToPalmMm,
    };
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    const dt = Math.min(this.clock.getDelta(), 0.05);
    if (this.state.playing && !this.isScrubbing) {
      const step = dt * this.state.speed;
      if (this.heroMixer && this.heroActiveAction) {
        this.scrubAtEnd = false;
        this.heroMixer.update(step);
        this._syncTimelineUi();
      }
      if (this.wardMixer && this.wardActiveAction) {
        this.wardMixer.update(step);
      }
    }
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }
}

new Workbench3DViewer();
