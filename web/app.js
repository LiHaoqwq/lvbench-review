(() => {
  const $ = (id) => document.getElementById(id);

  const els = {
    list: $("item-list"),
    filter: $("item-filter"),
    player: $("player"),
    empty: $("player-empty"),
    missing: $("player-missing"),
    curTime: $("cur-time"),
    durTime: $("dur-time"),
    intervalMark: $("interval-mark"),
    itemMeta: $("item-meta"),
    itemTitle: $("item-title"),
    statusPill: $("status-pill"),
    question: $("question"),
    answer: $("answer"),
    description: $("description"),
    intervalIndex: $("interval-index"),
    intervalList: $("interval-list"),
    editStart: $("edit-start"),
    editEnd: $("edit-end"),
    btnPlay: $("btn-play"),
    btnPlayStart: $("btn-play-start"),
    clipTrack: $("clip-track"),
    clipEvidence: $("clip-evidence"),
    clipHead: $("clip-head"),
    clipMarkStart: $("clip-mark-start"),
    clipMarkEnd: $("clip-mark-end"),
    clipWinStart: $("clip-win-start"),
    clipWinEnd: $("clip-win-end"),
    toast: $("toast"),
    modal: $("modal"),
    modalTitle: $("modal-title"),
    modalBody: $("modal-body"),
    modalOk: $("modal-ok"),
    modalCancel: $("modal-cancel"),
    help: $("help-modal"),
    btnRestore: $("btn-restore"),
    btnDelete: $("btn-delete"),
    statDone: $("stat-done"),
    statPending: $("stat-pending"),
    statModified: $("stat-modified"),
    statDeleted: $("stat-deleted"),
    statTotal: $("stat-total"),
    brandSub: $("brand-sub"),
  };

  const state = {
    items: [],
    current: null,
    currentQaId: null,
    prevQaId: null,
    prevIntervalIndex: 0,
    nextQaId: null,
    nextIntervalIndex: 0,
    nextPendingQaId: null,
    nextPendingIntervalIndex: 0,
    firstPendingQaId: null,
    firstPendingIntervalIndex: 0,
    intervalIndex: 0,
    filter: "pending",
    query: "",
    dirty: false,
    stopAtEnd: true,
    draggingClip: false,
    clipPad: 20,
  };

  const STATUS_TEXT = {
    pending: "未处理",
    passed: "已通过",
    modified: "已修改",
    deleted: "已删除",
  };

  function toast(msg, isError = false) {
    els.toast.hidden = false;
    els.toast.textContent = msg;
    els.toast.classList.toggle("error", isError);
    clearTimeout(toast._t);
    toast._t = setTimeout(() => {
      els.toast.hidden = true;
    }, 2600);
  }

  async function api(url, options) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || res.statusText);
    return data;
  }

  function parseTs(text) {
    const parts = String(text || "").trim().split(":");
    if (parts.length === 2) return Number(parts[0]) * 60 + Number(parts[1]);
    if (parts.length === 3) return Number(parts[0]) * 3600 + Number(parts[1]) * 60 + Number(parts[2]);
    throw new Error("时间格式应为 MM:SS 或 HH:MM:SS");
  }

  function formatTs(sec) {
    if (!Number.isFinite(sec) || sec < 0) sec = 0;
    const total = Math.round(sec);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    if (h > 0) return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function currentInterval() {
    const intervals = state.current?.intervals || [];
    return intervals[state.intervalIndex] || null;
  }

  function confirmDialog(title, body, okText = "确认") {
    return new Promise((resolve) => {
      els.modal.hidden = false;
      els.modalTitle.textContent = title;
      els.modalBody.textContent = body;
      els.modalOk.textContent = okText;
      const done = (val) => {
        els.modal.hidden = true;
        els.modalOk.onclick = null;
        els.modalCancel.onclick = null;
        resolve(val);
      };
      els.modalOk.onclick = () => done(true);
      els.modalCancel.onclick = () => done(false);
    });
  }

  function applyCounts(counts) {
    if (!counts) return;
    els.statDone.textContent = counts.done ?? 0;
    els.statPending.textContent = counts.pending ?? 0;
    els.statModified.textContent = counts.modified ?? 0;
    els.statDeleted.textContent = counts.deleted ?? 0;
    els.statTotal.textContent = counts.total ?? 0;
    if (els.brandSub && counts.qa_total != null) {
      els.brandSub.textContent = `按 start_time 逐段核对 · ${counts.total} 个片段 / ${counts.qa_total} 条 JSON（Ctrl+F 的 3700+ 含重复的 video_start_time）`;
    }
  }

  function isActiveRow(it) {
    return it.qa_id === state.currentQaId && Number(it.interval_index) === Number(state.intervalIndex);
  }

  function renderList() {
    const q = state.query.trim().toLowerCase();
    const rows = state.items.filter((it) => {
      if (state.filter !== "all" && it.status !== state.filter) return false;
      if (!q) return true;
      return (
        it.qa_id.toLowerCase().includes(q) ||
        (it.video_id || "").toLowerCase().includes(q) ||
        (it.start_time || "").toLowerCase().includes(q) ||
        (it.end_time || "").toLowerCase().includes(q) ||
        (it.description || "").toLowerCase().includes(q) ||
        (it.question || "").toLowerCase().includes(q)
      );
    });
    els.list.innerHTML = rows
      .map((it) => {
        const active = isActiveRow(it) ? " active" : "";
        const nth = `${(it.interval_index ?? 0) + 1}/${it.n_intervals || 1}`;
        return `<button type="button" class="item-row ${it.status}${active}" data-id="${it.qa_id}" data-iv="${it.interval_index}">
          <small>#${it.seq} · ${escapeHtml(it.video_id || "")} · 第 ${nth} 段</small>
          <span class="tag">${STATUS_TEXT[it.status] || it.status} · ${escapeHtml(it.start_time || "")} → ${escapeHtml(it.end_time || "")}</span>
          <div class="q">${escapeHtml(it.description || it.question || it.qa_id)}</div>
        </button>`;
      })
      .join("") || `<div class="player-empty" style="position:static;padding:16px">没有匹配的片段</div>`;
    const activeEl = els.list.querySelector(".item-row.active");
    if (activeEl) activeEl.scrollIntoView({ block: "nearest" });
  }

  function escapeHtml(s) {
    return String(s)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function renderIntervalList() {
    const intervals = state.current?.intervals || [];
    els.intervalList.innerHTML = intervals
      .map((iv, i) => {
        const active = i === state.intervalIndex ? " active" : "";
        const tag = STATUS_TEXT[iv.status] || "未处理";
        return `<button type="button" class="iv-row ${iv.status || "pending"}${active}" data-iv="${i}">
          <b>${iv.start_time} → ${iv.end_time}</b>
          <span>${tag} · ${escapeHtml(iv.description || "")}</span>
        </button>`;
      })
      .join("");
  }

  function fillEditorFromInterval() {
    const iv = currentInterval();
    els.editStart.value = iv?.start_time || "";
    els.editEnd.value = iv?.end_time || "";
    state.dirty = false;
  }

  function activeTimes() {
    const iv = currentInterval();
    let start = Number(iv?.start_sec) || 0;
    let end = Number(iv?.end_sec) || start;
    try {
      if (els.editStart.value) start = parseTs(els.editStart.value);
      if (els.editEnd.value) end = parseTs(els.editEnd.value);
    } catch (_) {}
    if (end < start) end = start;
    return { start, end };
  }

  function clipWindow() {
    const { start, end } = activeTimes();
    const duration = Number(els.player.duration);
    const hasDur = Number.isFinite(duration) && duration > 0;
    const winStart = Math.max(0, start - state.clipPad);
    const rawEnd = end + state.clipPad;
    const winEnd = hasDur ? Math.min(duration, rawEnd) : rawEnd;
    return { start, end, winStart, winEnd: Math.max(winEnd, winStart + 0.1) };
  }

  function timeToPct(time, win) {
    const span = win.winEnd - win.winStart;
    if (span <= 0) return 0;
    return Math.min(1, Math.max(0, (time - win.winStart) / span));
  }

  function pctToTime(pct, win) {
    return win.winStart + Math.min(1, Math.max(0, pct)) * (win.winEnd - win.winStart);
  }

  function updateClipBar() {
    if (!els.clipTrack) return;
    const win = clipWindow();
    const left = timeToPct(win.start, win) * 100;
    const right = timeToPct(win.end, win) * 100;
    els.clipEvidence.style.left = `${left}%`;
    els.clipEvidence.style.width = `${Math.max(0.8, right - left)}%`;
    els.clipMarkStart.style.left = `${left}%`;
    els.clipMarkEnd.style.left = `${right}%`;
    els.clipHead.style.left = `${timeToPct(els.player.currentTime || win.start, win) * 100}%`;
    if (els.clipWinStart) els.clipWinStart.textContent = formatTs(win.winStart);
    if (els.clipWinEnd) els.clipWinEnd.textContent = formatTs(win.winEnd);
  }

  function seekFromClipEvent(event) {
    const rect = els.clipTrack.getBoundingClientRect();
    if (!rect.width) return;
    const pct = (event.clientX - rect.left) / rect.width;
    const win = clipWindow();
    const t = pctToTime(pct, win);
    if (els.player.src) els.player.currentTime = t;
    updateClipBar();
  }

  function seekToIntervalStart() {
    const iv = currentInterval();
    if (!iv || !els.player.src) return;
    const t = Number(iv.start_sec) || 0;
    const apply = () => {
      try { els.player.currentTime = t; } catch (_) {}
      updateClipBar();
    };
    if (els.player.readyState >= 1) apply();
    else els.player.addEventListener("loadedmetadata", apply, { once: true });
  }

  function playFromCurrent() {
    if (!els.player.src) return;
    const win = clipWindow();
    const now = els.player.currentTime || 0;
    if (now < win.winStart - 0.2 || now > win.winEnd + 0.2) {
      els.player.currentTime = Math.min(Math.max(now, win.winStart), win.winEnd);
    }
    els.player.play().catch(() => {});
  }

  function playFromStart() {
    const iv = currentInterval();
    if (!iv || !els.player.src) return;
    els.player.currentTime = Number(iv.start_sec) || 0;
    updateClipBar();
    els.player.play().catch(() => {});
  }

  function renderCurrent() {
    const pack = state.current;
    if (!pack) {
      els.itemMeta.textContent = "—";
      els.itemTitle.textContent = "没有可显示的条目";
      els.question.textContent = "—";
      els.answer.textContent = "—";
      els.description.textContent = "全部条目已处理完毕。可在左侧切换筛选查看已处理记录。";
      els.intervalIndex.textContent = "0 / 0";
      els.intervalList.innerHTML = "";
      els.player.removeAttribute("src");
      els.player.load();
      els.empty.hidden = false;
      els.missing.hidden = true;
      return;
    }

    const item = pack.item;
    const n = (pack.intervals || []).length;
    if (state.intervalIndex >= n) state.intervalIndex = Math.max(0, n - 1);
    const iv = currentInterval();
    const idx = (pack.index ?? 0) + 1;
    els.itemMeta.textContent = `#${idx} · ${item.video_id} · ${item.difficulty || ""} · ${item.question_type || ""} · query ${item.query_time || ""}`;
    els.itemTitle.textContent = item.qa_id;
    els.question.textContent = item.question || "—";
    els.answer.textContent = item.canonical_answer || "—";
    els.description.textContent = iv?.description || "（无描述）";
    els.intervalIndex.textContent = n ? `${state.intervalIndex + 1} / ${n}` : "0 / 0";
    els.intervalMark.textContent = iv ? `区间 ${iv.start_time} → ${iv.end_time}` : "";

    const status = iv?.status || pack.status || "pending";
    const qaDeleted = pack.qa_status === "deleted";
    els.statusPill.textContent = STATUS_TEXT[status] || status;
    els.statusPill.className = `status-pill ${status}`;
    els.btnRestore.hidden = !qaDeleted;
    els.btnDelete.hidden = qaDeleted;

    fillEditorFromInterval();
    renderIntervalList();

    if (!pack.video_exists) {
      els.player.removeAttribute("src");
      els.player.load();
      els.empty.hidden = true;
      els.missing.hidden = false;
      els.missing.textContent = `找不到视频：LVBench/videos/${item.video_id}.mp4`;
      return;
    }
    els.empty.hidden = true;
    els.missing.hidden = true;
    const nextSrc = encodeURI(pack.video_url);
    const abs = new URL(nextSrc, location.href).href;
    if (els.player.src !== abs) {
      els.player.src = nextSrc;
      els.player.load();
    }
    seekToIntervalStart();
  }

  function applyPayload(data, keepInterval = false) {
    if (data.counts) applyCounts(data.counts);
    if (data.items) state.items = data.items;
    if ("current" in data) state.current = data.current;
    if ("current_qa_id" in data) state.currentQaId = data.current_qa_id;
    if ("prev_qa_id" in data) state.prevQaId = data.prev_qa_id;
    if ("next_qa_id" in data) state.nextQaId = data.next_qa_id;
    if ("next_pending_qa_id" in data) state.nextPendingQaId = data.next_pending_qa_id;
    if ("first_pending_qa_id" in data) state.firstPendingQaId = data.first_pending_qa_id;
    if ("prev_interval_index" in data) state.prevIntervalIndex = data.prev_interval_index ?? 0;
    if ("next_interval_index" in data) state.nextIntervalIndex = data.next_interval_index ?? 0;
    if ("next_pending_interval_index" in data) state.nextPendingIntervalIndex = data.next_pending_interval_index ?? 0;
    if ("first_pending_interval_index" in data) state.firstPendingIntervalIndex = data.first_pending_interval_index ?? 0;
    if (data.current && "interval_index" in data.current) {
      state.intervalIndex = data.current.interval_index;
    } else if ("current_interval_index" in data) {
      state.intervalIndex = data.current_interval_index;
    } else if (!keepInterval) {
      state.intervalIndex = 0;
    }
    renderList();
    renderCurrent();
    if (data.all_done) toast("全部片段已处理完成");
  }

  async function loadState(qaId, intervalIndex) {
    const params = new URLSearchParams();
    if (qaId) params.set("qa_id", qaId);
    if (intervalIndex != null) params.set("interval", String(intervalIndex));
    const q = params.toString() ? `?${params}` : "";
    const data = await api(`/api/state${q}`);
    applyPayload(data, true);
  }

  async function loadItem(qaId, intervalIndex = 0) {
    if (state.dirty) {
      const ok = await confirmDialog("有未保存的时间修改", "切换片段将丢弃当前输入的时间，是否继续？", "继续");
      if (!ok) return;
    }
    const data = await api(`/api/item/${encodeURIComponent(qaId)}?interval=${encodeURIComponent(intervalIndex)}`);
    applyPayload({ ...data, items: state.items }, true);
  }

  async function passCurrent() {
    if (!state.currentQaId || state.current?.qa_status === "deleted") return;
    if (state.dirty) {
      const ok = await confirmDialog("时间已改但未保存", "要通过当前片段并忽略未保存的时间吗？", "仍然通过");
      if (!ok) return;
    }
    const data = await api("/api/pass", {
      method: "POST",
      body: JSON.stringify({
        qa_id: state.currentQaId,
        interval_index: state.intervalIndex,
      }),
    });
    toast("本段已通过，进入下一段未处理");
    await refreshAfterMutation(data);
  }

  async function saveTime() {
    if (!state.currentQaId || !currentInterval()) return;
    if (state.current.status === "deleted") {
      toast("已删除的条目请先恢复再修改", true);
      return;
    }
    const start = els.editStart.value.trim();
    const end = els.editEnd.value.trim();
    try {
      parseTs(start);
      parseTs(end);
    } catch (err) {
      toast(err.message, true);
      return;
    }
    const data = await api("/api/modify", {
      method: "POST",
      body: JSON.stringify({
        qa_id: state.currentQaId,
        interval_index: state.intervalIndex,
        start_time: start,
        end_time: end,
      }),
    });
    state.dirty = false;
    toast("已保存本段时间，记为已处理");
    applyPayload({ ...data, items: patchSegmentStatus(state.items, state.currentQaId, state.intervalIndex, "modified") }, true);
  }

  function patchSegmentStatus(items, qaId, intervalIndex, status) {
    return items.map((it) =>
      it.qa_id === qaId && Number(it.interval_index) === Number(intervalIndex)
        ? { ...it, status }
        : it
    );
  }

  async function refreshAfterMutation(data) {
    const target = data.moved_to || data.next_pending_qa_id || data.current_qa_id;
    const iv = data.moved_to_interval ?? data.next_pending_interval_index ?? data.current_interval_index ?? 0;
    await loadState(target, iv);
  }

  async function deleteCurrent() {
    if (!state.currentQaId || state.current?.status === "deleted") return;
    const ok = await confirmDialog(
      "删除这条 JSON 数据？",
      `${state.currentQaId}\n删除后会写入日志，并可在“已删除”列表中恢复。`,
      "确认删除"
    );
    if (!ok) return;
    const data = await api("/api/delete", {
      method: "POST",
      body: JSON.stringify({ qa_id: state.currentQaId }),
    });
    toast("已删除该条数据");
    await refreshAfterMutation(data);
  }

  async function deleteInterval() {
    if (!state.currentQaId || !currentInterval()) return;
    if (state.current.status === "deleted") return;
    const onlyOne = (state.current.intervals || []).length <= 1;
    const ok = await confirmDialog(
      onlyOne ? "这是最后一段区间" : "删除当前证据区间？",
      onlyOne ? "删除后整条 JSON 数据也会被删除。" : currentInterval().description || "",
      "确认删除"
    );
    if (!ok) return;
    const data = await api("/api/delete_interval", {
      method: "POST",
      body: JSON.stringify({
        qa_id: state.currentQaId,
        interval_index: state.intervalIndex,
      }),
    });
    toast(onlyOne ? "已删除该条数据" : "已删除该区间");
    if (onlyOne || data.moved_to) await refreshAfterMutation(data);
    else applyPayload({ ...data, items: state.items }, true);
  }

  async function restoreCurrent() {
    if (!state.currentQaId) return;
    const qaId = state.currentQaId;
    await api("/api/restore", {
      method: "POST",
      body: JSON.stringify({ qa_id: qaId }),
    });
    toast("已恢复该条数据");
    await loadState(qaId);
  }

  function setFromPlayer(which) {
    if (!els.player.src) return;
    const value = formatTs(els.player.currentTime);
    if (which === "start") els.editStart.value = value;
    else els.editEnd.value = value;
    state.dirty = true;
    updateClipBar();
    toast(`已填入${which === "start" ? "开始" : "结束"}时间 ${value}，请点保存`);
  }

  function shiftTime(delta) {
    if (!els.player.src) return;
    const next = Math.max(0, (els.player.currentTime || 0) + delta);
    els.player.currentTime = next;
  }

  function selectInterval(i) {
    const n = state.current?.intervals?.length || 0;
    if (!n) return;
    state.intervalIndex = (i + n) % n;
    fillEditorFromInterval();
    renderIntervalList();
    const iv = currentInterval();
    els.description.textContent = iv?.description || "（无描述）";
    els.intervalIndex.textContent = `${state.intervalIndex + 1} / ${n}`;
    els.intervalMark.textContent = iv ? `区间 ${iv.start_time} → ${iv.end_time}` : "";
    if (iv?.status) {
      els.statusPill.textContent = STATUS_TEXT[iv.status] || iv.status;
      els.statusPill.className = `status-pill ${iv.status}`;
    }
    renderList();
    seekToIntervalStart();
    updateClipBar();
  }

  els.player.addEventListener("timeupdate", () => {
    els.curTime.textContent = formatTs(els.player.currentTime);
    if (!state.draggingClip) updateClipBar();
    if (!state.stopAtEnd || els.player.paused) return;
    const win = clipWindow();
    if (els.player.currentTime >= win.winEnd - 0.05) {
      els.player.pause();
      els.player.currentTime = win.winEnd;
      updateClipBar();
    }
  });
  els.player.addEventListener("loadedmetadata", () => {
    els.durTime.textContent = formatTs(els.player.duration);
    seekToIntervalStart();
    updateClipBar();
  });
  els.player.addEventListener("play", () => {
    els.btnPlay.textContent = "暂停";
  });
  els.player.addEventListener("pause", () => {
    els.btnPlay.textContent = "播放";
  });
  els.player.addEventListener("error", () => {
    const item = state.current?.item;
    els.missing.hidden = false;
    els.missing.textContent = item
      ? `视频加载失败：${item.video_id}.mp4`
      : "视频加载失败";
  });

  $("btn-play").addEventListener("click", () => {
    if (!els.player.src) return;
    if (els.player.paused) playFromCurrent();
    else els.player.pause();
  });
  $("btn-play-start").addEventListener("click", () => {
    if (!els.player.src) return;
    playFromStart();
  });
  els.clipTrack.addEventListener("pointerdown", (e) => {
    state.draggingClip = true;
    els.clipTrack.setPointerCapture(e.pointerId);
    seekFromClipEvent(e);
  });
  els.clipTrack.addEventListener("pointermove", (e) => {
    if (state.draggingClip) seekFromClipEvent(e);
  });
  els.clipTrack.addEventListener("pointerup", () => { state.draggingClip = false; });
  els.clipTrack.addEventListener("pointercancel", () => { state.draggingClip = false; });
  $("btn-back5").addEventListener("click", () => shiftTime(-5));
  $("btn-back1").addEventListener("click", () => shiftTime(-1));
  $("btn-fwd1").addEventListener("click", () => shiftTime(1));
  $("btn-fwd5").addEventListener("click", () => shiftTime(5));
  $("rate").addEventListener("change", (e) => {
    els.player.playbackRate = Number(e.target.value) || 1;
  });
  $("loop-interval").addEventListener("change", (e) => {
    state.stopAtEnd = e.target.checked;
  });
  $("btn-set-start").addEventListener("click", () => setFromPlayer("start"));
  $("btn-set-end").addEventListener("click", () => setFromPlayer("end"));
  $("btn-save-time").addEventListener("click", () => saveTime().catch((e) => toast(e.message, true)));
  $("btn-del-iv").addEventListener("click", () => deleteInterval().catch((e) => toast(e.message, true)));
  $("btn-prev-iv").addEventListener("click", () => selectInterval(state.intervalIndex - 1));
  $("btn-next-iv").addEventListener("click", () => selectInterval(state.intervalIndex + 1));
  $("btn-pass").addEventListener("click", () => passCurrent().catch((e) => toast(e.message, true)));
  $("btn-delete").addEventListener("click", () => deleteCurrent().catch((e) => toast(e.message, true)));
  $("btn-restore").addEventListener("click", () => restoreCurrent().catch((e) => toast(e.message, true)));
  $("btn-prev").addEventListener("click", () => {
    if (state.prevQaId) loadItem(state.prevQaId, state.prevIntervalIndex).catch((e) => toast(e.message, true));
  });
  $("btn-next").addEventListener("click", () => {
    if (state.nextQaId) loadItem(state.nextQaId, state.nextIntervalIndex).catch((e) => toast(e.message, true));
  });
  $("btn-next-pending").addEventListener("click", () => {
    const id = state.firstPendingQaId || state.nextPendingQaId;
    const iv = id === state.firstPendingQaId ? state.firstPendingIntervalIndex : state.nextPendingIntervalIndex;
    if (id) loadItem(id, iv).catch((e) => toast(e.message, true));
    else toast("没有未处理的片段了");
  });
  $("btn-help").addEventListener("click", () => { els.help.hidden = false; });
  $("help-close").addEventListener("click", () => { els.help.hidden = true; });
  els.help.addEventListener("click", (e) => { if (e.target === els.help) els.help.hidden = true; });

  els.editStart.addEventListener("input", () => { state.dirty = true; updateClipBar(); });
  els.editEnd.addEventListener("input", () => { state.dirty = true; updateClipBar(); });

  els.list.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-id]");
    if (btn) loadItem(btn.dataset.id, Number(btn.dataset.iv || 0)).catch((err) => toast(err.message, true));
  });
  els.intervalList.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-iv]");
    if (btn) selectInterval(Number(btn.dataset.iv));
  });
  els.filter.addEventListener("input", () => {
    state.query = els.filter.value;
    renderList();
  });
  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.filter = chip.dataset.filter;
      renderList();
    });
  });

  document.addEventListener("keydown", (e) => {
    const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
    if (e.key === "?" || (e.key === "/" && e.shiftKey)) {
      els.help.hidden = !els.help.hidden;
      return;
    }
    if (e.key === "Escape") {
      els.help.hidden = true;
      els.modal.hidden = true;
      return;
    }
    if (typing) {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        saveTime().catch((err) => toast(err.message, true));
      }
      return;
    }
    if (e.key === " " ) {
      e.preventDefault();
      if (!els.player.src) return;
      if (els.player.paused) playFromCurrent();
      else els.player.pause();
    } else if (e.key.toLowerCase() === "r" && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      playFromStart();
    } else if (e.key === "Enter") {
      e.preventDefault();
      passCurrent().catch((err) => toast(err.message, true));
    } else if (e.key === "[") {
      selectInterval(state.intervalIndex - 1);
    } else if (e.key === "]") {
      selectInterval(state.intervalIndex + 1);
    } else if (e.key === "ArrowLeft") {
      shiftTime(-5);
    } else if (e.key === "ArrowRight") {
      shiftTime(5);
    } else if (e.key === ",") {
      shiftTime(-1);
    } else if (e.key === ".") {
      shiftTime(1);
    } else if (e.key.toLowerCase() === "s" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      saveTime().catch((err) => toast(err.message, true));
    } else if (e.key.toLowerCase() === "s") {
      setFromPlayer("start");
    } else if (e.key.toLowerCase() === "e") {
      setFromPlayer("end");
    } else if (e.key === "Delete") {
      deleteCurrent().catch((err) => toast(err.message, true));
    }
  });

  loadState().catch((err) => toast(err.message, true));
})();
