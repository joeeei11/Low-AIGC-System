import {
  BUDGET_SOURCE_LABELS,
  ENGINE_STATE_LABELS,
  MAX_INPUT_CHARS,
  MODE_LABELS,
  STATUS_LABELS,
  TRANSPORT_LABELS,
  WARNING_TYPE_META,
  applyClearedHistoryTexts,
  applyControlResponse,
  applyWsMessage,
  createInitialState,
  getControlCapabilities,
} from "/state.js";
import { computeWordDiff } from "/diff.js";
import {
  buildDocxBytes,
  importDocumentFile,
  triggerDownloadBlob,
} from "/doc_io.js";

let state = createInitialState();
let ws = null;
let wsLinkState = "connecting"; // "connecting" | "synced" | "reconnecting"
let reconnectAttempts = 0;
let reconnectTimer = null;
let isSubmitting = false;
let controlBusy = false;
let openDetailJobId = null;
let openDetailData = null;
let viewMode = "clean"; // "clean" | "diff"
let reviewDetailJobId = null;
let reviewDetailData = null;
let selectedSegIndex = 0;
let segmentBusyKey = null;
let lastImportedFilename = "";

// DOM references
const el = {
  pillEngine: document.getElementById("pill-engine"),
  pillEngineText: document.getElementById("pill-engine-text"),
  pillDisplay: document.getElementById("pill-display"),
  pillDisplayText: document.getElementById("pill-display-text"),
  pillWs: document.getElementById("pill-ws"),
  pillWsText: document.getElementById("pill-ws-text"),
  powerProfileSelect: document.getElementById("power-profile-select"),
  btnThemeToggle: document.getElementById("btn-theme-toggle"),

  defaultModeBtns: Array.from(document.querySelectorAll("[data-default-mode]")),
  defaultModeSyncNote: document.getElementById("default-mode-sync-note"),

  sourceTextarea: document.getElementById("source-textarea"),
  fileImportInput: document.getElementById("file-import-input"),
  btnImportDoc: document.getElementById("btn-import-doc"),
  importedFilename: document.getElementById("imported-filename"),
  charCounter: document.getElementById("char-counter"),
  charLimitWarning: document.getElementById("char-limit-warning"),
  submitModeSelect: document.getElementById("submit-mode-select"),
  btnClearInput: document.getElementById("btn-clear-input"),
  btnSubmitJob: document.getElementById("btn-submit-job"),
  submitFeedback: document.getElementById("submit-feedback"),

  activeStatusPill: document.getElementById("active-status-pill"),
  activeModeBadge: document.getElementById("active-mode-badge"),
  activeBudgetBadge: document.getElementById("active-budget-badge"),
  activeRewriteRate: document.getElementById("active-rewrite-rate"),
  btnViewClean: document.getElementById("btn-view-clean"),
  btnViewDiff: document.getElementById("btn-view-diff"),
  btnActiveWarnings: document.getElementById("btn-active-warnings"),
  activeWarningsCount: document.getElementById("active-warnings-count"),

  progressLabel: document.getElementById("progress-label"),
  progressPctText: document.getElementById("progress-pct-text"),
  progressBarTrack: document.getElementById("progress-bar-track"),
  progressBarFill: document.getElementById("progress-bar-fill"),
  metricTokEst: document.getElementById("metric-tok-est"),
  metricTokAvg: document.getElementById("metric-tok-avg"),
  metricDuration: document.getElementById("metric-duration"),
  activeErrorBanner: document.getElementById("active-error-banner"),
  previewCompleteBanner: document.getElementById("preview-complete-banner"),

  liveOutputSurface: document.getElementById("live-output-surface"),
  liveOutputEmpty: document.getElementById("live-output-empty"),
  liveOutputContent: document.getElementById("live-output-content"),
  liveOutputCommitted: document.getElementById("live-output-committed"),
  liveOutputStreaming: document.getElementById("live-output-streaming"),
  streamingCursor: document.getElementById("streaming-cursor"),
  liveDiffContent: document.getElementById("live-diff-content"),

  btnPause: document.getElementById("btn-pause"),
  btnResume: document.getElementById("btn-resume"),
  btnCancel: document.getElementById("btn-cancel"),
  btnViewActiveDetail: document.getElementById("btn-view-active-detail"),
  btnExportMd: document.getElementById("btn-export-md"),
  btnExportDocx: document.getElementById("btn-export-docx"),
  btnCopyOutput: document.getElementById("btn-copy-output"),

  queueCountBadge: document.getElementById("queue-count-badge"),
  activeQueueList: document.getElementById("active-queue-list"),
  recentJobsList: document.getElementById("recent-jobs-list"),
  btnClearHistory: document.getElementById("btn-clear-history"),

  statTotalJobs: document.getElementById("stat-total-jobs"),
  statTotalChars: document.getElementById("stat-total-chars"),
  statAvgSpeed: document.getElementById("stat-avg-speed"),
  statLastDuration: document.getElementById("stat-last-duration"),
  statNodeIp: document.getElementById("stat-node-ip"),

  detailModalBackdrop: document.getElementById("detail-modal-backdrop"),
  detailModalTitle: document.getElementById("detail-modal-title"),
  detailStatusPill: document.getElementById("detail-status-pill"),
  detailModeBadge: document.getElementById("detail-mode-badge"),
  detailBudgetBadge: document.getElementById("detail-budget-badge"),
  detailMetaLine: document.getElementById("detail-meta-line"),
  detailLoading: document.getElementById("detail-loading"),
  detailError: document.getElementById("detail-error"),
  detailContent: document.getElementById("detail-content"),
  detailJobError: document.getElementById("detail-job-error"),
  detailClearedNotice: document.getElementById("detail-cleared-notice"),
  btnCloseDetail: document.getElementById("btn-close-detail"),
  btnDetailCopyOutput: document.getElementById("btn-detail-copy-output"),
  btnDetailCopySource: document.getElementById("btn-detail-copy-source"),
  detailControlActions: document.getElementById("detail-control-actions"),
  detailSourceChars: document.getElementById("detail-source-chars"),
  detailOutputChars: document.getElementById("detail-output-chars"),
  detailSourceText: document.getElementById("detail-source-text"),
  detailOutputText: document.getElementById("detail-output-text"),
  detailWarningsSummary: document.getElementById("detail-warnings-summary"),
  detailSegmentsList: document.getElementById("detail-segments-list"),

  clearModalBackdrop: document.getElementById("clear-modal-backdrop"),
  btnCloseClearModal: document.getElementById("btn-close-clear-modal"),
  btnCancelClear: document.getElementById("btn-cancel-clear"),
  btnConfirmClear: document.getElementById("btn-confirm-clear"),

  toastContainer: document.getElementById("toast-container"),
};

// ---------------------------------------------------------------------------
// Utilities: Toast, LAN-Safe Clipboard, Formatting
// ---------------------------------------------------------------------------

function showToast(message, variant = "default") {
  const toast = document.createElement("div");
  toast.className = `toast${variant !== "default" ? ` toast-${variant}` : ""}`;
  toast.textContent = message;
  el.toastContainer.appendChild(toast);
  window.setTimeout(() => {
    toast.remove();
  }, 3600);
}

/**
 * Copy text to clipboard with fallback for non-HTTPS LAN origins.
 */
async function copyTextToClipboard(text) {
  if (!text) return false;
  if (
    window.isSecureContext &&
    navigator.clipboard &&
    typeof navigator.clipboard.writeText === "function"
  ) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall through to legacy textarea selection copy
    }
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.top = "-9999px";
  textarea.style.left = "-9999px";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  try {
    textarea.focus();
    textarea.select();
    textarea.setSelectionRange(0, text.length);
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    textarea.remove();
  }
}

function formatNumber(val) {
  return Number(val || 0).toLocaleString("zh-CN");
}

function formatFixed(val, digits = 1) {
  const num = Number(val);
  return Number.isFinite(num) ? num.toFixed(digits) : (0).toFixed(digits);
}

function formatTimestamp(unixSec) {
  if (!unixSec) return "—";
  const dt = new Date(unixSec * 1000);
  const hh = String(dt.getHours()).padStart(2, "0");
  const mm = String(dt.getMinutes()).padStart(2, "0");
  const ss = String(dt.getSeconds()).padStart(2, "0");
  return `${hh}:${mm}:${ss}`;
}

function modeLabel(mode) {
  return MODE_LABELS[mode] || mode || "—";
}

function statusLabel(status) {
  return STATUS_LABELS[status] || status || "—";
}

function setStatusPillClass(node, status) {
  node.className = "status-pill";
  switch (status) {
    case "ready":
    case "completed":
    case "connected":
    case "synced":
      node.classList.add("pill-ready");
      break;
    case "running":
      node.classList.add("pill-running");
      break;
    case "loading":
    case "pausing":
    case "reconnecting":
    case "connecting":
      node.classList.add("pill-loading");
      break;
    case "error":
    case "failed":
    case "cancelled":
      node.classList.add("pill-error");
      break;
    default:
      node.classList.add("pill-neutral");
  }
}

function setModeBadgeClass(node, mode) {
  node.className = `mode-badge mode-${mode || "standard"}`;
}

function showInlineFeedback(node, message, variant) {
  node.textContent = message;
  node.className = `inline-alert alert-${variant}`;
}

function hideInlineFeedback(node) {
  node.textContent = "";
  node.classList.add("hidden");
}

// ---------------------------------------------------------------------------
// HTTP Helpers
// ---------------------------------------------------------------------------

async function apiRequest(path, options = {}) {
  const resp = await fetch(path, {
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });
  let payload = null;
  try {
    payload = await resp.json();
  } catch {
    payload = null;
  }
  if (!resp.ok) {
    const detail =
      payload && typeof payload.detail === "string"
        ? payload.detail
        : `请求失败（HTTP ${resp.status}）`;
    const err = new Error(detail);
    err.status = resp.status;
    err.payload = payload;
    throw err;
  }
  return payload;
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

function renderTopbar() {
  const eng = state.engine_state || "loading";
  setStatusPillClass(el.pillEngine, eng);
  el.pillEngineText.textContent = `引擎：${ENGINE_STATE_LABELS[eng] || eng}`;

  const transportName =
    TRANSPORT_LABELS[state.display_transport] || state.display_transport || "串口";
  if (state.display_connected) {
    setStatusPillClass(el.pillDisplay, "connected");
    el.pillDisplayText.textContent = `显示终端：已连接 (${transportName})`;
  } else {
    setStatusPillClass(el.pillDisplay, "neutral");
    el.pillDisplayText.textContent = "显示终端：未连接";
  }

  if (wsLinkState === "synced") {
    setStatusPillClass(el.pillWs, "synced");
    el.pillWsText.textContent = "已同步";
  } else if (wsLinkState === "reconnecting") {
    setStatusPillClass(el.pillWs, "reconnecting");
    el.pillWsText.textContent = "重连中…";
  } else {
    setStatusPillClass(el.pillWs, "connecting");
    el.pillWsText.textContent = "同步中…";
  }
}

function renderDefaultModeControls() {
  const currentDefault = state.default_mode || "standard";
  for (const btn of el.defaultModeBtns) {
    const isSelected = btn.dataset.defaultMode === currentDefault;
    btn.classList.toggle("active", isSelected);
    btn.setAttribute("aria-pressed", String(isSelected));
  }

  const followOption = el.submitModeSelect.querySelector('option[value=""]');
  if (followOption) {
    followOption.textContent = `跟随默认（当前：${modeLabel(currentDefault)}）`;
  }

  if (state.last_mode_change_source === "display_terminal") {
    el.defaultModeSyncNote.textContent = `最近由显示终端切换为「${modeLabel(currentDefault)}」（仅对新任务生效）。`;
  } else {
    el.defaultModeSyncNote.textContent =
      "控制未单独指定模式的新提交任务；与显示终端双向实时同步。";
  }
}

function renderComposerState() {
  const len = el.sourceTextarea.value.length;
  el.charCounter.textContent = `${formatNumber(len)} / ${formatNumber(MAX_INPUT_CHARS)} 字`;
  el.charCounter.classList.remove("near-limit", "over-limit");
  if (len > MAX_INPUT_CHARS) {
    el.charCounter.classList.add("over-limit");
    el.charLimitWarning.classList.remove("hidden");
  } else {
    el.charLimitWarning.classList.add("hidden");
    if (len >= MAX_INPUT_CHARS * 0.9) {
      el.charCounter.classList.add("near-limit");
    }
  }
  const hasContent = el.sourceTextarea.value.trim().length > 0;
  el.btnSubmitJob.disabled = isSubmitting || !hasContent || len > MAX_INPUT_CHARS;
}

function getDisplayedOutputJob() {
  if (state.active_job) {
    return { job: state.active_job, isActive: true };
  }
  if (state.last_result_preview) {
    return { job: state.last_result_preview, isActive: false };
  }
  return { job: null, isActive: false };
}

function renderOutputPanel() {
  const { job, isActive } = getDisplayedOutputJob();
  const surface = el.liveOutputSurface;
  const shouldStickBottom =
    surface.scrollHeight - surface.scrollTop - surface.clientHeight < 48;

  if (!job) {
    setStatusPillClass(el.activeStatusPill, "idle");
    el.activeStatusPill.textContent = "空闲";
    el.activeModeBadge.classList.add("hidden");
    el.activeBudgetBadge.classList.add("hidden");
    el.btnActiveWarnings.classList.add("hidden");
    el.progressLabel.textContent = "暂无运行中的改写任务";
    el.progressPctText.textContent = "0%";
    el.progressBarTrack.setAttribute("aria-valuenow", "0");
    el.progressBarFill.style.width = "0%";
    el.metricTokEst.innerHTML = "≈ 0.0 tok/s <small>(估算)</small>";
    el.metricTokAvg.textContent = "0.0 tok/s";
    el.metricDuration.textContent = "0.0 s";
    el.activeErrorBanner.classList.add("hidden");
    el.previewCompleteBanner.classList.add("hidden");
    el.liveOutputEmpty.classList.remove("hidden");
    el.liveOutputContent.classList.add("hidden");
    if (el.liveDiffContent) el.liveDiffContent.classList.add("hidden");
    if (el.activeRewriteRate) el.activeRewriteRate.classList.add("hidden");
    el.btnPause.disabled = true;
    el.btnResume.disabled = true;
    el.btnCancel.disabled = true;
    el.btnViewActiveDetail.classList.add("hidden");
    if (el.btnExportMd) el.btnExportMd.disabled = true;
    if (el.btnExportDocx) el.btnExportDocx.disabled = true;
    el.btnCopyOutput.disabled = true;
    return;
  }

  setStatusPillClass(el.activeStatusPill, job.status);
  el.activeStatusPill.textContent = statusLabel(job.status);

  setModeBadgeClass(el.activeModeBadge, job.mode);
  el.activeModeBadge.textContent = `锁定模式：${modeLabel(job.mode)}`;
  el.activeModeBadge.classList.remove("hidden");

  if (job.budget_source) {
    el.activeBudgetBadge.textContent =
      BUDGET_SOURCE_LABELS[job.budget_source] || job.budget_source;
    el.activeBudgetBadge.classList.remove("hidden");
  } else {
    el.activeBudgetBadge.classList.add("hidden");
  }

  const warnCount = Number(job.warnings_count || 0);
  if (warnCount > 0) {
    el.activeWarningsCount.textContent = String(warnCount);
    el.btnActiveWarnings.classList.remove("hidden");
  } else {
    el.btnActiveWarnings.classList.add("hidden");
  }

  const segDone = Number(job.seg_done || 0);
  const segTotal = Number(job.seg_total || 0);
  const pct = Number(job.progress_pct || 0);
  el.progressLabel.textContent = `文本分片进度：${segDone} / ${segTotal}`;
  el.progressPctText.textContent = `${pct}%`;
  el.progressBarTrack.setAttribute("aria-valuenow", String(pct));
  el.progressBarFill.style.width = `${Math.max(0, Math.min(100, pct))}%`;

  const est = isActive && (job.status === "running" || job.status === "pausing")
    ? Number(job.tok_per_sec_est || 0)
    : 0;
  el.metricTokEst.innerHTML = `≈ ${formatFixed(est, 1)} tok/s <small>(估算)</small>`;
  el.metricTokAvg.textContent = `${formatFixed(job.avg_tok_per_sec, 1)} tok/s`;
  el.metricDuration.textContent = `${formatFixed(job.duration_s, 1)} s`;

  if (job.error) {
    el.activeErrorBanner.textContent = `任务异常：${job.error}`;
    el.activeErrorBanner.classList.remove("hidden");
  } else {
    el.activeErrorBanner.classList.add("hidden");
  }

  if (!isActive && job.status === "completed" && job.has_text !== false) {
    el.previewCompleteBanner.classList.remove("hidden");
  } else {
    el.previewCompleteBanner.classList.add("hidden");
  }

  const committed = job.output_text || "";
  const streaming = isActive ? job.current_segment_text || "" : "";
  const combinedText = committed + streaming;

  if (combinedText.length > 0) {
    el.liveOutputEmpty.classList.add("hidden");
    const showDiff = viewMode === "diff" && job.has_text !== false;
    if (showDiff && el.liveDiffContent) {
      el.liveOutputContent.classList.add("hidden");
      el.liveDiffContent.classList.remove("hidden");
      ensureReviewDetailAndRender(job.job_id);
    } else {
      if (el.liveDiffContent) el.liveDiffContent.classList.add("hidden");
      el.liveOutputContent.classList.remove("hidden");
      el.liveOutputCommitted.textContent = committed;
      el.liveOutputStreaming.textContent = streaming;
      const isStreamingActive =
        isActive && (job.status === "running" || job.status === "pausing");
      el.streamingCursor.classList.toggle("hidden", !isStreamingActive);
    }
  } else {
    el.liveOutputEmpty.classList.remove("hidden");
    el.liveOutputEmpty.textContent =
      job.has_text === false
        ? "该任务正文已被清理，仅保留元数据与统计信息。"
        : job.status === "paused"
          ? "任务已暂停，点击「继续」将从下一个未完成分片恢复改写。"
          : "正在等待推理节点输出首个文本分片……";
    el.liveOutputContent.classList.add("hidden");
    if (el.liveDiffContent) el.liveDiffContent.classList.add("hidden");
  }

  const caps = getControlCapabilities(isActive ? job : null);
  el.btnPause.disabled = controlBusy || !caps.canPause;
  el.btnResume.disabled = controlBusy || !caps.canResume;
  el.btnCancel.disabled = controlBusy || !caps.canCancel;

  el.btnViewActiveDetail.classList.remove("hidden");
  const canExport = combinedText.length > 0 && job.has_text !== false;
  if (el.btnExportMd) el.btnExportMd.disabled = !canExport;
  if (el.btnExportDocx) el.btnExportDocx.disabled = !canExport;
  el.btnCopyOutput.disabled = !canExport;

  if (shouldStickBottom && combinedText.length > 0) {
    surface.scrollTop = surface.scrollHeight;
  }
}

function buildJobListItem(job, { showQueueCancel = false } = {}) {
  const li = document.createElement("li");
  li.className = "job-item";
  li.tabIndex = 0;
  li.setAttribute("role", "button");
  li.setAttribute("aria-label", `查看任务 ${job.job_id} 详情`);
  li.addEventListener("click", () => openJobDetail(job.job_id));
  li.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      openJobDetail(job.job_id);
    }
  });

  const top = document.createElement("div");
  top.className = "job-item-top";

  const tags = document.createElement("div");
  tags.className = "job-item-tags";

  if (job.status === "queued" && job.queue_position != null) {
    const posTag = document.createElement("span");
    posTag.className = "queue-pos-tag";
    posTag.textContent = `#${job.queue_position}`;
    tags.appendChild(posTag);
  }

  const statusPill = document.createElement("span");
  setStatusPillClass(statusPill, job.status);
  statusPill.textContent = statusLabel(job.status);
  tags.appendChild(statusPill);

  const modeBadge = document.createElement("span");
  setModeBadgeClass(modeBadge, job.mode);
  modeBadge.textContent = modeLabel(job.mode);
  tags.appendChild(modeBadge);

  if (Number(job.warnings_count || 0) > 0) {
    const warnBadge = document.createElement("span");
    warnBadge.className = "warning-pill";
    warnBadge.textContent = `⚠ ${job.warnings_count}`;
    tags.appendChild(warnBadge);
  }

  if (job.has_text === false) {
    const clearedTag = document.createElement("span");
    clearedTag.className = "cleared-tag";
    clearedTag.textContent = "正文已清空";
    tags.appendChild(clearedTag);
  }

  top.appendChild(tags);

  if (showQueueCancel && job.status === "queued") {
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn btn-danger-outline btn-sm";
    cancelBtn.textContent = "取消排队";
    cancelBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      sendJobControl(job.job_id, "cancel");
    });
    top.appendChild(cancelBtn);
  }

  const preview = document.createElement("p");
  preview.className = "job-item-preview";
  preview.textContent = job.source_preview || "（无预览摘要）";

  const meta = document.createElement("div");
  meta.className = "job-item-meta";

  const leftMeta = document.createElement("span");
  leftMeta.textContent = `分片 ${job.seg_done}/${job.seg_total} · 原文 ${formatNumber(job.source_chars)} 字`;

  const rightMeta = document.createElement("span");
  const speedPart =
    Number(job.avg_tok_per_sec || 0) > 0
      ? `${formatFixed(job.avg_tok_per_sec, 1)} tok/s · `
      : "";
  const durPart =
    Number(job.duration_s || 0) > 0 ? `${formatFixed(job.duration_s, 1)}s · ` : "";
  rightMeta.textContent = `${speedPart}${durPart}${formatTimestamp(job.finished_at || job.created_at)}`;

  meta.appendChild(leftMeta);
  meta.appendChild(rightMeta);

  li.appendChild(top);
  li.appendChild(preview);
  li.appendChild(meta);
  return li;
}

function renderHistoryLists() {
  el.queueCountBadge.textContent = `排队中 ${state.queue.length}`;

  // Active + Queue list
  el.activeQueueList.innerHTML = "";
  const activeAndQueued = [];
  if (state.active_job) {
    activeAndQueued.push(state.active_job);
  }
  for (const q of state.queue) {
    activeAndQueued.push(q);
  }

  if (activeAndQueued.length === 0) {
    const empty = document.createElement("li");
    empty.className = "job-list-empty";
    empty.textContent = "当前没有运行中或排队中的任务";
    el.activeQueueList.appendChild(empty);
  } else {
    for (const item of activeAndQueued) {
      el.activeQueueList.appendChild(
        buildJobListItem(item, { showQueueCancel: item.status === "queued" })
      );
    }
  }

  // Recent finished list
  el.recentJobsList.innerHTML = "";
  if (!state.recent_jobs || state.recent_jobs.length === 0) {
    const empty = document.createElement("li");
    empty.className = "job-list-empty";
    empty.textContent = "暂无已结束的历史任务";
    el.recentJobsList.appendChild(empty);
  } else {
    for (const item of state.recent_jobs) {
      el.recentJobsList.appendChild(buildJobListItem(item));
    }
  }
}

function renderFooterStats() {
  const s = state.stats || {};
  el.statTotalJobs.textContent = formatNumber(s.total_jobs);
  el.statTotalChars.textContent = formatNumber(s.total_chars);
  el.statAvgSpeed.textContent = `${formatFixed(s.avg_tok_per_sec, 1)} tok/s`;
  el.statLastDuration.textContent = `${formatFixed(s.last_duration_s, 1)} s`;
  el.statNodeIp.textContent = state.node_ip || window.location.hostname || "—";
}

function renderAll() {
  renderTopbar();
  renderDefaultModeControls();
  renderComposerState();
  renderOutputPanel();
  renderHistoryLists();
  renderFooterStats();
}

// ---------------------------------------------------------------------------
// Job Detail Modal (`GET /api/jobs/{job_id}`) & Quality Warning Highlights
// ---------------------------------------------------------------------------

function buildWarningCard(warning) {
  const meta = WARNING_TYPE_META[warning.type] || {
    label: warning.type,
    hint: "请人工复核该项变更",
    hasDiffLists: true,
  };
  const card = document.createElement("div");
  card.className = `warning-card${meta.hasDiffLists ? "" : " warning-info"}`;

  const head = document.createElement("div");
  head.className = "warning-card-head";

  const title = document.createElement("span");
  title.className = "warning-type-title";
  title.textContent = meta.label;

  const hint = document.createElement("span");
  hint.className = "warning-hint";
  hint.textContent = meta.hint;

  head.appendChild(title);
  head.appendChild(hint);
  card.appendChild(head);

  const missing = Array.isArray(warning.missing) ? warning.missing : [];
  const added = Array.isArray(warning.added) ? warning.added : [];

  if (missing.length > 0 || added.length > 0) {
    const diffRows = document.createElement("div");
    diffRows.className = "warning-diff-rows";

    if (missing.length > 0) {
      const row = document.createElement("div");
      row.className = "warning-diff-row";
      const lbl = document.createElement("span");
      lbl.className = "diff-label diff-label-missing";
      lbl.textContent = "原文独有";
      row.appendChild(lbl);
      for (const item of missing) {
        const chip = document.createElement("span");
        chip.className = "diff-chip diff-chip-missing";
        chip.textContent = item;
        row.appendChild(chip);
      }
      diffRows.appendChild(row);
    }

    if (added.length > 0) {
      const row = document.createElement("div");
      row.className = "warning-diff-row";
      const lbl = document.createElement("span");
      lbl.className = "diff-label diff-label-added";
      lbl.textContent = "改写新增";
      row.appendChild(lbl);
      for (const item of added) {
        const chip = document.createElement("span");
        chip.className = "diff-chip diff-chip-added";
        chip.textContent = item;
        row.appendChild(chip);
      }
      diffRows.appendChild(row);
    }

    card.appendChild(diffRows);
  }

  return card;
}

function renderDetailModal(detail) {
  openDetailData = detail;
  el.detailModalTitle.textContent = `任务 ${detail.job_id}`;
  setStatusPillClass(el.detailStatusPill, detail.status);
  el.detailStatusPill.textContent = statusLabel(detail.status);

  setModeBadgeClass(el.detailModeBadge, detail.mode);
  el.detailModeBadge.textContent = `锁定模式：${modeLabel(detail.mode)}`;

  el.detailBudgetBadge.textContent =
    BUDGET_SOURCE_LABELS[detail.budget_source] || detail.budget_source || "—";

  el.detailMetaLine.textContent =
    `分片 ${detail.seg_done}/${detail.seg_total} · 生成 ${formatNumber(detail.generated_tokens)} tok · ` +
    `均速 ${formatFixed(detail.avg_tok_per_sec, 1)} tok/s · 推理耗时 ${formatFixed(detail.duration_s, 1)} s · ` +
    `控制版本 v${detail.control_version}`;

  if (detail.error) {
    el.detailJobError.textContent = `错误信息：${detail.error}`;
    el.detailJobError.classList.remove("hidden");
  } else {
    el.detailJobError.classList.add("hidden");
  }

  const cleared = detail.has_text === false;
  el.detailClearedNotice.classList.toggle("hidden", !cleared);

  const sourceText = detail.source_text || "";
  const outputText = detail.output_text || "";
  el.detailSourceChars.textContent = `${formatNumber(detail.source_chars)} 字`;
  el.detailOutputChars.textContent = `${formatNumber(detail.output_chars)} 字`;
  el.detailSourceText.textContent = cleared
    ? "（原文已清理）"
    : sourceText || "（暂无原文）";
  el.detailOutputText.textContent = cleared
    ? "（改写正文已清理）"
    : outputText || "（尚未生成改写正文）";

  el.btnDetailCopyOutput.disabled = cleared || outputText.length === 0;
  el.btnDetailCopySource.disabled = cleared || sourceText.length === 0;

  // Contextual control buttons inside detail modal
  el.detailControlActions.innerHTML = "";
  const caps = getControlCapabilities(detail);
  if (caps.canPause) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn-secondary btn-sm";
    b.textContent = "暂停";
    b.addEventListener("click", () => sendJobControl(detail.job_id, "pause"));
    el.detailControlActions.appendChild(b);
  }
  if (caps.canResume) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn-secondary btn-sm";
    b.textContent = "继续";
    b.addEventListener("click", () => sendJobControl(detail.job_id, "resume"));
    el.detailControlActions.appendChild(b);
  }
  if (caps.canCancel) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn-danger-outline btn-sm";
    b.textContent = "取消任务";
    b.addEventListener("click", () => sendJobControl(detail.job_id, "cancel"));
    el.detailControlActions.appendChild(b);
  }

  // Segments & Warnings
  const segments = Array.isArray(detail.segments) ? detail.segments : [];
  el.detailWarningsSummary.textContent =
    detail.warnings_count > 0
      ? `共 ${detail.warnings_count} 项质量警告，请重点核对高亮分片`
      : "未发现数字/日期/术语变化警告";

  el.detailSegmentsList.innerHTML = "";
  if (segments.length === 0) {
    const empty = document.createElement("div");
    empty.className = "job-list-empty";
    empty.textContent = "暂无分片记录";
    el.detailSegmentsList.appendChild(empty);
  } else {
    for (const seg of segments) {
      const segWarnings = Array.isArray(seg.warnings) ? seg.warnings : [];
      const card = document.createElement("div");
      card.className = `segment-card${segWarnings.length > 0 ? " has-warning" : ""}`;

      const top = document.createElement("div");
      top.className = "segment-card-top";

      const left = document.createElement("div");
      left.className = "job-item-tags";
      const idxLabel = document.createElement("strong");
      idxLabel.textContent = `分片 #${seg.seg_index + 1}`;
      left.appendChild(idxLabel);

      const segStatus = document.createElement("span");
      segStatus.className = `status-pill ${seg.seg_status === "done" ? "pill-ready" : "pill-neutral"}`;
      segStatus.textContent = seg.seg_status === "done" ? "已完成" : "待推理";
      left.appendChild(segStatus);

      if (seg.retry_count > 0) {
        const retryTag = document.createElement("span");
        retryTag.className = "meta-badge";
        retryTag.textContent = `自动重试 ${seg.retry_count} 次`;
        left.appendChild(retryTag);
      }

      const right = document.createElement("span");
      right.className = "segment-stats";
      right.textContent =
        `${formatNumber(seg.output_chars)} 字 · ${formatNumber(seg.generated_tokens)} tok` +
        (seg.finish_reason ? ` · ${seg.finish_reason}` : "");

      top.appendChild(left);
      top.appendChild(right);
      card.appendChild(top);

      if (segWarnings.length > 0) {
        const wList = document.createElement("div");
        wList.className = "warning-list";
        for (const w of segWarnings) {
          wList.appendChild(buildWarningCard(w));
        }
        card.appendChild(wList);
      }

      el.detailSegmentsList.appendChild(card);
    }
  }
}

async function openJobDetail(jobId) {
  openDetailJobId = jobId;
  openDetailData = null;
  el.detailModalBackdrop.classList.remove("hidden");
  el.detailLoading.classList.remove("hidden");
  el.detailContent.classList.add("hidden");
  el.detailError.classList.add("hidden");

  try {
    const detail = await apiRequest(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (openDetailJobId !== jobId) return;
    el.detailLoading.classList.add("hidden");
    el.detailContent.classList.remove("hidden");
    renderDetailModal(detail);
  } catch (err) {
    if (openDetailJobId !== jobId) return;
    el.detailLoading.classList.add("hidden");
    showInlineFeedback(el.detailError, err.message || "加载任务详情失败", "danger");
  }
}

function closeJobDetail() {
  openDetailJobId = null;
  openDetailData = null;
  el.detailModalBackdrop.classList.add("hidden");
}

// ---------------------------------------------------------------------------
// Actions: Submit, Default Mode, Job Controls, Clear History
// ---------------------------------------------------------------------------

async function handleSubmitJob() {
  const text = el.sourceTextarea.value;
  if (!text.trim()) {
    showInlineFeedback(el.submitFeedback, "文本不能为空", "danger");
    return;
  }
  if (text.length > MAX_INPUT_CHARS) {
    showInlineFeedback(el.submitFeedback, "文本超过单次最大长度限制", "danger");
    return;
  }

  const selectedMode = el.submitModeSelect.value;
  const body = selectedMode ? { text, mode: selectedMode } : { text };

  isSubmitting = true;
  renderComposerState();
  hideInlineFeedback(el.submitFeedback);

  try {
    const created = await apiRequest("/api/jobs", {
      method: "POST",
      body: JSON.stringify(body),
    });
    const posText =
      created.queue_position != null ? `，排队序号 #${created.queue_position}` : "";
    showInlineFeedback(
      el.submitFeedback,
      `已提交任务 ${created.job_id}（锁定模式：${modeLabel(created.mode)}${posText}，共 ${created.seg_total} 个分片）`,
      "success"
    );
  } catch (err) {
    showInlineFeedback(el.submitFeedback, err.message || "提交任务失败", "danger");
  } finally {
    isSubmitting = false;
    renderComposerState();
  }
}

async function handleSwitchDefaultMode(mode) {
  if (!mode || mode === state.default_mode) return;
  try {
    const res = await apiRequest("/api/mode", {
      method: "PUT",
      body: JSON.stringify({ mode }),
    });
    state = {
      ...state,
      default_mode: res.default_mode || mode,
      last_mode_change_source: "workbench",
    };
    renderDefaultModeControls();
    showToast(
      `默认改写模式已切换为「${modeLabel(state.default_mode)}」（新任务生效）`,
      "success"
    );
  } catch (err) {
    showToast(err.message || "切换默认模式失败", "danger");
  }
}

async function sendJobControl(jobId, action) {
  if (!jobId || controlBusy) return;
  controlBusy = true;
  renderOutputPanel();
  try {
    const resp = await apiRequest(
      `/api/jobs/${encodeURIComponent(jobId)}/${action}`,
      { method: "POST" }
    );
    state = applyControlResponse(state, resp);
    renderAll();

    if (!resp.ok) {
      showToast(
        `任务当前状态为「${statusLabel(resp.status)}」，该操作未执行`,
        "warning"
      );
    }
    if (openDetailJobId === jobId) {
      openJobDetail(jobId);
    }
  } catch (err) {
    showToast(err.message || "控制指令发送失败", "danger");
  } finally {
    controlBusy = false;
    renderOutputPanel();
  }
}

async function handleClearHistoryTexts() {
  el.btnConfirmClear.disabled = true;
  try {
    const resp = await apiRequest("/api/history/texts", { method: "DELETE" });
    state = applyClearedHistoryTexts(state);
    renderAll();
    el.clearModalBackdrop.classList.add("hidden");
    showToast(
      `已清空 ${resp.cleared_jobs} 条已结束任务正文（进行中与排队任务不受影响）`,
      "success"
    );
    if (openDetailJobId) {
      openJobDetail(openDetailJobId);
    }
  } catch (err) {
    showToast(err.message || "清空已结束任务正文失败", "danger");
  } finally {
    el.btnConfirmClear.disabled = false;
  }
}

// ---------------------------------------------------------------------------
// WebSocket Sync & Auto-Reconnect Loop (`protocol/workbench-api-v1.md` §2.1)
// ---------------------------------------------------------------------------

function buildWsUrl() {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/ws`;
}

function scheduleReconnect(immediate = false) {
  if (reconnectTimer !== null) {
    window.clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  wsLinkState = "reconnecting";
  renderTopbar();

  const delayMs = immediate
    ? 120
    : Math.min(5000, 500 * Math.pow(2, Math.min(reconnectAttempts, 4)));
  reconnectAttempts += 1;
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = null;
    connectWebSocket();
  }, delayMs);
}

function connectWebSocket() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }

  const socket = new WebSocket(buildWsUrl());
  ws = socket;

  socket.addEventListener("message", (event) => {
    if (socket !== ws) return;
    let msg = null;
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }

    const prevBootId = state.boot_id;
    const res = applyWsMessage(state, msg);

    if (res.action === "reconnect") {
      // Sequence gap or boot_id mismatch -> close & reconnect for authoritative snapshot
      try {
        socket.close(4000, res.reason || "resync");
      } catch {
        // Ignore close error
      }
      ws = null;
      scheduleReconnect(true);
      return;
    }

    if (res.action === "dropped") {
      return;
    }

    state = res.state;

    if (msg.event === "snapshot") {
      wsLinkState = "synced";
      reconnectAttempts = 0;
      if (prevBootId && state.boot_id && prevBootId !== state.boot_id) {
        showToast("检测到推理节点重启，已通过快照自动恢复状态", "warning");
      }
    } else if (msg.event === "mode_changed" && msg.source === "display_terminal") {
      showToast(
        `显示终端已切换默认模式为「${modeLabel(state.default_mode)}」（新任务生效）`,
        "default"
      );
    } else if (msg.event === "power_changed" && msg.profile && el.powerProfileSelect) {
      el.powerProfileSelect.value = msg.profile;
    }

    renderAll();

    // Keep open detail modal synchronized on lifecycle or segment events for that job
    if (
      openDetailJobId &&
      ((msg.event === "job_updated" && msg.job && msg.job.job_id === openDetailJobId) ||
        (msg.event === "segment_done" && msg.job_id === openDetailJobId))
    ) {
      openJobDetail(openDetailJobId);
    }
  });

  socket.addEventListener("close", () => {
    if (socket !== ws) return;
    ws = null;
    scheduleReconnect(false);
  });

  socket.addEventListener("error", () => {
    if (socket !== ws) return;
    try {
      socket.close();
    } catch {
      // Ignore
    }
  });
}

// ---------------------------------------------------------------------------
// Event Wiring
// ---------------------------------------------------------------------------

function bindEvents() {
  for (const btn of el.defaultModeBtns) {
    btn.addEventListener("click", () => {
      handleSwitchDefaultMode(btn.dataset.defaultMode);
    });
  }

  el.sourceTextarea.addEventListener("input", () => {
    hideInlineFeedback(el.submitFeedback);
    renderComposerState();
  });

  el.btnClearInput.addEventListener("click", () => {
    el.sourceTextarea.value = "";
    hideInlineFeedback(el.submitFeedback);
    renderComposerState();
    el.sourceTextarea.focus();
  });

  el.btnSubmitJob.addEventListener("click", handleSubmitJob);

  el.btnPause.addEventListener("click", () => {
    if (state.active_job) sendJobControl(state.active_job.job_id, "pause");
  });

  el.btnResume.addEventListener("click", () => {
    if (state.active_job) sendJobControl(state.active_job.job_id, "resume");
  });

  el.btnCancel.addEventListener("click", () => {
    if (state.active_job) sendJobControl(state.active_job.job_id, "cancel");
  });

  el.btnActiveWarnings.addEventListener("click", () => {
    const { job } = getDisplayedOutputJob();
    if (job) openJobDetail(job.job_id);
  });

  el.btnViewActiveDetail.addEventListener("click", () => {
    const { job } = getDisplayedOutputJob();
    if (job) openJobDetail(job.job_id);
  });

  el.btnCopyOutput.addEventListener("click", async () => {
    const { job, isActive } = getDisplayedOutputJob();
    if (!job) return;
    const text = (job.output_text || "") + (isActive ? job.current_segment_text || "" : "");
    const ok = await copyTextToClipboard(text);
    showToast(ok ? "改写结果已复制到剪贴板" : "复制失败，请手动选中复制", ok ? "success" : "danger");
  });

  el.btnDetailCopyOutput.addEventListener("click", async () => {
    if (!openDetailData || !openDetailData.output_text) return;
    const ok = await copyTextToClipboard(openDetailData.output_text);
    showToast(ok ? "改写结果已复制到剪贴板" : "复制失败，请手动选中复制", ok ? "success" : "danger");
  });

  el.btnDetailCopySource.addEventListener("click", async () => {
    if (!openDetailData || !openDetailData.source_text) return;
    const ok = await copyTextToClipboard(openDetailData.source_text);
    showToast(ok ? "原文已复制到剪贴板" : "复制失败，请手动选中复制", ok ? "success" : "danger");
  });

  el.btnCloseDetail.addEventListener("click", closeJobDetail);
  el.detailModalBackdrop.addEventListener("click", (ev) => {
    if (ev.target === el.detailModalBackdrop) closeJobDetail();
  });

  el.btnClearHistory.addEventListener("click", () => {
    el.clearModalBackdrop.classList.remove("hidden");
  });
  el.btnCloseClearModal.addEventListener("click", () => {
    el.clearModalBackdrop.classList.add("hidden");
  });
  el.btnCancelClear.addEventListener("click", () => {
    el.clearModalBackdrop.classList.add("hidden");
  });
  el.clearModalBackdrop.addEventListener("click", (ev) => {
    if (ev.target === el.clearModalBackdrop) {
      el.clearModalBackdrop.classList.add("hidden");
    }
  });
  el.btnConfirmClear.addEventListener("click", handleClearHistoryTexts);

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      if (!el.detailModalBackdrop.classList.contains("hidden")) closeJobDetail();
      if (!el.clearModalBackdrop.classList.contains("hidden")) {
        el.clearModalBackdrop.classList.add("hidden");
      }
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && (!ws || ws.readyState === WebSocket.CLOSED)) {
      scheduleReconnect(true);
    }
  });
}

// ---------------------------------------------------------------------------
// P0-2: Theme Toggle, Document Import/Export, Word Diff & Segment Retry/Revert
// ---------------------------------------------------------------------------

function initTheme() {
  const saved = window.localStorage.getItem("aigc_theme") || "light";
  applyTheme(saved);
}

function applyTheme(theme) {
  const isDark = theme === "dark";
  document.documentElement.setAttribute("data-theme", isDark ? "dark" : "light");
  window.localStorage.setItem("aigc_theme", isDark ? "dark" : "light");
  if (el.btnThemeToggle) {
    el.btnThemeToggle.textContent = isDark ? "浅色模式" : "暗黑模式";
  }
}

function setOutputViewMode(nextMode) {
  viewMode = nextMode === "diff" ? "diff" : "clean";
  if (el.btnViewClean) {
    el.btnViewClean.classList.toggle("active", viewMode === "clean");
    el.btnViewClean.setAttribute("aria-pressed", String(viewMode === "clean"));
  }
  if (el.btnViewDiff) {
    el.btnViewDiff.classList.toggle("active", viewMode === "diff");
    el.btnViewDiff.setAttribute("aria-pressed", String(viewMode === "diff"));
  }
  renderOutputPanel();
}

async function ensureReviewDetailAndRender(jobId, force = false) {
  if (!el.liveDiffContent) return;
  if (!force && reviewDetailJobId === jobId && reviewDetailData) {
    renderDiffSegments(reviewDetailData);
    return;
  }
  reviewDetailJobId = jobId;
  try {
    const resp = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (!resp.ok) return;
    const data = await resp.json();
    if (reviewDetailJobId !== jobId) return;
    reviewDetailData = data;
    if (selectedSegIndex >= (data.segments || []).length) {
      selectedSegIndex = 0;
    }
    renderDiffSegments(data);
  } catch {
    // Keep existing render on transient fetch failure
  }
}

function renderDiffSegments(detail) {
  if (!el.liveDiffContent || !detail) return;
  const segs = detail.segments || [];
  el.liveDiffContent.innerHTML = "";

  if (segs.length === 0) {
    el.liveDiffContent.innerHTML = `<div class="empty-placeholder">暂无分片数据</div>`;
    return;
  }

  const overall = computeWordDiff(detail.source_text || "", detail.output_text || "");
  if (el.activeRewriteRate) {
    el.activeRewriteRate.textContent = `改写率 ${overall.rewriteRatePct}%`;
    el.activeRewriteRate.classList.remove("hidden");
  }

  for (const seg of segs) {
    const isSelected = seg.seg_index === selectedSegIndex;
    const card = document.createElement("div");
    card.className = `diff-seg-card${isSelected ? " selected" : ""}`;
    card.addEventListener("click", () => {
      selectedSegIndex = seg.seg_index;
      renderDiffSegments(detail);
    });

    const header = document.createElement("div");
    header.className = "diff-seg-header";

    const segDiff = computeWordDiff(seg.input_text || "", seg.output_text || "");
    const title = document.createElement("span");
    title.className = "diff-seg-title";
    title.textContent = `分片 ${seg.seg_index + 1} / ${segs.length} · 改写率 ${segDiff.rewriteRatePct}%`;
    header.appendChild(title);

    if (isSelected && detail.has_text !== false) {
      const actions = document.createElement("div");
      actions.className = "diff-seg-actions";
      const busy = segmentBusyKey === `${detail.job_id}:${seg.seg_index}`;

      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "btn btn-primary btn-sm";
      retryBtn.disabled = busy;
      retryBtn.textContent = busy ? "重改中…" : "局部重改";
      retryBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        handleSegmentAction(detail.job_id, seg.seg_index, "retry");
      });

      const revertBtn = document.createElement("button");
      revertBtn.type = "button";
      revertBtn.className = "btn btn-secondary btn-sm";
      revertBtn.disabled = busy;
      revertBtn.textContent = "还原原文";
      revertBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        handleSegmentAction(detail.job_id, seg.seg_index, "revert");
      });

      actions.appendChild(retryBtn);
      actions.appendChild(revertBtn);
      header.appendChild(actions);
    }

    const body = document.createElement("div");
    body.className = "diff-seg-body";
    if (isSelected) {
      for (const op of segDiff.ops) {
        if (op.type === "eq") {
          body.appendChild(document.createTextNode(op.text));
        } else {
          const span = document.createElement("span");
          span.className = op.type === "del" ? "diff-del" : "diff-add";
          span.textContent = op.text;
          body.appendChild(span);
        }
      }
    } else {
      body.textContent = seg.output_text || seg.input_text || "";
    }

    card.appendChild(header);
    card.appendChild(body);
    el.liveDiffContent.appendChild(card);
  }
}

async function handleSegmentAction(jobId, segIndex, action) {
  const key = `${jobId}:${segIndex}`;
  if (segmentBusyKey) return;
  segmentBusyKey = key;
  if (reviewDetailData) renderDiffSegments(reviewDetailData);

  try {
    const endpoint = `/api/jobs/${encodeURIComponent(jobId)}/segments/${segIndex}/${action}`;
    const init =
      action === "retry"
        ? {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
          }
        : { method: "POST" };
    const resp = await fetch(endpoint, init);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      showToast(data.detail || `操作失败 (${resp.status})`, "danger");
      return;
    }
    showToast(
      action === "retry" ? `分片 ${segIndex + 1} 已局部重改` : `分片 ${segIndex + 1} 已还原原文`,
      "success"
    );
    if (state.preview_job && state.preview_job.job_id === jobId) {
      state.preview_job.output_text = data.output_text;
      state.preview_job.warnings_count = data.warnings_count;
    }
    await ensureReviewDetailAndRender(jobId, true);
    renderOutputPanel();
  } catch {
    showToast("网络请求失败", "danger");
  } finally {
    segmentBusyKey = null;
    if (reviewDetailData) renderDiffSegments(reviewDetailData);
  }
}

async function handleImportFileChange(ev) {
  const file = ev.target.files && ev.target.files[0];
  if (!file) return;
  try {
    const text = await importDocumentFile(file);
    el.sourceTextarea.value = text;
    lastImportedFilename = file.name.replace(/\.[^.]+$/, "");
    if (el.importedFilename) {
      el.importedFilename.textContent = file.name;
      el.importedFilename.classList.remove("hidden");
    }
    renderComposerState();
    showToast(`已导入 ${file.name}（${text.length} 字）`, "success");
  } catch (err) {
    showToast(err?.message || "文档导入失败", "danger");
  } finally {
    ev.target.value = "";
  }
}

function handleExport(format) {
  const { job, isActive } = getDisplayedOutputJob();
  if (!job) return;
  const text = (job.output_text || "") + (isActive ? job.current_segment_text || "" : "");
  if (!text) return;
  const stem = lastImportedFilename || job.job_id || "aigcwriter_output";
  if (format === "md") {
    triggerDownloadBlob(text, `${stem}_rewritten.md`, "text/markdown;charset=utf-8");
    showToast("已导出 .md 文档", "success");
  } else {
    const bytes = buildDocxBytes(text);
    triggerDownloadBlob(
      bytes,
      `${stem}_rewritten.docx`,
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    );
    showToast("已导出 .docx 文档", "success");
  }
}

async function initPowerProfile() {
  if (!el.powerProfileSelect) return;
  try {
    const resp = await fetch("/api/system/power");
    if (!resp.ok) return;
    const data = await resp.json();
    if (data.profile) el.powerProfileSelect.value = data.profile;
  } catch {
    // Ignore
  }
}

async function handlePowerProfileChange(ev) {
  const profile = ev.target.value;
  try {
    const resp = await fetch("/api/system/power", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      showToast(data.detail || "切换算力档位失败", "danger");
      return;
    }
    const labelMap = { eco: "节能 500M", balanced: "均衡 800M", performance: "性能 950M" };
    showToast(`算力档位已切换：${labelMap[profile] || profile}`, "success");
  } catch {
    showToast("切换算力档位失败", "danger");
  }
}

// Bootstrap
initTheme();
initPowerProfile();
if (el.powerProfileSelect) {
  el.powerProfileSelect.addEventListener("change", handlePowerProfileChange);
}
if (el.btnThemeToggle) {
  el.btnThemeToggle.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    applyTheme(cur === "dark" ? "light" : "dark");
  });
}
if (el.btnImportDoc && el.fileImportInput) {
  el.btnImportDoc.addEventListener("click", () => el.fileImportInput.click());
  el.fileImportInput.addEventListener("change", handleImportFileChange);
}
if (el.btnViewClean) {
  el.btnViewClean.addEventListener("click", () => setOutputViewMode("clean"));
}
if (el.btnViewDiff) {
  el.btnViewDiff.addEventListener("click", () => setOutputViewMode("diff"));
}
if (el.btnExportMd) {
  el.btnExportMd.addEventListener("click", () => handleExport("md"));
}
if (el.btnExportDocx) {
  el.btnExportDocx.addEventListener("click", () => handleExport("docx"));
}
bindEvents();
renderAll();
connectWebSocket();
