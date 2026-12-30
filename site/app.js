(() => {
  const ASSET_VER =
    window.__WORKBENCH_ASSET_VER__ ||
    document.querySelector('meta[name="workbench-asset-version"]')?.content ||
    "20261230r6";
  const withVer = (url) =>
    url ? `${url}${url.includes("?") ? "&" : "?"}v=${encodeURIComponent(ASSET_VER)}` : url;

  const state = {
    data: null,
    statusFilter: "all",
    selectedSlot: "all",
    lbSlotIndex: 0,
    lbBoardIndex: 0,
    lbZoomed: false,
  };

  const fmtPct = (v) => (v == null ? "—" : `${Number(v).toFixed(2)}%`);
  const fmtNum = (v) => (v == null ? "—" : Number(v).toLocaleString("en-US"));

  function renderKpis(data) {
    const s = data.summary;
    const items = [
      { label: "总槽位数", val: `${s.total_slots} / 6`, cls: "gold", hint: "Head · Back · Arms · Legs · Weapon · Ward" },
      { label: "SDK 双 LoD 通过", val: `${s.sdk_passed_slots} / ${s.total_slots}`, cls: "green", hint: "Binary FBX 0 Fail" },
      { label: "六槽位均值 IoU", val: fmtPct(s.mean_3view_iou_pct), cls: "gold", hint: "正交等比三视图实测" },
      { label: "全套最大 Skewness p95", val: Number(s.max_skewness_p95).toFixed(4), cls: s.max_skewness_p95 <= 0.45 ? "green" : "ember", hint: "红线阈值 <= 0.45" },
      { label: "总悬空 / 离散件", val: String(s.total_floating_parts), cls: s.total_floating_parts === 0 ? "green" : "ember", hint: "BVHTree + 拓扑连通审计" },
      { label: "3D GLB + 图板总重", val: `${Math.round((s.preview_total_kb || 0) + (s.model_total_kb || 0))} KB`, cls: "", hint: `${s.model_count || 7} 个 GLB (${s.model_total_kb || 0} KB) + ${s.preview_count} 图板` },
    ];
    document.getElementById("kpi-grid").innerHTML = items
      .map(
        (k) => `
        <article class="kpi-card">
          <span class="kpi-label">${k.label}</span>
          <strong class="kpi-val ${k.cls}">${k.val}</strong>
          <span class="kpi-hint">${k.hint}</span>
        </article>`
      )
      .join("");
  }

  function renderSlotPills(slots) {
    const el = document.getElementById("slot-pills");
    const buttons = [
      `<button class="slot-pill ${state.selectedSlot === "all" ? "active" : ""}" data-slot="all">全部槽位</button>`,
      ...slots.map(
        (s) =>
          `<button class="slot-pill ${state.selectedSlot === s.slot_id ? "active" : ""}" data-slot="${s.slot_id}">${s.slot_id}</button>`
      ),
    ];
    el.innerHTML = buttons.join("");
    el.querySelectorAll(".slot-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedSlot = btn.dataset.slot;
        renderSlotPills(state.data.slots);
        renderCards(state.data.slots);
      });
    });
  }

  function filteredSlots(slots) {
    return slots.filter((s) => {
      if (state.statusFilter !== "all" && s.status !== state.statusFilter) return false;
      if (state.selectedSlot !== "all" && s.slot_id !== state.selectedSlot) return false;
      return true;
    });
  }

  function renderCards(slots) {
    const list = filteredSlots(slots);
    const grid = document.getElementById("card-grid");
    if (!list.length) {
      grid.innerHTML = `<div class="panel">当前筛选条件下暂无槽位卡片。</div>`;
      return;
    }

    grid.innerHTML = list
      .map((s) => {
        const hero = s.previews[0] || { path: "", label: "No preview", size_kb: 0 };
        const fullIdx = slots.findIndex((x) => x.slot_id === s.slot_id);
        return `
        <article class="slot-card" data-slot-id="${s.slot_id}">
          <div class="card-head">
            <div>
              <h3 class="card-title">${s.title}</h3>
              <p class="card-sub">${s.subtitle}</p>
            </div>
            <span class="badge badge-${s.status}">${s.status_label}</span>
          </div>

          <div class="card-preview-wrap" data-open-lb="${fullIdx}">
            <img src="${withVer(hero.path)}" alt="${s.slot_id} preview" loading="lazy" />
            <div class="preview-overlay">
              <span class="preview-chip">${hero.label}</span>
              <span class="preview-chip">${hero.size_kb} KB · ${s.previews.length} 图板</span>
            </div>
          </div>

          <div class="card-body">
            <div class="card-actions-row">
              <button class="card-3d-btn" data-focus-3d="${s.slot_id}">🧊 3D 试穿聚焦 (${s.model ? `${s.model.size_kb} KB` : "GLB"})</button>
            </div>

            <div class="git-line">
              <span>${s.branch}</span>
              <span class="git-sha">@${s.commit}</span>
            </div>

            <div class="mini-metrics">
              <div class="mini-metric">
                <span>三视图均值 IoU</span>
                <strong>${fmtPct(s.iou.mean)}</strong>
              </div>
              <div class="mini-metric">
                <span>Skewness p95</span>
                <strong>${s.skewness_p95 != null ? s.skewness_p95.toFixed(4) : "—"}</strong>
              </div>
              <div class="mini-metric">
                <span>包络误差 / 净空</span>
                <strong>${s.envelope_note}</strong>
              </div>
              <div class="mini-metric">
                <span>悬空数 · BOM</span>
                <strong>${s.floating_count} · ${s.bom_count} 件</strong>
              </div>
            </div>

            <ul class="item-list resolved">
              ${s.resolved_items.map((item) => `<li>${item}</li>`).join("")}
            </ul>

            ${
              s.blockers.length
                ? `<ul class="item-list blockers">${s.blockers.map((item) => `<li>${item}</li>`).join("")}</ul>`
                : ""
            }
          </div>
        </article>`;
      })
      .join("");

    grid.querySelectorAll("[data-open-lb]").forEach((el) => {
      el.addEventListener("click", () => openLightbox(Number(el.dataset.openLb), 0));
    });
    grid.querySelectorAll("[data-focus-3d]").forEach((btn) => {
      btn.addEventListener("click", () => {
        window.dispatchEvent(new CustomEvent("workbench:select3d", { detail: { slotId: btn.dataset.focus3d } }));
      });
    });
  }

  function renderTable(slots) {
    const tbody = document.getElementById("metrics-tbody");
    tbody.innerHTML = slots
      .map((s) => {
        const iouTrip = `${fmtPct(s.iou.front)} / ${fmtPct(s.iou.side)} / ${fmtPct(s.iou.back_or_top)}`;
        const tris = s.lod0_tris != null ? `${fmtNum(s.lod0_tris)} / ${fmtNum(s.lod1_tris)}` : "SDK PASS";
        return `
        <tr>
          <td><strong>${s.slot_id}</strong></td>
          <td class="mono">${s.branch} <span class="git-sha">@${s.commit}</span></td>
          <td class="mono">${tris}</td>
          <td class="mono">${iouTrip}</td>
          <td class="mono"><strong>${fmtPct(s.iou.mean)}</strong></td>
          <td class="mono">${s.skewness_p95 != null ? s.skewness_p95.toFixed(4) : "—"}</td>
          <td class="mono">${s.envelope_note}</td>
          <td class="mono">${s.floating_count}</td>
          <td><span class="badge badge-${s.status}">${s.status_label}</span></td>
        </tr>`;
      })
      .join("");
  }

  function renderGatesAndLog(data) {
    document.getElementById("gate-list").innerHTML = data.qa_gates
      .map(
        (g) => `
        <div class="gate-row">
          <div class="gate-top">
            <div><span class="gate-id">${g.id}</span> <strong>${g.name}</strong></div>
            <span class="section-sub">${g.scope}</span>
          </div>
          <div class="gate-thresh">${g.threshold}</div>
        </div>`
      )
      .join("");

    document.getElementById("log-list").innerHTML = data.evolution_log
      .map(
        (l) => `
        <div class="log-row">
          <div class="log-top">
            <div><span class="log-tag">${l.tag}</span> <strong>${l.title}</strong></div>
            <span class="log-date">${l.date}</span>
          </div>
          <p class="log-detail">${l.detail}</p>
        </div>`
      )
      .join("");
  }

  function renderLightbox() {
    const slots = state.data.slots;
    const slot = slots[state.lbSlotIndex];
    const board = slot.previews[state.lbBoardIndex] || slot.previews[0];

    document.getElementById("lb-title").textContent = `${slot.title} — ${board.label}`;
    document.getElementById("lb-subtitle").textContent = `${slot.branch} @${slot.commit} · ${board.size_kb} KB`;

    const img = document.getElementById("lb-img");
    img.src = withVer(board.path);
    img.alt = `${slot.slot_id} ${board.label}`;

    const stage = document.getElementById("lb-stage");
    stage.classList.toggle("zoomed", state.lbZoomed);
    document.getElementById("lb-zoom").textContent = state.lbZoomed ? "还原适应" : "缩放 160%";

    const tabs = document.getElementById("lb-board-tabs");
    tabs.innerHTML = slot.previews
      .map(
        (p, idx) =>
          `<button class="lb-btn ${idx === state.lbBoardIndex ? "active" : ""}" data-board-idx="${idx}">${p.label}</button>`
      )
      .join("");
    tabs.querySelectorAll("[data-board-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.lbBoardIndex = Number(btn.dataset.boardIdx);
        renderLightbox();
      });
    });

    document.getElementById("lb-metrics").innerHTML = `
      <span>三视图均值 IoU: <strong>${fmtPct(slot.iou.mean)}</strong></span>
      <span>Skewness p95: <strong>${slot.skewness_p95 != null ? slot.skewness_p95.toFixed(4) : "—"}</strong></span>
      <span>包络/净空: <strong>${slot.envelope_note}</strong></span>
      <span>悬空数: <strong>${slot.floating_count}</strong></span>
      <span>状态: <strong>${slot.status_label}</strong></span>
    `;
  }

  function openLightbox(slotIdx, boardIdx = 0) {
    state.lbSlotIndex = slotIdx;
    state.lbBoardIndex = boardIdx;
    state.lbZoomed = false;
    renderLightbox();
    const lb = document.getElementById("lightbox");
    lb.classList.add("open");
    lb.setAttribute("aria-hidden", "false");
  }

  function closeLightbox() {
    const lb = document.getElementById("lightbox");
    lb.classList.remove("open");
    lb.setAttribute("aria-hidden", "true");
  }

  function wireControls() {
    document.getElementById("status-filters").querySelectorAll(".filter-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.statusFilter = btn.dataset.filter;
        document.querySelectorAll("#status-filters .filter-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        renderCards(state.data.slots);
      });
    });

    document.getElementById("lb-close").addEventListener("click", closeLightbox);
    document.getElementById("lightbox-backdrop").addEventListener("click", closeLightbox);
    document.getElementById("lb-zoom").addEventListener("click", () => {
      state.lbZoomed = !state.lbZoomed;
      renderLightbox();
    });
    document.getElementById("lb-stage").addEventListener("click", () => {
      state.lbZoomed = !state.lbZoomed;
      renderLightbox();
    });
    document.getElementById("lb-prev").addEventListener("click", () => {
      state.lbSlotIndex = (state.lbSlotIndex - 1 + state.data.slots.length) % state.data.slots.length;
      state.lbBoardIndex = 0;
      state.lbZoomed = false;
      renderLightbox();
    });
    document.getElementById("lb-next").addEventListener("click", () => {
      state.lbSlotIndex = (state.lbSlotIndex + 1) % state.data.slots.length;
      state.lbBoardIndex = 0;
      state.lbZoomed = false;
      renderLightbox();
    });

    document.addEventListener("keydown", (ev) => {
      const lb = document.getElementById("lightbox");
      if (!lb.classList.contains("open")) return;
      if (ev.key === "Escape") closeLightbox();
      if (ev.key === "ArrowLeft") document.getElementById("lb-prev").click();
      if (ev.key === "ArrowRight") document.getElementById("lb-next").click();
    });
  }

  async function init() {
    wireControls();
    const res = await fetch(withVer("./data/status.json"), { cache: "no-store" });
    if (!res.ok) throw new Error(`Failed to load status.json (${res.status})`);
    const data = await res.json();
    const remoteVer = data?.project?.asset_version;
    if (remoteVer && remoteVer !== ASSET_VER) {
      const curUrl = new URL(window.location.href);
      if (curUrl.searchParams.get("v") !== remoteVer) {
        curUrl.searchParams.set("v", remoteVer);
        window.location.replace(curUrl.toString());
        return;
      }
    }
    state.data = data;
    window.__WORKBENCH_DATA__ = data;

    document.getElementById("project-name").textContent = data.project.name;
    document.getElementById("project-hero").textContent = data.project.hero;
    document.getElementById("spec-version").textContent = data.project.spec_version;
    document.getElementById("generated-at").textContent = `同步: ${data.project.generated_at_utc}`;

    renderKpis(data);
    renderSlotPills(data.slots);
    renderCards(data.slots);
    renderTable(data.slots);
    renderGatesAndLog(data);

    window.dispatchEvent(new CustomEvent("workbench:data-ready", { detail: data }));
  }

  init().catch((err) => {
    document.getElementById("card-grid").innerHTML = `<div class="panel">数据加载失败: ${err.message}</div>`;
  });
})();
