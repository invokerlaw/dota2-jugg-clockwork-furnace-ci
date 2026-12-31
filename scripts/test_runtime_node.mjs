#!/usr/bin/env node
/**
 * Real Node DOM + Three.js end-to-end runtime regression suite for
 * site/viewer3d.js and site/app.js.
 */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");
const SITE_DIR = path.join(REPO_ROOT, "site");
const VENDOR_ROOT = path.join(SITE_DIR, "vendor", "three");
const REAL_THREE_URL = pathToFileURL(path.join(VENDOR_ROOT, "build", "three.module.min.js")).href;

// Track any unhandled rejections across the entire runtime test
const unhandledRejections = [];
process.on("unhandledRejection", (reason) => {
  unhandledRejections.push(reason);
});

// Virtual "three" wrapper: 100% real Three.js math/SkinnedMesh/AnimationMixer/Camera,
// with headless WebGLRenderer/PMREMGenerator/TextureLoader shims for Node without GPU.
const THREE_SHIM_URL = "data:text/javascript;base64," + Buffer.from(`
export * from ${JSON.stringify(REAL_THREE_URL)};
import * as RealTHREE from ${JSON.stringify(REAL_THREE_URL)};

export class WebGLRenderer {
  constructor() {
    this.domElement = globalThis.document.createElement("canvas");
    this.shadowMap = { enabled: false, type: 0 };
    this.capabilities = { getMaxAnisotropy: () => 4 };
    this.renderCalls = 0;
  }
  setPixelRatio() {}
  setSize(w, h) {
    this.domElement.width = w;
    this.domElement.height = h;
  }
  render() {
    this.renderCalls += 1;
  }
  dispose() {}
}

export class PMREMGenerator {
  constructor() {}
  fromScene() { return { texture: null }; }
  dispose() {}
}

export class TextureLoader extends RealTHREE.TextureLoader {
  load() { return new RealTHREE.Texture(); }
}
`, "utf8").toString("base64");

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === "three") {
      return { url: THREE_SHIM_URL, shortCircuit: true };
    }
    if (specifier.startsWith("three/addons/")) {
      const sub = specifier.slice("three/addons/".length);
      return { url: pathToFileURL(path.join(VENDOR_ROOT, "examples", "jsm", sub)).href, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});

// ---------------------------------------------------------------------------
// Minimal standards-faithful DOM implementation for viewer3d.js & app.js
// ---------------------------------------------------------------------------
class ClassList {
  constructor(el) {
    this._el = el;
    this._set = new Set();
  }
  _syncFromAttr(val) {
    this._set = new Set(String(val || "").split(/\s+/).filter(Boolean));
  }
  add(...names) { names.forEach((n) => this._set.add(n)); }
  remove(...names) { names.forEach((n) => this._set.delete(n)); }
  contains(n) { return this._set.has(n); }
  toggle(n, force) {
    if (force === undefined) {
      if (this._set.has(n)) { this._set.delete(n); return false; }
      this._set.add(n); return true;
    }
    if (force) { this._set.add(n); return true; }
    this._set.delete(n); return false;
  }
  toString() { return Array.from(this._set).join(" "); }
}

function parseSelector(sel) {
  const s = sel.trim();
  if (s.startsWith("#")) return (el) => el.id === s.slice(1);
  if (s.startsWith(".")) {
    const cls = s.slice(1);
    return (el) => el.classList.contains(cls);
  }
  const attrMatch = s.match(/^([a-z0-9_-]*)\[([^=\]]+)(?:=["']?([^"'\]]+)["']?)?\]$/i);
  if (attrMatch) {
    const [, tag, attr, val] = attrMatch;
    return (el) => {
      if (tag && el.tagName.toLowerCase() !== tag.toLowerCase()) return false;
      const got = el.getAttribute(attr);
      if (got === null || got === undefined) return false;
      return val === undefined ? true : String(got) === val;
    };
  }
  return (el) => el.tagName.toLowerCase() === s.toLowerCase();
}

function camelToDataAttr(prop) {
  return "data-" + prop.replace(/[A-Z]/g, (m) => "-" + m.toLowerCase());
}

class MiniNode {
  constructor(nodeType, tagName = "") {
    this.nodeType = nodeType;
    this.tagName = tagName.toUpperCase();
    this.parentNode = null;
    this.childNodes = [];
    this.children = [];
    this._listeners = new Map();
  }
  appendChild(child) {
    if (child.nodeType === 11) {
      const items = [...child.childNodes];
      child.childNodes = [];
      child.children = [];
      for (const c of items) this.appendChild(c);
      return child;
    }
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.childNodes.push(child);
    if (child.nodeType === 1) this.children.push(child);
    return child;
  }
  removeChild(child) {
    const i = this.childNodes.indexOf(child);
    if (i >= 0) this.childNodes.splice(i, 1);
    const j = this.children.indexOf(child);
    if (j >= 0) this.children.splice(j, 1);
    child.parentNode = null;
    return child;
  }
  replaceChildren(...nodes) {
    for (const c of [...this.childNodes]) c.parentNode = null;
    this.childNodes = [];
    this.children = [];
    for (const n of nodes) this.appendChild(n);
  }
  contains(other) {
    let cur = other;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentNode;
    }
    return false;
  }
  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    const arr = this._listeners.get(type);
    if (!arr) return;
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }
  dispatchEvent(ev) {
    ev.target = ev.target || this;
    let cur = this;
    while (cur) {
      ev.currentTarget = cur;
      const arr = cur._listeners.get(ev.type);
      if (arr) {
        for (const fn of [...arr]) fn.call(cur, ev);
      }
      if (!ev.bubbles) break;
      cur = cur.parentNode;
    }
    return true;
  }
}

class MiniText extends MiniNode {
  constructor(text) {
    super(3, "#text");
    this._text = String(text ?? "");
  }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v ?? ""); }
}

class MiniFragment extends MiniNode {
  constructor() { super(11, "#fragment"); }
}

class MiniElement extends MiniNode {
  constructor(tagName) {
    super(1, tagName);
    this.attributes = new Map();
    this.classList = new ClassList(this);
    this.style = {};
    this._value = "";
    this.disabled = false;
    this.clientWidth = 880;
    this.clientHeight = 640;
    this.dataset = new Proxy({}, {
      get: (_, prop) => {
        if (typeof prop !== "string") return undefined;
        return this.attributes.get(camelToDataAttr(prop));
      },
      set: (_, prop, val) => {
        if (typeof prop === "string") {
          this.attributes.set(camelToDataAttr(prop), String(val));
        }
        return true;
      },
    });
  }
  get id() { return this.attributes.get("id") || ""; }
  set id(v) { this.attributes.set("id", String(v)); }
  get className() { return this.classList.toString(); }
  set className(v) { this.classList._syncFromAttr(v); }
  get content() { return this.attributes.get("content") || ""; }
  set content(v) { this.attributes.set("content", String(v)); }
  get value() { return this._value; }
  set value(v) { this._value = String(v ?? ""); }
  get textContent() {
    return this.childNodes.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    this.replaceChildren(new MiniText(v));
  }
  get innerHTML() { return this._innerHTML || this.textContent; }
  set innerHTML(v) { this._innerHTML = String(v ?? ""); }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === "class") this.classList._syncFromAttr(v);
    if (k === "value") this._value = String(v);
  }
  getAttribute(k) {
    if (k === "class") return this.classList.toString();
    return this.attributes.has(k) ? this.attributes.get(k) : null;
  }
  getRootNode() { return globalThis.document; }
  getBoundingClientRect() { return { left: 0, top: 0, width: this.clientWidth, height: this.clientHeight }; }
  setPointerCapture() {}
  releasePointerCapture() {}
  scrollIntoView() {}
  click() {
    this.dispatchEvent({ type: "click", bubbles: true, target: this, preventDefault() {}, stopPropagation() {} });
  }
  matches(sel) {
    const parts = sel.trim().split(/\s+/);
    return parseSelector(parts[parts.length - 1])(this);
  }
  closest(sel) {
    let cur = this;
    while (cur && cur.nodeType === 1) {
      if (cur.matches(sel)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }
  querySelectorAll(sel) {
    const out = [];
    const parts = sel.trim().split(/\s+/);
    const leafPred = parseSelector(parts[parts.length - 1]);
    const walk = (node) => {
      for (const ch of node.children) {
        if (leafPred(ch)) out.push(ch);
        walk(ch);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) {
    return this.querySelectorAll(sel)[0] || null;
  }
}

function createWorkbenchDom(assetVer = "20261230r7") {
  const root = new MiniElement("html");
  const head = new MiniElement("head");
  const body = new MiniElement("body");
  root.appendChild(head);
  root.appendChild(body);

  const metaVer = new MiniElement("meta");
  metaVer.setAttribute("name", "workbench-asset-version");
  metaVer.setAttribute("content", assetVer);
  head.appendChild(metaVer);

  const ids = [
    ["div", "viewer3d-canvas"],
    ["div", "viewer3d-hud"],
    ["div", "viewer3d-loading"],
    ["div", "v3d-anim-notice"],
    ["div", "v3d-dropzone"],
    ["select", "v3d-anim-select"],
    ["input", "v3d-timeline"],
    ["span", "v3d-time-readout"],
    ["span", "v3d-ward-time-readout"],
    ["div", "v3d-anim-bar"],
    ["div", "v3d-ward-anim-bar"],
    ["div", "v3d-equip-bar"],
    ["button", "v3d-play"],
    ["input", "v3d-speed"],
    ["strong", "v3d-speed-val"],
    ["button", "v3d-skeleton-toggle"],
    ["button", "v3d-reset-cam"],
    ["button", "v3d-spin"],
    ["button", "v3d-equip-all"],
    ["button", "v3d-focus-ward"],
    ["input", "v3d-anim-file"],
    ["strong", "meta-bones"],
    ["strong", "meta-count"],
    ["strong", "meta-duration"],
    ["strong", "meta-fps"],
    ["strong", "meta-size"],
    ["strong", "meta-source"],
    // app.js DOM nodes
    ["span", "project-name"],
    ["span", "project-hero"],
    ["span", "spec-version"],
    ["span", "generated-at"],
    ["div", "kpi-grid"],
    ["div", "slot-pills"],
    ["div", "card-grid"],
    ["tbody", "metrics-tbody"],
    ["div", "gate-list"],
    ["div", "log-list"],
    ["div", "status-filters"],
    ["div", "lightbox"],
    ["div", "lightbox-backdrop"],
    ["button", "lb-close"],
    ["button", "lb-zoom"],
    ["div", "lb-stage"],
    ["button", "lb-prev"],
    ["button", "lb-next"],
    ["h3", "lb-title"],
    ["p", "lb-subtitle"],
    ["img", "lb-img"],
    ["div", "lb-board-tabs"],
    ["div", "lb-metrics"],
  ];

  const byId = new Map();
  for (const [tag, id] of ids) {
    const el = new MiniElement(tag);
    el.id = id;
    body.appendChild(el);
    byId.set(id, el);
  }

  const doc = {
    documentElement: root,
    body,
    head,
    _listeners: new Map(),
    createElement: (tag) => new MiniElement(tag),
    createTextNode: (txt) => new MiniText(txt),
    createDocumentFragment: () => new MiniFragment(),
    getElementById: (id) => byId.get(id) || null,
    querySelectorAll: (sel) => root.querySelectorAll(sel),
    querySelector: (sel) => root.querySelector(sel),
    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, []);
      this._listeners.get(type).push(fn);
    },
    removeEventListener() {},
  };
  return { doc, byId };
}

function createWindowEnv(doc, { href = "http://localhost:8000/workbench/", assetVer = "20261230r7" } = {}) {
  const listeners = new Map();
  const replacedUrls = [];
  const win = {
    document: doc,
    devicePixelRatio: 1,
    __WORKBENCH_ASSET_VER__: assetVer,
    __WORKBENCH_DATA__: null,
    __WORKBENCH_VIEWER__: null,
    location: {
      href,
      replace(u) { replacedUrls.push(u); },
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const arr = listeners.get(type);
      if (!arr) return;
      const i = arr.indexOf(fn);
      if (i >= 0) arr.splice(i, 1);
    },
    dispatchEvent(ev) {
      const arr = listeners.get(ev.type);
      if (arr) for (const fn of [...arr]) fn(ev);
      return true;
    },
    requestAnimationFrame() { return 1; },
  };
  return { win, replacedUrls };
}

// Local disk fetch shim for site/ assets
function makeSiteFetch({ failAnimOnce = false, delayAnimDeferred = null, overrideStatus = null } = {}) {
  let animFailBudget = failAnimOnce ? 1 : 0;
  return async (rawUrl) => {
    const cleanRel = String(rawUrl).replace(/^\.\//, "").split("?")[0];
    if (cleanRel === "data/status.json" && overrideStatus) {
      return {
        ok: true,
        status: 200,
        json: async () => overrideStatus,
        arrayBuffer: async () => new ArrayBuffer(0),
      };
    }
    if (cleanRel === "models/juggernaut_anims.glb") {
      if (animFailBudget > 0) {
        animFailBudget -= 1;
        throw new Error("Simulated network error loading juggernaut_anims.glb");
      }
      if (delayAnimDeferred) {
        await delayAnimDeferred.promise;
      }
    }
    const abs = path.join(SITE_DIR, cleanRel);
    const buf = fs.readFileSync(abs);
    const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
    return {
      ok: true,
      status: 200,
      json: async () => JSON.parse(buf.toString("utf8")),
      arrayBuffer: async () => ab,
    };
  };
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

// Install global shims BEFORE importing viewer3d.js
const statusData = JSON.parse(fs.readFileSync(path.join(SITE_DIR, "data", "status.json"), "utf8"));
const manifestData = JSON.parse(fs.readFileSync(path.join(SITE_DIR, "data", "jugg_animations.json"), "utf8"));

const { doc, byId } = createWorkbenchDom(statusData.project.asset_version);
const { win } = createWindowEnv(doc, { assetVer: statusData.project.asset_version });

globalThis.window = win;
globalThis.document = doc;
globalThis.self = win;
globalThis.requestAnimationFrame = () => 1;
globalThis.CustomEvent = class CustomEvent {
  constructor(type, init = {}) { this.type = type; this.detail = init.detail; }
};
globalThis.ResizeObserver = class ResizeObserver { observe() {} disconnect() {} };

// Import Three.js & GLTFLoader so we can patch GLTFLoader.prototype.loadAsync to read from site/
const THREE = await import("three");
const { GLTFLoader } = await import("three/addons/loaders/GLTFLoader.js");

let activeFetch = makeSiteFetch();
globalThis.fetch = (...args) => activeFetch(...args);

GLTFLoader.prototype.loadAsync = async function (url) {
  const res = await globalThis.fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  const ab = await res.arrayBuffer();
  return new Promise((resolve, reject) => this.parse(ab, "", resolve, reject));
};

// Load the real site/viewer3d.js (auto-instantiates window.__WORKBENCH_VIEWER__)
await import(pathToFileURL(path.join(SITE_DIR, "viewer3d.js")).href);
const viewer = win.__WORKBENCH_VIEWER__;
assert.ok(viewer, "Workbench3DViewer failed to instantiate on window.__WORKBENCH_VIEWER__");

// ===========================================================================
// TEST 1: Boot metadata alignment + pendingHeroClip (named clip & Bind Pose)
//         + concurrent loadFromStatus idempotency
// ===========================================================================
{
  const bootBtns = byId.get("v3d-anim-bar").querySelectorAll("[data-hero-anim]");
  const bootIds = bootBtns.map((b) => b.dataset.heroAnim);
  assert.equal(bootIds[0], "bind", "First hero anim button must be bind");
  assert.deepEqual(
    bootIds.slice(1),
    manifestData.animations.map((a) => a.id),
    "Boot BUILTIN_HERO_ANIM_META IDs must 100% match site/data/jugg_animations.json"
  );

  const animGate = deferred();
  activeFetch = makeSiteFetch({ delayAnimDeferred: animGate });

  const p1 = viewer.loadFromStatus(statusData);
  const p2 = viewer.loadFromStatus(statusData);

  byId.get("v3d-anim-bar").querySelector('[data-hero-anim="taunt"]').click();
  assert.equal(viewer.pendingHeroClip, "taunt");
  byId.get("v3d-anim-bar").querySelector('[data-hero-anim="healing_ward"]').click();
  assert.equal(viewer.pendingHeroClip, "healing_ward");
  byId.get("v3d-anim-bar").querySelector('[data-hero-anim="idle2"]').click();
  assert.equal(viewer.pendingHeroClip, "idle2");

  animGate.resolve();
  await Promise.all([p1, p2]);

  assert.equal(viewer.state.heroAnim, "idle2", "pendingHeroClip 'idle2' was overwritten after anim pack loaded!");
  assert.equal(viewer.heroClips.size, 17, "Expected 17 bound official hero clips");
  const heroRootCount = viewer.heroGroup.children.filter((c) => c === viewer.heroRoot).length;
  assert.equal(heroRootCount, 1, "Duplicate heroRoot mounted in heroGroup!");
  assert.equal(viewer.heroGroup.children.length, 11, `Expected 1 heroRoot + 5 slots + 5 wires = 11, got ${viewer.heroGroup.children.length}`);
  assert.equal(viewer.wardGroup.children.length, 1, "Duplicate wardRoot mounted in wardGroup!");
  console.log("[PASS] T1: Concurrent loadFromStatus idempotent & pendingHeroClip ('idle2') preserved");
}

// ===========================================================================
// TEST 2: Pre-load Bind Pose selection preserved + anim pack failure retry UI
// ===========================================================================
{
  viewer._loadedSignature = null;
  const animGateBind = deferred();
  activeFetch = makeSiteFetch({ delayAnimDeferred: animGateBind });

  const loadTask = viewer.loadFromStatus(statusData);
  byId.get("v3d-anim-bar").querySelector('[data-hero-anim="bind"]').click();
  assert.equal(viewer.pendingHeroClip, "bind", "Clicking Bind Pose before ready must set pendingHeroClip='bind'");

  animGateBind.resolve();
  await loadTask;
  assert.equal(viewer.state.heroAnim, "bind", "Bind Pose selected before load was overwritten to idle!");
  assert.equal(viewer.heroActiveAction, null, "Bind Pose should have no active heroAction");
  console.log("[PASS] T2a: Pre-load Bind Pose selection preserved without reset to idle");

  viewer._loadedSignature = null;
  activeFetch = makeSiteFetch({ failAnimOnce: true });
  await viewer.loadFromStatus(statusData);

  await new Promise((r) => setTimeout(r, 10));
  assert.equal(unhandledRejections.length, 0, `Unexpected unhandledRejection: ${unhandledRejections[0]}`);
  assert.ok(byId.get("v3d-anim-notice").classList.contains("is-error"), "Notice must have is-error on anim load failure");
  const retryBtn = byId.get("v3d-anim-notice").querySelector(".v3d-retry-btn");
  assert.ok(retryBtn, "Retry button .v3d-retry-btn must render on anim load failure");

  viewer.playHeroClip("taunt");
  assert.equal(viewer.pendingHeroClip, "taunt");
  retryBtn.click();
  for (let i = 0; i < 40 && !viewer.heroAnimPackReady; i++) {
    await new Promise((r) => setTimeout(r, 10));
  }
  assert.ok(viewer.heroAnimPackReady, "Retry button failed to recover heroAnimPackReady");
  assert.equal(viewer.state.heroAnim, "taunt", "Retry recovery did not honor pendingHeroClip='taunt'");
  assert.equal(byId.get("v3d-anim-notice").classList.contains("is-error"), false, "Notice should clear is-error after retry succeeds");
  console.log("[PASS] T2b: Anim pack failure renders .v3d-retry-btn, zero unhandledRejection, retry recovers cleanly");
}

// ===========================================================================
// TEST 3: Event delegation (#v3d-anim-bar, #v3d-ward-anim-bar),
//         #v3d-anim-select input/change, frame-0 pose change & ward readout
// ===========================================================================
{
  const getBoneSig = () => {
    const d = viewer.getRigDiagnostics();
    return JSON.stringify([d.wrist_R, d.sword_1, d.head].map((p) => p.map((x) => Math.round(x * 1000))));
  };

  byId.get("v3d-anim-bar").querySelector('[data-hero-anim="bind"]').click();
  const sigBind = getBoneSig();
  byId.get("v3d-anim-bar").querySelector('[data-hero-anim="attack"]').click();
  assert.equal(viewer.state.heroAnim, "attack");
  const sigAttack = getBoneSig();
  assert.notEqual(sigAttack, sigBind, "Frame-0 bone pose did not update when clicking attack button");

  const sel = byId.get("v3d-anim-select");
  sel.value = "blade_fury";
  sel.dispatchEvent({ type: "input", bubbles: true });
  assert.equal(viewer.state.heroAnim, "blade_fury");
  const sigFury = getBoneSig();
  assert.notEqual(sigFury, sigAttack, "Frame-0 pose did not update on #v3d-anim-select input event");

  sel.value = "taunt";
  sel.dispatchEvent({ type: "change", bubbles: true });
  assert.equal(viewer.state.heroAnim, "taunt");
  const sigTaunt = getBoneSig();
  assert.notEqual(sigTaunt, sigFury, "Frame-0 pose did not update on #v3d-anim-select change event");

  const getWardRootPose = () => {
    let pose = null;
    viewer.wardRoot.traverse((o) => {
      if (o.isBone && o.name === "ward_root") {
        pose = [o.position.x, o.position.y, o.position.z, o.rotation.x, o.rotation.y, o.rotation.z]
          .map((n) => Number(n.toFixed(4)));
      }
    });
    return pose;
  };
  byId.get("v3d-ward-anim-bar").querySelector('[data-ward-anim="ACT_DOTA_IDLE"]').click();
  const readoutIdle = byId.get("v3d-ward-time-readout").textContent;
  assert.match(readoutIdle, /\d+\.\d{2}s \/ \d+\.\d{2}s · F\d+\/25/, `Unexpected ward readout: ${readoutIdle}`);
  const wardIdlePose = getWardRootPose();

  byId.get("v3d-ward-anim-bar").querySelector('[data-ward-anim="ACT_DOTA_SPAWN"]').click();
  assert.equal(viewer.state.wardAnim, "ACT_DOTA_SPAWN");
  const wardSpawnPose = getWardRootPose();
  assert.notDeepEqual(wardSpawnPose, wardIdlePose, "Ward frame-0 pose did not change between IDLE and SPAWN");
  const readoutSpawn = byId.get("v3d-ward-time-readout").textContent;
  assert.match(readoutSpawn, /\d+\.\d{2}s \/ 1\.40s · F\d+\/25/, `Unexpected ward spawn readout: ${readoutSpawn}`);
  console.log("[PASS] T3: Event delegation, select input/change, frame-0 pose updates, and ward readout verified");
}

// ===========================================================================
// TEST 4: All 17 hero clips via viewer3d.js runtime -> gripToPalmMm <= 25.0 mm
// ===========================================================================
{
  let worstMm = 0;
  let taunt08Mm = null;
  for (const clipName of viewer.heroClips.keys()) {
    viewer.playHeroClip(clipName);
    const action = viewer.heroActiveAction;
    const clip = action.getClip();
    const steps = Math.max(20, Math.ceil(clip.duration * 30));
    let clipMax = 0;
    for (let s = 0; s <= steps; s++) {
      const t = (clip.duration * s) / steps;
      action.time = Math.min(t, Math.max(0, clip.duration - 1e-4));
      viewer.heroMixer.update(0);
      const diag = viewer.getRigDiagnostics();
      assert.ok(Number.isFinite(diag.gripToPalmMm), `Invalid gripToPalmMm on ${clipName} @ t=${t}`);
      clipMax = Math.max(clipMax, diag.gripToPalmMm);
      if (clipName === "taunt" && Math.abs(t - 0.8) <= 0.04) {
        taunt08Mm = diag.gripToPalmMm;
      }
      assert.ok(
        diag.gripToPalmMm <= 25.0,
        `Runtime gripToPalmMm exceeded 25mm on '${clipName}' @ t=${t.toFixed(3)}s: ${diag.gripToPalmMm.toFixed(2)} mm`
      );
    }
    worstMm = Math.max(worstMm, clipMax);
  }
  assert.ok(taunt08Mm !== null && taunt08Mm <= 25.0, `taunt @ 0.8s gripToPalmMm=${taunt08Mm} > 25mm`);
  console.log(`[PASS] T4: All 17 runtime clips gripToPalmMm <= 25.0 mm (max=${worstMm.toFixed(2)} mm, taunt@0.8s=${taunt08Mm.toFixed(2)} mm)`);
}

// ===========================================================================
// TEST 5: Default camera NDC frustum check (attack & taunt in [-0.96, +0.96])
//         across both desktop (880x640) and mobile (375x400) canvas sizes
// ===========================================================================
{
  const weaponMesh = viewer.slotEntries.get("05_Weapon").mesh;
  const baseMesh = viewer.baseMesh;
  const viewports = [
    { name: "desktop_880x640", w: 880, h: 640 },
    { name: "mobile_375x400", w: 375, h: 400 },
  ];
  const tmp = new THREE.Vector3();

  for (const vp of viewports) {
    byId.get("viewer3d-canvas").clientWidth = vp.w;
    byId.get("viewer3d-canvas").clientHeight = vp.h;
    viewer._resize();
    viewer.setCameraPreset("iso");
    viewer.camera.updateMatrixWorld(true);
    viewer.camera.updateProjectionMatrix();

    for (const clipName of ["attack", "taunt"]) {
      viewer.playHeroClip(clipName);
      const action = viewer.heroActiveAction;
      const clip = action.getClip();
      const steps = Math.ceil(clip.duration * 30);
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (let s = 0; s <= steps; s++) {
        const t = (clip.duration * s) / steps;
        action.time = Math.min(t, Math.max(0, clip.duration - 1e-4));
        viewer.heroMixer.update(0);
        viewer.heroRoot.updateMatrixWorld(true);
        viewer.masterSkeleton.update();
        for (const m of [weaponMesh, baseMesh]) {
          m.updateMatrixWorld(true);
          const pa = m.geometry.attributes.position;
          for (let i = 0; i < pa.count; i++) {
            m.getVertexPosition(i, tmp);
            tmp.applyMatrix4(m.matrixWorld);
            tmp.project(viewer.camera);
            if (tmp.x < minX) minX = tmp.x;
            if (tmp.x > maxX) maxX = tmp.x;
            if (tmp.y < minY) minY = tmp.y;
            if (tmp.y > maxY) maxY = tmp.y;
          }
        }
      }
      assert.ok(
        minX >= -0.96 && maxX <= 0.96 && minY >= -0.96 && maxY <= 0.96,
        `NDC clip on ${vp.name} ${clipName}: X=[${minX.toFixed(3)}, ${maxX.toFixed(3)}], Y=[${minY.toFixed(3)}, ${maxY.toFixed(3)}]`
      );
    }
  }
  console.log("[PASS] T5: Default camera NDC X/Y within [-0.96, +0.96] for attack & taunt on desktop & mobile");
}

// ===========================================================================
// TEST 6: site/app.js asset_version cache-busting window.location.replace
// ===========================================================================
{
  const appSource = fs.readFileSync(path.join(SITE_DIR, "app.js"), "utf8");

  async function runAppCase({ localVer, remoteVer, href }) {
    const { doc: appDoc } = createWorkbenchDom(localVer);
    const { win: appWin, replacedUrls } = createWindowEnv(appDoc, { href, assetVer: localVer });
    const fakeStatus = {
      ...statusData,
      project: { ...statusData.project, asset_version: remoteVer },
    };
    const sandbox = {
      window: appWin,
      document: appDoc,
      URL,
      CustomEvent: globalThis.CustomEvent,
      fetch: makeSiteFetch({ overrideStatus: fakeStatus }),
      console,
    };
    vm.runInNewContext(appSource, sandbox, { filename: "site/app.js" });
    await new Promise((r) => setTimeout(r, 15));
    return replacedUrls;
  }

  const repA = await runAppCase({
    localVer: "20261230r6",
    remoteVer: "20261230r7",
    href: "http://localhost:8000/workbench/",
  });
  assert.equal(repA.length, 1, `Expected 1 location.replace on stale version, got ${repA.length}`);
  assert.equal(new URL(repA[0]).searchParams.get("v"), "20261230r7");

  const repB = await runAppCase({
    localVer: "20261230r7",
    remoteVer: "20261230r7",
    href: "http://localhost:8000/workbench/",
  });
  assert.equal(repB.length, 0, "Must not call location.replace when versions match");

  const repC = await runAppCase({
    localVer: "20261230r6",
    remoteVer: "20261230r7",
    href: "http://localhost:8000/workbench/?v=20261230r7",
  });
  assert.equal(repC.length, 0, "Must not loop location.replace when URL already carries latest ?v=");

  console.log("[PASS] T6: site/app.js cache-busting window.location.replace verified (stale/match/no-loop)");
}

assert.equal(unhandledRejections.length, 0, `Unhandled rejections occurred: ${unhandledRejections}`);

// ===========================================================================
// TEST 7: Default pure-mecha hidden baseMode + 52-bone rig active + 6/6 5-ch PBR
//         + xray/solid self-check toggles
// ===========================================================================
{
  assert.equal(viewer.state.baseMode, "hidden", "Default baseMode must be 'hidden'");
  assert.equal(viewer.baseMesh.visible, false, "juggernaut_base mesh must be hidden by default");
  assert.equal(viewer.masterSkeleton.bones.length, 52, "52-bone masterSkeleton must remain active while baseMesh is hidden");

  for (const [slotId, entry] of viewer.slotEntries.entries()) {
    const mat = entry.mesh.material;
    assert.ok(mat.map, `${slotId} missing map`);
    assert.ok(mat.normalMap, `${slotId} missing normalMap`);
    assert.ok(mat.metalnessMap, `${slotId} missing metalnessMap`);
    assert.ok(mat.roughnessMap, `${slotId} missing roughnessMap`);
    assert.ok(mat.emissiveMap, `${slotId} missing emissiveMap`);
    assert.equal(mat.metalness, 1.0, `${slotId} metalness must be 1.0 with metalnessMap`);
    assert.equal(mat.roughness, 1.0, `${slotId} roughness must be 1.0 with roughnessMap`);
    assert.equal(mat.emissive.getHex(), 0xffffff, `${slotId} emissive tint must be 0xffffff`);
    assert.equal(mat.emissiveIntensity, 1.35, `${slotId} emissiveIntensity must be 1.35`);
  }

  // Toggle X-Ray & Solid Workshop envelope check modes and verify clean restore to hidden
  viewer.state.baseMode = "xray";
  viewer._applyBaseMaterial();
  assert.equal(viewer.baseMesh.visible, true, "baseMesh must be visible in xray mode");
  assert.equal(viewer.baseMesh.material.transparent, true, "xray mode must use transparent material");

  viewer.state.baseMode = "solid";
  viewer._applyBaseMaterial();
  assert.equal(viewer.baseMesh.visible, true, "baseMesh must be visible in solid Workshop check mode");
  assert.ok(viewer.baseMesh.material.map, "solid mode must bind original juggernaut_base color map");

  viewer.state.baseMode = "hidden";
  viewer._applyBaseMaterial();
  assert.equal(viewer.baseMesh.visible, false, "baseMesh must hide again when returning to hidden mode");
  console.log("[PASS] T7: Default hidden pure-mecha mode, 52-bone active rig, 6/6 5-ch PBR, and xray/solid toggles verified");
}

console.log("ALL 7 NODE DOM + THREE.JS RUNTIME REGRESSION TESTS PASSED!");
