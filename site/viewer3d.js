import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";

const SLOT_COLORS = {
  "01_Head": 0xd9a24b,
  "02_Back": 0xc87f38,
  "03_Arms": 0xc99642,
  "04_Legs": 0xb8863d,
  "05_Weapon": 0xe3b868,
  "06_Ability2": 0xd49b44,
};

const ANIM_LIST = [
  { id: "idle", label: "待机 Idle" },
  { id: "run", label: "疾跑 Run" },
  { id: "attack", label: "拔刀斩 Attack" },
  { id: "blade_fury", label: "剑刃风暴 Blade Fury" },
  { id: "omnislash", label: "无敌斩 Omnislash" },
  { id: "bind", label: "绑定原姿 Bind" },
];

class Workbench3DViewer {
  constructor() {
    this.canvasWrap = document.getElementById("viewer3d-canvas");
    if (!this.canvasWrap) return;

    this.hudEl = document.getElementById("viewer3d-hud");
    this.loadingEl = document.getElementById("viewer3d-loading");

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
    this.camera.position.set(1.55, 1.38, 2.35);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.07;
    this.controls.target.set(0, 0.96, 0);
    this.controls.minDistance = 0.45;
    this.controls.maxDistance = 8.0;
    this.controls.maxPolarAngle = Math.PI * 0.54;

    this._setupLightsAndStage();

    this.loader = new GLTFLoader();
    this.heroGroup = new THREE.Group();
    this.scene.add(this.heroGroup);

    this.wardGroup = new THREE.Group();
    this.wardGroup.position.set(0.82, 0, 0.08);
    this.scene.add(this.wardGroup);

    this.masterSkeleton = null;
    this.bonesByName = {};
    this.restPose = {};
    this.baseMesh = null;
    this.slotEntries = new Map(); // slot_id -> { mesh, wireMesh, meta, visible }

    this.state = {
      anim: "idle",
      playing: true,
      speed: 1.0,
      shader: "brass", // brass | clay | wireframe | normal
      baseMode: "solid", // solid | xray | hidden
      autoSpin: false,
      focusSlot: "all",
    };

    this.clock = new THREE.Clock();
    this.animTime = 0;

    this._resize();
    window.addEventListener("resize", () => this._resize());
    window.addEventListener("workbench:data-ready", (ev) => this.loadFromStatus(ev.detail));
    window.addEventListener("workbench:select3d", (ev) => this.focusOnSlot(ev.detail.slotId));

    this._wireUi();
    this._animate();

    // If app.js already loaded data before module init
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

    // Industrial circular turntable & grid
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
    const ringMat = new THREE.MeshBasicMaterial({ color: 0xd49a3a, side: THREE.DoubleSide, transparent: true, opacity: 0.45 });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.003;
    this.scene.add(ring);
  }

  _resize() {
    const w = this.canvasWrap.clientWidth || 800;
    const h = this.canvasWrap.clientHeight || 500;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
  }

  _wireUi() {
    // Animation buttons
    const animBar = document.getElementById("v3d-anim-bar");
    if (animBar) {
      animBar.innerHTML = ANIM_LIST.map(
        (a) => `<button class="v3d-btn ${a.id === this.state.anim ? "active" : ""}" data-anim="${a.id}">${a.label}</button>`
      ).join("");
      animBar.querySelectorAll("[data-anim]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.state.anim = btn.dataset.anim;
          this.animTime = 0;
          animBar.querySelectorAll("[data-anim]").forEach((b) => b.classList.toggle("active", b === btn));
          this._updateHud();
        });
      });
    }

    // Play/Pause
    const playBtn = document.getElementById("v3d-play");
    if (playBtn) {
      playBtn.addEventListener("click", () => {
        this.state.playing = !this.state.playing;
        playBtn.textContent = this.state.playing ? "⏸ 暂停" : "▶ 播放";
      });
    }

    // Speed slider
    const speedInput = document.getElementById("v3d-speed");
    const speedLabel = document.getElementById("v3d-speed-val");
    if (speedInput) {
      speedInput.addEventListener("input", () => {
        this.state.speed = parseFloat(speedInput.value);
        if (speedLabel) speedLabel.textContent = `${this.state.speed.toFixed(1)}x`;
      });
    }

    // Base body mode
    document.querySelectorAll("[data-base-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.state.baseMode = btn.dataset.baseMode;
        document.querySelectorAll("[data-base-mode]").forEach((b) => b.classList.toggle("active", b === btn));
        this._applyBaseMaterial();
      });
    });

    // Shader mode
    document.querySelectorAll("[data-shader]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.state.shader = btn.dataset.shader;
        document.querySelectorAll("[data-shader]").forEach((b) => b.classList.toggle("active", b === btn));
        this._applySlotMaterials();
      });
    });

    // Camera presets
    document.querySelectorAll("[data-cam]").forEach((btn) => {
      btn.addEventListener("click", () => this.setCameraPreset(btn.dataset.cam));
    });

    // Auto spin
    const spinBtn = document.getElementById("v3d-spin");
    if (spinBtn) {
      spinBtn.addEventListener("click", () => {
        this.state.autoSpin = !this.state.autoSpin;
        this.controls.autoRotate = this.state.autoSpin;
        this.controls.autoRotateSpeed = 2.0;
        spinBtn.classList.toggle("active", this.state.autoSpin);
      });
    }

    // Equip all button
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
  }

  async loadFromStatus(data) {
    this.data = data;
    if (this.loadingEl) this.loadingEl.textContent = "正在加载 Dota 2 主宰底模与 6 槽位 52 骨蒙皮模型...";

    try {
      // 1. Load official Dota 2 Juggernaut base body first to establish master 52-bone skeleton
      if (data.base_model && data.base_model.path) {
        const baseGltf = await this.loader.loadAsync(`./${data.base_model.path}`);
        const rootScene = baseGltf.scene;
        this.heroGroup.add(rootScene);

        rootScene.traverse((obj) => {
          if (obj.isSkinnedMesh) {
            this.baseMesh = obj;
            this.baseMesh.castShadow = true;
            this.baseMesh.receiveShadow = true;
            this.baseMesh.frustumCulled = false;
            this.masterSkeleton = obj.skeleton;
          }
          if (obj.isBone) {
            this.bonesByName[obj.name] = obj;
            this.restPose[obj.name] = {
              pos: obj.position.clone(),
              quat: obj.quaternion.clone(),
            };
          }
        });
        this._applyBaseMaterial();
      }

      // 2. Load all 6 Clockwork Furnace LoD0 slots in parallel
      const equipBar = document.getElementById("v3d-equip-bar");
      await Promise.all(
        data.slots.map(async (slot) => {
          if (!slot.model || !slot.model.path) return;
          const gltf = await this.loader.loadAsync(`./${slot.model.path}`);
          let targetMesh = null;
          gltf.scene.traverse((obj) => {
            if (obj.isMesh && !targetMesh) targetMesh = obj;
          });
          if (!targetMesh) return;

          targetMesh.castShadow = true;
          targetMesh.receiveShadow = true;
          targetMesh.frustumCulled = false;

          if (slot.slot_id === "06_Ability2") {
            this.wardGroup.add(targetMesh);
          } else {
            if (targetMesh.isSkinnedMesh && this.masterSkeleton) {
              // Bind directly onto the shared Dota 2 Juggernaut 52-bone skeleton!
              targetMesh.bind(this.masterSkeleton, new THREE.Matrix4());
            }
            this.heroGroup.add(targetMesh);
          }

          // Wireframe overlay clone sharing same geometry & skeleton
          let wireMesh = null;
          if (targetMesh.isSkinnedMesh && this.masterSkeleton) {
            wireMesh = new THREE.SkinnedMesh(
              targetMesh.geometry,
              new THREE.MeshBasicMaterial({ color: 0xffd07b, wireframe: true, transparent: true, opacity: 0.42 })
            );
            wireMesh.bind(this.masterSkeleton, new THREE.Matrix4());
            wireMesh.frustumCulled = false;
            wireMesh.visible = false;
            this.heroGroup.add(wireMesh);
          } else {
            wireMesh = new THREE.Mesh(
              targetMesh.geometry,
              new THREE.MeshBasicMaterial({ color: 0xffd07b, wireframe: true, transparent: true, opacity: 0.42 })
            );
            wireMesh.visible = false;
            this.wardGroup.add(wireMesh);
          }

          this.slotEntries.set(slot.slot_id, {
            mesh: targetMesh,
            wireMesh,
            meta: slot,
            visible: true,
          });
        })
      );

      // Build equip toggle chips
      if (equipBar) {
        equipBar.innerHTML = data.slots
          .map(
            (s) =>
              `<button class="v3d-chip active" data-equip="${s.slot_id}" title="点击切换穿戴 / 双击聚焦">${s.slot_id}</button>`
          )
          .join("");
        equipBar.querySelectorAll("[data-equip]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const id = btn.dataset.equip;
            const entry = this.slotEntries.get(id);
            if (!entry) return;
            entry.visible = !entry.visible;
            entry.mesh.visible = entry.visible;
            if (entry.wireMesh) entry.wireMesh.visible = entry.visible && this.state.shader === "wireframe";
            btn.classList.toggle("active", entry.visible);
            this._updateHud();
          });
          btn.addEventListener("dblclick", () => this.focusOnSlot(btn.dataset.equip));
        });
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
      // Authentic Dota 2 Juggernaut warm bronze-skin base body tone
      this.baseMesh.material = new THREE.MeshStandardMaterial({
        color: 0x8b6752,
        roughness: 0.72,
        metalness: 0.08,
      });
    }
  }

  _applySlotMaterials() {
    for (const [slotId, entry] of this.slotEntries.entries()) {
      const mode = this.state.shader;
      if (mode === "clay") {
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
        // Clockwork Furnace Burnished Brass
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
      "05_Weapon": { t: [-0.68, 1.24, 0], p: [-0.2, 1.38, 1.55] },
      "06_Ability2": { t: [0.82, 1.24, 0.08], p: [1.55, 1.34, 1.15] },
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
      this.controls.target.set(...t);
      this.camera.position.set(1.55, 1.38, 2.35);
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
    const animObj = ANIM_LIST.find((a) => a.id === this.state.anim);
    this.hudEl.innerHTML = `
      <span>底模: <strong>juggernaut_base (52 骨)</strong></span>
      <span>已穿戴槽位: <strong>${activeCount} / 6</strong></span>
      <span>当前动作: <strong>${animObj ? animObj.label : this.state.anim}</strong></span>
      <span>实时面数: <strong>${activeTris.toLocaleString("en-US")} tris</strong></span>
    `;
  }

  _resetBones() {
    for (const [name, bone] of Object.entries(this.bonesByName)) {
      const rest = this.restPose[name];
      if (!rest) continue;
      bone.position.copy(rest.pos);
      bone.quaternion.copy(rest.quat);
    }
  }

  _rot(boneName, rx, ry, rz) {
    const b = this.bonesByName[boneName];
    if (!b) return;
    b.rotation.set(rx, ry, rz, "XYZ");
  }

  _applyAnimation(t) {
    if (!this.masterSkeleton) return;
    this._resetBones();

    const mode = this.state.anim;
    const root = this.bonesByName["root"];

    if (mode === "bind") {
      // Pure bind pose
    } else if (mode === "idle") {
      const b = Math.sin(t * 2.1);
      const b2 = Math.sin(t * 1.05);
      if (root) root.position.y += b * 0.012;
      this._rot("spine1", 0.06 + b * 0.025, 0.08, 0);
      this._rot("spine2", 0.04 + b * 0.02, 0.05, 0);
      this._rot("spine3", 0.03, 0.04, 0);
      this._rot("head", -0.04, b2 * 0.18, 0);
      // Right sword arm in samurai ready stance
      this._rot("clavicle_R", 0.05, 0.06, -0.06);
      this._rot("bicep_R", 0.22 + b * 0.03, -0.15, 0.34);
      this._rot("elbow_R", -0.42, 0.12, 0.22);
      this._rot("wrist_R", 0.15, -0.1, -0.12);
      // Left guard arm
      this._rot("clavicle_L", 0.04, -0.05, 0.06);
      this._rot("bicep_L", 0.18 - b * 0.02, 0.14, -0.36);
      this._rot("elbow_L", -0.48, -0.1, -0.16);
      // Slight athletic knee stance
      this._rot("thigh_R", -0.08, -0.08, -0.05);
      this._rot("knee_R", 0.14, 0, 0);
      this._rot("thigh_L", 0.06, 0.08, 0.05);
      this._rot("knee_L", 0.1, 0, 0);
      // Dynamic cloth/fur
      this._rot("back_fur_R0C0", 0.1 + b * 0.05, 0, 0);
      this._rot("back_fur_R1C0", 0.08 + Math.sin(t * 2.1 - 0.6) * 0.06, 0, 0);
      this._rot("back_flap0_0", 0.06 + b * 0.04, 0, 0);
    } else if (mode === "run") {
      const w = t * 7.2;
      const s = Math.sin(w);
      const c = Math.cos(w);
      if (root) {
        root.position.y += Math.abs(c) * 0.055 - 0.03;
      }
      this._rot("root", 0.22, s * 0.12, 0);
      this._rot("spine1", 0.12, -s * 0.14, 0);
      this._rot("spine2", 0.1, -s * 0.1, 0);
      this._rot("head", -0.26, s * 0.06, 0);
      // Legs stride
      this._rot("thigh_R", s * 0.62, 0, -0.03);
      this._rot("knee_R", Math.max(0.08, -c * 0.72 + 0.32), 0, 0);
      this._rot("ankle_R", -s * 0.22, 0, 0);
      this._rot("thigh_L", -s * 0.62, 0, 0.03);
      this._rot("knee_L", Math.max(0.08, c * 0.72 + 0.32), 0, 0);
      this._rot("ankle_L", s * 0.22, 0, 0);
      // Trailing sword arm + pumping left arm
      this._rot("bicep_R", -0.45 - s * 0.18, -0.22, 0.42);
      this._rot("elbow_R", -0.35, 0, 0.25);
      this._rot("wrist_R", -0.32, 0.18, -0.15);
      this._rot("bicep_L", 0.35 + s * 0.52, 0.15, -0.35);
      this._rot("elbow_L", -0.78, 0, -0.15);
      // Dynamic tassets & rear cape
      this._rot("L_panel2_0", -s * 0.22, 0, -0.15);
      this._rot("R_panel3_0", s * 0.22, 0, 0.15);
      this._rot("back_flap0_0", 0.34 + Math.abs(s) * 0.16, 0, 0);
      this._rot("back_fur_R0C0", 0.38 + c * 0.12, 0, 0);
      this._rot("back_fur_R1C0", 0.26 + s * 0.14, 0, 0);
    } else if (mode === "attack") {
      // 1.35s strike cycle: windup (0..0.38) -> slash (0.38..0.65) -> follow (0.65..1.0)
      const p = (t * 0.82) % 1.0;
      let twist = 0;
      let armX = 0;
      let armZ = 0.35;
      let elbowX = -0.4;
      if (p < 0.38) {
        const k = p / 0.38;
        const e = k * k * (3 - 2 * k);
        twist = -0.68 * e;
        armX = -0.85 * e;
        armZ = 0.35 + 0.55 * e;
        elbowX = -0.4 - 0.55 * e;
      } else if (p < 0.62) {
        const k = (p - 0.38) / 0.24;
        const e = 1 - Math.pow(1 - k, 3);
        twist = -0.68 + 1.55 * e;
        armX = -0.85 + 1.95 * e;
        armZ = 0.9 - 0.65 * e;
        elbowX = -0.95 + 0.72 * e;
      } else {
        const k = (p - 0.62) / 0.38;
        const e = k * k * (3 - 2 * k);
        twist = 0.87 * (1 - e);
        armX = 1.1 * (1 - e);
        armZ = 0.25 + 0.1 * e;
        elbowX = -0.23 - 0.17 * e;
      }
      if (root) root.position.y -= 0.04;
      this._rot("root", 0.12, twist * 0.35, 0);
      this._rot("spine1", 0.1, twist * 0.35, 0);
      this._rot("spine2", 0.08, twist * 0.3, 0);
      this._rot("head", -0.1, -twist * 0.45, 0);
      this._rot("bicep_R", armX, -0.25, armZ);
      this._rot("elbow_R", elbowX, 0.2, 0.22);
      this._rot("wrist_R", 0.35, -0.2, -0.25);
      this._rot("bicep_L", 0.35, 0.25, -0.55);
      this._rot("elbow_L", -0.65, 0, -0.2);
      this._rot("thigh_R", -0.28, -0.15, -0.08);
      this._rot("knee_R", 0.36, 0, 0);
      this._rot("thigh_L", 0.24, 0.15, 0.08);
      this._rot("knee_L", 0.22, 0, 0);
      this._rot("back_fur_R0C0", 0.22, -twist * 0.35, 0);
      this._rot("L_panel2_0", 0, 0, -0.18 - Math.abs(twist) * 0.14);
      this._rot("R_panel3_0", 0, 0, 0.18 + Math.abs(twist) * 0.14);
    } else if (mode === "blade_fury") {
      // Iconic 360° Blade Fury whirlwind!
      const spin = t * 13.5;
      if (root) root.position.y -= 0.065;
      this._rot("root", 0.14, spin, 0);
      this._rot("spine1", 0.08, 0.18, 0);
      this._rot("spine2", 0.08, 0.16, 0);
      this._rot("head", -0.12, 0.15, 0);
      // Outstretched horizontal spinning sword
      this._rot("clavicle_R", 0, 0, -0.12);
      this._rot("bicep_R", 0.12, 0.22, 0.95);
      this._rot("elbow_R", -0.18, 0.15, 0.2);
      this._rot("wrist_R", 0.25, 0.35, -0.4);
      // Counter-balance left arm
      this._rot("bicep_L", 0.18, -0.2, -0.78);
      this._rot("elbow_L", -0.52, 0, -0.18);
      // Low wide combat crouch
      this._rot("thigh_R", -0.26, -0.18, -0.16);
      this._rot("knee_R", 0.44, 0, 0);
      this._rot("thigh_L", 0.22, 0.18, 0.16);
      this._rot("knee_L", 0.38, 0, 0);
      // Centrifugal flare on tassets & rear fur
      this._rot("L_panel2_0", 0, 0, -0.42);
      this._rot("R_panel3_0", 0, 0, 0.42);
      this._rot("back_flap0_0", 0.48, 0, 0);
      this._rot("belt4_0", -0.28, 0, 0);
      this._rot("back_fur_R0C0", 0.52, -0.35, 0);
      this._rot("back_fur_R1C0", 0.35, -0.28, 0);
    } else if (mode === "omnislash") {
      // Rapid alternating lunge & cross-slash
      const w = t * 5.4;
      const s = Math.sin(w);
      const c = Math.cos(w);
      if (root) root.position.y += Math.sin(w * 2) * 0.05 - 0.03;
      this._rot("root", 0.24, s * 0.78, c * 0.08);
      this._rot("spine1", 0.14, s * 0.42, 0);
      this._rot("spine2", 0.1, s * 0.32, 0);
      this._rot("head", -0.2, -s * 0.5, 0);
      this._rot("bicep_R", 0.45 + c * 1.05, -0.25 + s * 0.4, 0.55 + Math.abs(s) * 0.35);
      this._rot("elbow_R", -0.45 + s * 0.3, 0.15, 0.2);
      this._rot("wrist_R", 0.3 * c, -0.2, -0.25);
      this._rot("bicep_L", 0.3 - c * 0.5, 0.2, -0.55);
      this._rot("elbow_L", -0.68, 0, -0.15);
      this._rot("thigh_R", -0.34 + s * 0.24, -0.15, -0.1);
      this._rot("knee_R", 0.45, 0, 0);
      this._rot("thigh_L", 0.28 - s * 0.24, 0.15, 0.1);
      this._rot("knee_L", 0.32, 0, 0);
      this._rot("back_fur_R0C0", 0.42, -s * 0.45, 0);
      this._rot("L_panel2_0", 0, 0, -0.26 - Math.abs(s) * 0.18);
      this._rot("R_panel3_0", 0, 0, 0.26 + Math.abs(s) * 0.18);
    }

    // Gyro Healing Ward gentle hover & spin
    this.wardGroup.position.y = Math.sin(t * 2.4) * 0.055;
    this.wardGroup.rotation.y = t * (mode === "blade_fury" ? 3.2 : 0.9);
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    const dt = Math.min(this.clock.getDelta(), 0.05);
    if (this.state.playing) {
      this.animTime += dt * this.state.speed;
    }
    this._applyAnimation(this.animTime);
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }
}

new Workbench3DViewer();
