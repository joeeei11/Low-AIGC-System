/**
 * Pure state & WebSocket consistency reducer for the Edge AIGC Rewriter Workbench.
 *
 * Strictly follows `protocol/workbench-api-v1.md` §2.1:
 *  - `snapshot`: replace local state completely, record `boot_id` & `last_seq`.
 *  - `seq === last_seq + 1`: apply event and advance `last_seq`.
 *  - `seq <= last_seq`: drop silently.
 *  - `seq > last_seq + 1` or `boot_id` mismatch: signal caller to reconnect & resync via snapshot.
 *  - `control_version`: reject stale job updates carrying a smaller `control_version` for the same `job_id`.
 *
 * Zero DOM dependencies — usable directly in browsers (`<script type="module">`) and Node tests.
 */

export const MAX_INPUT_CHARS = 20000;
export const MAX_RECENT_JOBS = 20;

export const ACTIVE_STATUSES = new Set(["running", "pausing", "paused"]);
export const TERMINAL_STATUSES = new Set(["completed", "cancelled", "failed"]);

export const MODE_LABELS = Object.freeze({
  conservative: "保守润色",
  standard: "标准降AI",
  deep: "深度改写",
});

export const STATUS_LABELS = Object.freeze({
  queued: "排队中",
  running: "改写中",
  pausing: "暂停中",
  paused: "已暂停",
  completed: "已完成",
  cancelled: "已取消",
  failed: "失败",
  idle: "空闲",
});

export const ENGINE_STATE_LABELS = Object.freeze({
  ready: "就绪",
  loading: "加载中",
  error: "异常",
});

export const TRANSPORT_LABELS = Object.freeze({
  usb_serial: "USB 串口",
  wifi: "局域网 Wi-Fi",
});

export const BUDGET_SOURCE_LABELS = Object.freeze({
  engine: "精确预算",
  estimate: "估算预算",
});

export const WARNING_TYPE_META = Object.freeze({
  number: {
    label: "数字变化",
    hint: "请核对阿拉伯数字、小数或百分比是否与原文一致",
    hasDiffLists: true,
  },
  date: {
    label: "日期变化",
    hint: "请核对时间或日期表达是否被改写",
    hasDiffLists: true,
  },
  latin: {
    label: "英文/型号变化",
    hint: "请核对英文术语、缩写或型号拼写",
    hasDiffLists: true,
  },
  quoted: {
    label: "引号/书名号变化",
    hint: "请核对引号或书名号内的专有词语",
    hasDiffLists: true,
  },
  low_change: {
    label: "改动较少",
    hint: "改写结果与原文相似度较高，可按需人工微调或尝试深度改写",
    hasDiffLists: false,
  },
  dedup_prefix: {
    label: "已自动去除重复前缀",
    hint: "检测到与上文锚点重复的开头片段，已自动裁剪",
    hasDiffLists: false,
  },
});

export function createInitialState() {
  return {
    boot_id: null,
    last_seq: 0,
    has_snapshot: false,
    engine_state: "loading",
    display_connected: false,
    display_transport: "usb_serial",
    node_ip: "",
    default_mode: "standard",
    last_mode_change_source: null,
    active_job: null,
    last_result_preview: null,
    queue: [],
    recent_jobs: [],
    stats: {
      total_jobs: 0,
      total_chars: 0,
      total_generated_tokens: 0,
      avg_tok_per_sec: 0,
      last_duration_s: 0,
    },
    job_versions: {},
  };
}

function recordVersion(versions, job) {
  if (!job || !job.job_id || typeof job.control_version !== "number") {
    return versions;
  }
  const prev = versions[job.job_id];
  if (prev === undefined || job.control_version > prev) {
    return { ...versions, [job.job_id]: job.control_version };
  }
  return versions;
}

function isStaleVersion(versions, jobId, incomingVersion) {
  if (!jobId || typeof incomingVersion !== "number") {
    return false;
  }
  const known = versions[jobId];
  return known !== undefined && incomingVersion < known;
}

function normalizeQueue(queue) {
  return queue.map((item, idx) => ({
    ...item,
    queue_position: idx + 1,
  }));
}

function upsertRecentJob(recentJobs, job) {
  const filtered = recentJobs.filter((item) => item.job_id !== job.job_id);
  const next = [{ ...job, queue_position: null }, ...filtered];
  next.sort((a, b) => {
    const fa = a.finished_at ?? a.created_at ?? 0;
    const fb = b.finished_at ?? b.created_at ?? 0;
    if (fb !== fa) return fb - fa;
    return String(b.job_id).localeCompare(String(a.job_id));
  });
  return next.slice(0, MAX_RECENT_JOBS);
}

function applySnapshot(prevState, msg) {
  const data = msg.data || {};
  const activeJob = data.active_job ? { ...data.active_job } : null;
  const queue = normalizeQueue(Array.isArray(data.queue) ? data.queue.map((j) => ({ ...j })) : []);
  const recentJobs = Array.isArray(data.recent_jobs)
    ? data.recent_jobs.map((j) => ({ ...j }))
    : [];

  let versions = {};
  if (activeJob) {
    versions = recordVersion(versions, activeJob);
  }
  for (const q of queue) {
    versions = recordVersion(versions, q);
  }
  for (const r of recentJobs) {
    versions = recordVersion(versions, r);
  }

  let preservedPreview = null;
  if (
    !activeJob &&
    prevState.boot_id &&
    prevState.boot_id === msg.boot_id &&
    prevState.last_result_preview
  ) {
    const matched = recentJobs.find(
      (j) => j.job_id === prevState.last_result_preview.job_id && j.has_text
    );
    if (matched) {
      preservedPreview = {
        ...matched,
        output_text: prevState.last_result_preview.output_text || "",
      };
    }
  }

  return {
    boot_id: msg.boot_id ?? null,
    last_seq: msg.seq,
    has_snapshot: true,
    engine_state: data.engine_state ?? "loading",
    display_connected: Boolean(data.display_connected),
    display_transport: data.display_transport ?? "usb_serial",
    node_ip: data.node_ip ?? "",
    default_mode: data.default_mode ?? "standard",
    last_mode_change_source: prevState.boot_id === msg.boot_id ? prevState.last_mode_change_source : null,
    active_job: activeJob,
    last_result_preview: preservedPreview,
    queue,
    recent_jobs: recentJobs,
    stats: data.stats
      ? {
          total_jobs: data.stats.total_jobs ?? 0,
          total_chars: data.stats.total_chars ?? 0,
          total_generated_tokens: data.stats.total_generated_tokens ?? 0,
          avg_tok_per_sec: data.stats.avg_tok_per_sec ?? 0,
          last_duration_s: data.stats.last_duration_s ?? 0,
        }
      : createInitialState().stats,
    job_versions: versions,
  };
}

function applyTokenDelta(state, msg) {
  const active = state.active_job;
  if (!active || active.job_id !== msg.job_id) {
    return { ...state, last_seq: msg.seq };
  }
  const delta = typeof msg.delta === "string" ? msg.delta : "";
  const nextCurrentSegmentText =
    msg.delta === "" ? "" : (active.current_segment_text || "") + delta;
  const nextActive = {
    ...active,
    current_segment_text: nextCurrentSegmentText,
    tok_per_sec_est:
      typeof msg.tok_per_sec_est === "number"
        ? msg.tok_per_sec_est
        : active.tok_per_sec_est ?? 0,
  };
  return {
    ...state,
    last_seq: msg.seq,
    active_job: nextActive,
  };
}

function applySegmentDone(state, msg) {
  const active = state.active_job;
  if (!active || active.job_id !== msg.job_id) {
    return { ...state, last_seq: msg.seq };
  }
  const segWarnings = Array.isArray(msg.warnings) ? msg.warnings : [];
  const nextOutput =
    typeof msg.output_text === "string" ? msg.output_text : active.output_text || "";
  const nextActive = {
    ...active,
    seg_done: typeof msg.seg_done === "number" ? msg.seg_done : active.seg_done,
    seg_total: typeof msg.seg_total === "number" ? msg.seg_total : active.seg_total,
    progress_pct:
      typeof msg.progress_pct === "number" ? msg.progress_pct : active.progress_pct,
    output_text: nextOutput,
    output_chars: nextOutput.length,
    current_segment_text: "",
    generated_tokens:
      (active.generated_tokens || 0) +
      (typeof msg.generated_tokens === "number" ? msg.generated_tokens : 0),
    warnings_count: (active.warnings_count || 0) + segWarnings.length,
  };
  return {
    ...state,
    last_seq: msg.seq,
    active_job: nextActive,
  };
}

function applyJobUpdated(state, msg) {
  const incoming = msg.job;
  if (!incoming || !incoming.job_id) {
    return { ...state, last_seq: msg.seq };
  }

  if (isStaleVersion(state.job_versions, incoming.job_id, incoming.control_version)) {
    return { ...state, last_seq: msg.seq };
  }

  const nextVersions = recordVersion(state.job_versions, incoming);
  let nextActive = state.active_job ? { ...state.active_job } : null;
  let nextPreview = state.last_result_preview;
  let nextQueue = state.queue.filter((item) => item.job_id !== incoming.job_id);
  let nextRecent = state.recent_jobs;

  if (incoming.status === "queued") {
    const existingIdx = state.queue.findIndex((item) => item.job_id === incoming.job_id);
    if (existingIdx >= 0) {
      nextQueue = state.queue.map((item, idx) =>
        idx === existingIdx ? { ...item, ...incoming } : item
      );
    } else {
      nextQueue = [...nextQueue, { ...incoming }];
    }
    nextQueue = normalizeQueue(nextQueue);
  } else if (ACTIVE_STATUSES.has(incoming.status)) {
    nextQueue = normalizeQueue(nextQueue);
    const sameActive = nextActive && nextActive.job_id === incoming.job_id;
    const baseOutput = sameActive ? nextActive.output_text || "" : "";
    const baseCurrent =
      sameActive && incoming.status !== "paused"
        ? nextActive.current_segment_text || ""
        : "";
    const baseTokEst =
      sameActive && incoming.status !== "paused"
        ? nextActive.tok_per_sec_est ?? 0
        : 0;
    const baseBudget = sameActive
      ? nextActive.budget_source ?? null
      : incoming.budget_source ?? null;

    nextActive = {
      ...(sameActive ? nextActive : {}),
      ...incoming,
      queue_position: null,
      budget_source: incoming.budget_source ?? baseBudget,
      output_text: incoming.output_text !== undefined ? incoming.output_text : baseOutput,
      current_segment_text:
        incoming.status === "paused" ? "" : baseCurrent,
      tok_per_sec_est: incoming.status === "paused" ? 0 : baseTokEst,
    };
    nextPreview = null;
  } else if (TERMINAL_STATUSES.has(incoming.status)) {
    nextQueue = normalizeQueue(nextQueue);
    if (nextActive && nextActive.job_id === incoming.job_id) {
      const finalOutputText = nextActive.output_text || "";
      nextPreview = {
        ...incoming,
        queue_position: null,
        output_text: finalOutputText,
      };
      nextActive = null;
    } else if (nextPreview && nextPreview.job_id === incoming.job_id) {
      nextPreview = {
        ...nextPreview,
        ...incoming,
        queue_position: null,
        output_text: nextPreview.output_text || "",
      };
    }
    nextRecent = upsertRecentJob(nextRecent, incoming);
  }

  return {
    ...state,
    last_seq: msg.seq,
    active_job: nextActive,
    last_result_preview: nextPreview,
    queue: nextQueue,
    recent_jobs: nextRecent,
    job_versions: nextVersions,
  };
}

/**
 * Apply a single incoming WebSocket JSON message to state.
 * Returns `{ action: "applied" | "dropped" | "reconnect", reason?: string, state }`.
 */
export function applyWsMessage(state, msg) {
  if (!msg || typeof msg !== "object" || typeof msg.event !== "string") {
    return { action: "dropped", reason: "invalid_message", state };
  }

  if (msg.event === "snapshot") {
    if (typeof msg.seq !== "number") {
      return { action: "dropped", reason: "invalid_seq", state };
    }
    return {
      action: "applied",
      state: applySnapshot(state, msg),
    };
  }

  if (!state.has_snapshot) {
    return { action: "reconnect", reason: "missing_snapshot", state };
  }

  if (msg.boot_id && state.boot_id && msg.boot_id !== state.boot_id) {
    return { action: "reconnect", reason: "boot_id_mismatch", state };
  }

  if (typeof msg.seq !== "number") {
    return { action: "dropped", reason: "invalid_seq", state };
  }

  if (msg.seq <= state.last_seq) {
    return { action: "dropped", reason: "stale_seq", state };
  }

  if (msg.seq > state.last_seq + 1) {
    return { action: "reconnect", reason: "seq_gap", state };
  }

  switch (msg.event) {
    case "token_delta":
      return { action: "applied", state: applyTokenDelta(state, msg) };
    case "segment_done":
      return { action: "applied", state: applySegmentDone(state, msg) };
    case "job_updated":
      return { action: "applied", state: applyJobUpdated(state, msg) };
    case "mode_changed":
      return {
        action: "applied",
        state: {
          ...state,
          last_seq: msg.seq,
          default_mode: msg.default_mode ?? state.default_mode,
          last_mode_change_source: msg.source ?? null,
        },
      };
    case "stats_updated":
      return {
        action: "applied",
        state: {
          ...state,
          last_seq: msg.seq,
          stats: msg.stats ? { ...state.stats, ...msg.stats } : state.stats,
        },
      };
    case "device_status":
      return {
        action: "applied",
        state: {
          ...state,
          last_seq: msg.seq,
          engine_state: msg.engine_state ?? state.engine_state,
          display_connected:
            typeof msg.display_connected === "boolean"
              ? msg.display_connected
              : state.display_connected,
          display_transport: msg.display_transport ?? state.display_transport,
          node_ip: msg.node_ip ?? state.node_ip,
        },
      };
    default:
      return {
        action: "applied",
        state: { ...state, last_seq: msg.seq },
      };
  }
}

/**
 * Apply an authoritative HTTP control response (`POST /api/jobs/{id}/pause|resume|cancel`).
 * Drops responses with an older `control_version`.
 */
export function applyControlResponse(state, resp) {
  if (!resp || !resp.job_id || typeof resp.control_version !== "number") {
    return state;
  }
  if (isStaleVersion(state.job_versions, resp.job_id, resp.control_version)) {
    return state;
  }

  const nextVersions = recordVersion(state.job_versions, resp);
  let nextActive = state.active_job;
  let nextPreview = state.last_result_preview;
  let nextQueue = state.queue;
  let nextRecent = state.recent_jobs;

  if (nextActive && nextActive.job_id === resp.job_id) {
    if (TERMINAL_STATUSES.has(resp.status)) {
      const updated = {
        ...nextActive,
        status: resp.status,
        control_version: resp.control_version,
        queue_position: null,
      };
      nextPreview = { ...updated };
      nextRecent = upsertRecentJob(nextRecent, updated);
      nextActive = null;
    } else {
      nextActive = {
        ...nextActive,
        status: resp.status,
        control_version: resp.control_version,
        current_segment_text:
          resp.status === "paused" ? "" : nextActive.current_segment_text,
        tok_per_sec_est: resp.status === "paused" ? 0 : nextActive.tok_per_sec_est,
      };
    }
  } else {
    const qItem = nextQueue.find((j) => j.job_id === resp.job_id);
    if (qItem) {
      if (TERMINAL_STATUSES.has(resp.status)) {
        const updated = {
          ...qItem,
          status: resp.status,
          control_version: resp.control_version,
          queue_position: null,
        };
        nextQueue = normalizeQueue(
          nextQueue.filter((j) => j.job_id !== resp.job_id)
        );
        nextRecent = upsertRecentJob(nextRecent, updated);
      } else {
        nextQueue = nextQueue.map((j) =>
          j.job_id === resp.job_id
            ? { ...j, status: resp.status, control_version: resp.control_version }
            : j
        );
      }
    }
  }

  return {
    ...state,
    active_job: nextActive,
    last_result_preview: nextPreview,
    queue: nextQueue,
    recent_jobs: nextRecent,
    job_versions: nextVersions,
  };
}

/**
 * Mark finished jobs as body-cleared after `DELETE /api/history/texts` succeeds.
 * Active and queued jobs are strictly untouched.
 */
export function applyClearedHistoryTexts(state) {
  const nextRecent = state.recent_jobs.map((job) => ({
    ...job,
    has_text: false,
  }));
  const nextPreview = state.last_result_preview
    ? {
        ...state.last_result_preview,
        has_text: false,
        output_text: "",
      }
    : null;
  return {
    ...state,
    recent_jobs: nextRecent,
    last_result_preview: nextPreview,
  };
}

/**
 * Determine legal control button states for a job per spec.md Section 4 transition table.
 */
export function getControlCapabilities(job) {
  if (!job || !job.status) {
    return { canPause: false, canResume: false, canCancel: false };
  }
  switch (job.status) {
    case "running":
      return { canPause: true, canResume: false, canCancel: true };
    case "pausing":
      return { canPause: false, canResume: true, canCancel: true };
    case "paused":
      return { canPause: false, canResume: true, canCancel: true };
    case "queued":
      return { canPause: false, canResume: false, canCancel: true };
    default:
      return { canPause: false, canResume: false, canCancel: false };
  }
}
