import test from "node:test";
import assert from "node:assert/strict";

import {
  createInitialState,
  applyWsMessage,
  applyControlResponse,
  applyClearedHistoryTexts,
  getControlCapabilities,
} from "../state.js";

function makeJobSummary(overrides = {}) {
  return {
    job_id: "job_20261128_001",
    status: "running",
    mode: "standard",
    control_version: 2,
    source_preview: "这是一段测试原文...",
    source_chars: 120,
    output_chars: 0,
    seg_done: 0,
    seg_total: 3,
    progress_pct: 0,
    generated_tokens: 0,
    avg_tok_per_sec: 0,
    duration_s: 0,
    warnings_count: 0,
    has_text: true,
    queue_position: null,
    error: null,
    created_at: 1795710000,
    started_at: 1795710001,
    finished_at: null,
    ...overrides,
  };
}

function makeSnapshotMsg(overrides = {}) {
  return {
    seq: 10,
    event: "snapshot",
    boot_id: "b_1795709000_ab12",
    data: {
      engine_state: "ready",
      display_connected: true,
      display_transport: "usb_serial",
      node_ip: "192.168.1.50",
      default_mode: "standard",
      active_job: null,
      queue: [],
      recent_jobs: [],
      stats: {
        total_jobs: 1,
        total_chars: 500,
        total_generated_tokens: 400,
        avg_tok_per_sec: 10.5,
        last_duration_s: 12.3,
      },
      ...(overrides.data || {}),
    },
    ...Object.fromEntries(
      Object.entries(overrides).filter(([k]) => k !== "data")
    ),
  };
}

test("snapshot replaces local state completely and records boot_id and last_seq", () => {
  const s0 = createInitialState();
  const snap = makeSnapshotMsg({
    seq: 42,
    boot_id: "b_boot_1",
    data: {
      default_mode: "deep",
      active_job: {
        ...makeJobSummary({ job_id: "job_1", mode: "conservative", control_version: 5 }),
        budget_source: "engine",
        tok_per_sec_est: 11.2,
        output_text: "已完成第一段",
        current_segment_text: "正在生成",
      },
      queue: [
        makeJobSummary({ job_id: "job_2", status: "queued", mode: "deep", queue_position: 1, control_version: 1 }),
      ],
    },
  });

  const res = applyWsMessage(s0, snap);
  assert.equal(res.action, "applied");
  assert.equal(res.state.boot_id, "b_boot_1");
  assert.equal(res.state.last_seq, 42);
  assert.equal(res.state.default_mode, "deep");
  assert.equal(res.state.active_job.job_id, "job_1");
  assert.equal(res.state.active_job.mode, "conservative");
  assert.equal(res.state.queue.length, 1);
  assert.equal(res.state.queue[0].queue_position, 1);
});

test("seq <= last_seq events are silently dropped without mutating state", () => {
  let state = applyWsMessage(createInitialState(), makeSnapshotMsg({ seq: 10 })).state;

  const dup = applyWsMessage(state, {
    seq: 10,
    event: "mode_changed",
    default_mode: "deep",
    source: "display_terminal",
  });
  assert.equal(dup.action, "dropped");
  assert.equal(dup.state.default_mode, "standard");
  assert.equal(dup.state.last_seq, 10);

  const older = applyWsMessage(state, {
    seq: 7,
    event: "mode_changed",
    default_mode: "conservative",
    source: "workbench",
  });
  assert.equal(older.action, "dropped");
  assert.equal(older.state.default_mode, "standard");
  assert.equal(older.state.last_seq, 10);
});

test("seq > last_seq + 1 triggers reconnect without mutating state", () => {
  const state = applyWsMessage(createInitialState(), makeSnapshotMsg({ seq: 10 })).state;

  const gap = applyWsMessage(state, {
    seq: 12,
    event: "mode_changed",
    default_mode: "deep",
    source: "workbench",
  });
  assert.equal(gap.action, "reconnect");
  assert.equal(gap.reason, "seq_gap");
  assert.equal(gap.state.last_seq, 10);
  assert.equal(gap.state.default_mode, "standard");
});

test("boot_id change in new snapshot resets state cleanly, and mismatched boot_id on non-snapshot triggers reconnect", () => {
  const s1 = applyWsMessage(
    createInitialState(),
    makeSnapshotMsg({ seq: 25, boot_id: "b_old" })
  ).state;

  const mismatchEvent = applyWsMessage(s1, {
    seq: 26,
    boot_id: "b_new",
    event: "device_status",
    engine_state: "loading",
    display_connected: true,
    display_transport: "usb_serial",
    node_ip: "192.168.1.50",
  });
  assert.equal(mismatchEvent.action, "reconnect");
  assert.equal(mismatchEvent.reason, "boot_id_mismatch");

  const newSnap = applyWsMessage(
    s1,
    makeSnapshotMsg({ seq: 1, boot_id: "b_new", data: { default_mode: "conservative" } })
  );
  assert.equal(newSnap.action, "applied");
  assert.equal(newSnap.state.boot_id, "b_new");
  assert.equal(newSnap.state.last_seq, 1);
  assert.equal(newSnap.state.default_mode, "conservative");
});

test("stale control_version in job_updated and control response is rejected", () => {
  let state = applyWsMessage(
    createInitialState(),
    makeSnapshotMsg({
      seq: 10,
      data: {
        active_job: {
          ...makeJobSummary({ job_id: "job_1", status: "paused", control_version: 8 }),
          budget_source: "engine",
          tok_per_sec_est: 0,
          output_text: "第一段",
          current_segment_text: "",
        },
      },
    })
  ).state;

  // seq advances to 11, but control_version 7 < 8 -> must ignore stale job payload
  const staleRes = applyWsMessage(state, {
    seq: 11,
    event: "job_updated",
    job: makeJobSummary({ job_id: "job_1", status: "running", control_version: 7 }),
    queue_len: 0,
  });
  assert.equal(staleRes.action, "applied");
  assert.equal(staleRes.state.last_seq, 11);
  assert.equal(staleRes.state.active_job.status, "paused");
  assert.equal(staleRes.state.active_job.control_version, 8);

  // Stale HTTP control response must also be rejected
  const afterStaleHttp = applyControlResponse(staleRes.state, {
    ok: true,
    job_id: "job_1",
    status: "pausing",
    control_version: 6,
  });
  assert.equal(afterStaleHttp.active_job.status, "paused");
  assert.equal(afterStaleHttp.active_job.control_version, 8);

  // Newer HTTP control response is accepted immediately
  const afterFreshHttp = applyControlResponse(afterStaleHttp, {
    ok: true,
    job_id: "job_1",
    status: "running",
    control_version: 9,
  });
  assert.equal(afterFreshHttp.active_job.status, "running");
  assert.equal(afterFreshHttp.active_job.control_version, 9);
});

test("mode_changed updates default_mode without mutating locked active_job.mode or queued modes", () => {
  let state = applyWsMessage(
    createInitialState(),
    makeSnapshotMsg({
      seq: 10,
      data: {
        default_mode: "standard",
        active_job: {
          ...makeJobSummary({ job_id: "job_1", mode: "conservative", control_version: 2 }),
          budget_source: "engine",
          tok_per_sec_est: 9.5,
          output_text: "",
          current_segment_text: "",
        },
        queue: [
          makeJobSummary({
            job_id: "job_2",
            status: "queued",
            mode: "standard",
            queue_position: 1,
            control_version: 1,
          }),
        ],
      },
    })
  ).state;

  const res = applyWsMessage(state, {
    seq: 11,
    event: "mode_changed",
    default_mode: "deep",
    source: "display_terminal",
  });
  assert.equal(res.state.default_mode, "deep");
  assert.equal(res.state.last_mode_change_source, "display_terminal");
  assert.equal(res.state.active_job.mode, "conservative");
  assert.equal(res.state.queue[0].mode, "standard");
});

test("token_delta, segment_done, queue promotion, completion preview, and history clear work end-to-end", () => {
  let state = applyWsMessage(
    createInitialState(),
    makeSnapshotMsg({
      seq: 1,
      data: {
        active_job: {
          ...makeJobSummary({ job_id: "job_1", status: "running", seg_done: 0, seg_total: 2, control_version: 2 }),
          budget_source: "engine",
          tok_per_sec_est: 0,
          output_text: "",
          current_segment_text: "",
        },
        queue: [
          makeJobSummary({ job_id: "job_2", status: "queued", queue_position: 1, control_version: 1 }),
          makeJobSummary({ job_id: "job_3", status: "queued", queue_position: 2, control_version: 1 }),
        ],
      },
    })
  ).state;

  state = applyWsMessage(state, {
    seq: 2,
    event: "token_delta",
    job_id: "job_1",
    seg_index: 0,
    delta: "第一段流式",
    tok_per_sec_est: 12.4,
  }).state;
  assert.equal(state.active_job.current_segment_text, "第一段流式");
  assert.equal(state.active_job.tok_per_sec_est, 12.4);

  state = applyWsMessage(state, {
    seq: 3,
    event: "segment_done",
    job_id: "job_1",
    seg_index: 0,
    seg_done: 1,
    seg_total: 2,
    progress_pct: 50,
    generated_tokens: 18,
    retry_count: 0,
    warnings: [{ type: "number", missing: ["3.5%"], added: ["35%"] }],
    output_text: "第一段已完成。",
  }).state;
  assert.equal(state.active_job.output_text, "第一段已完成。");
  assert.equal(state.active_job.current_segment_text, "");
  assert.equal(state.active_job.seg_done, 1);
  assert.equal(state.active_job.progress_pct, 50);
  assert.equal(state.active_job.warnings_count, 1);

  // Job 1 completes -> moves to recent_jobs, retains last_result_preview for copy
  state = applyWsMessage(state, {
    seq: 4,
    event: "job_updated",
    job: makeJobSummary({
      job_id: "job_1",
      status: "completed",
      seg_done: 2,
      seg_total: 2,
      progress_pct: 100,
      control_version: 4,
      finished_at: 1795710100,
    }),
    queue_len: 2,
  }).state;
  assert.equal(state.active_job, null);
  assert.equal(state.recent_jobs[0].job_id, "job_1");
  assert.equal(state.last_result_preview.job_id, "job_1");
  assert.equal(state.last_result_preview.output_text, "第一段已完成。");

  // Job 2 promoted to running -> removed from queue, job_3 renumbered to queue_position 1
  state = applyWsMessage(state, {
    seq: 5,
    event: "job_updated",
    job: makeJobSummary({
      job_id: "job_2",
      status: "running",
      queue_position: null,
      control_version: 2,
    }),
    queue_len: 1,
  }).state;
  assert.equal(state.active_job.job_id, "job_2");
  assert.equal(state.queue.length, 1);
  assert.equal(state.queue[0].job_id, "job_3");
  assert.equal(state.queue[0].queue_position, 1);

  // Clear finished history texts -> only recent_jobs get has_text=false; active & queue untouched
  const cleared = applyClearedHistoryTexts(state);
  assert.equal(cleared.recent_jobs[0].has_text, false);
  assert.equal(cleared.active_job.has_text, true);
  assert.equal(cleared.queue[0].has_text, true);
});

test("stats_updated and device_status apply cleanly at seq = last_seq + 1", () => {
  let state = applyWsMessage(createInitialState(), makeSnapshotMsg({ seq: 5 })).state;

  const statsRes = applyWsMessage(state, {
    seq: 6,
    event: "stats_updated",
    stats: {
      total_jobs: 13,
      total_chars: 19840,
      total_generated_tokens: 28020,
      avg_tok_per_sec: 10.9,
      last_duration_s: 21.3,
    },
  });
  assert.equal(statsRes.action, "applied");
  assert.equal(statsRes.state.last_seq, 6);
  assert.equal(statsRes.state.stats.total_jobs, 13);
  assert.equal(statsRes.state.stats.last_duration_s, 21.3);

  const devRes = applyWsMessage(statsRes.state, {
    seq: 7,
    event: "device_status",
    engine_state: "loading",
    display_connected: false,
    display_transport: "usb_serial",
    node_ip: "192.168.1.99",
  });
  assert.equal(devRes.action, "applied");
  assert.equal(devRes.state.last_seq, 7);
  assert.equal(devRes.state.engine_state, "loading");
  assert.equal(devRes.state.display_connected, false);
  assert.equal(devRes.state.node_ip, "192.168.1.99");
});

test("getControlCapabilities matches transition table across all job statuses", () => {
  assert.deepEqual(getControlCapabilities(null), {
    canPause: false,
    canResume: false,
    canCancel: false,
  });
  assert.deepEqual(getControlCapabilities({ status: "running" }), {
    canPause: true,
    canResume: false,
    canCancel: true,
  });
  assert.deepEqual(getControlCapabilities({ status: "pausing" }), {
    canPause: false,
    canResume: true,
    canCancel: true,
  });
  assert.deepEqual(getControlCapabilities({ status: "paused" }), {
    canPause: false,
    canResume: true,
    canCancel: true,
  });
  assert.deepEqual(getControlCapabilities({ status: "queued" }), {
    canPause: false,
    canResume: false,
    canCancel: true,
  });
  for (const terminal of ["completed", "cancelled", "failed"]) {
    assert.deepEqual(getControlCapabilities({ status: terminal }), {
      canPause: false,
      canResume: false,
      canCancel: false,
    });
  }
});

test("token_delta with empty delta resets current_segment_text on segment retry", () => {
  let state = applyWsMessage(
    createInitialState(),
    makeSnapshotMsg({
      seq: 1,
      data: {
        active_job: {
          ...makeJobSummary({ job_id: "job_retry", status: "running", seg_done: 0, seg_total: 2, control_version: 2 }),
          budget_source: "engine",
          tok_per_sec_est: 0,
          output_text: "",
          current_segment_text: "",
        },
      },
    })
  ).state;

  state = applyWsMessage(state, {
    seq: 2,
    event: "token_delta",
    job_id: "job_retry",
    seg_index: 0,
    delta: "截断前的废弃输出",
    tok_per_sec_est: 10.2,
  }).state;
  assert.equal(state.active_job.current_segment_text, "截断前的废弃输出");

  // Retry starts -> server emits delta="" to clear discarded attempt 0 preview
  state = applyWsMessage(state, {
    seq: 3,
    event: "token_delta",
    job_id: "job_retry",
    seg_index: 0,
    delta: "",
    tok_per_sec_est: 0,
  }).state;
  assert.equal(state.active_job.current_segment_text, "");
  assert.equal(state.active_job.tok_per_sec_est, 0);

  // Attempt 1 tokens start cleanly without concatenating discarded attempt 0 text
  state = applyWsMessage(state, {
    seq: 4,
    event: "token_delta",
    job_id: "job_retry",
    seg_index: 0,
    delta: "重试后的完整改写",
    tok_per_sec_est: 11.5,
  }).state;
  assert.equal(state.active_job.current_segment_text, "重试后的完整改写");
});

test("cancelled or failed active job never copies uncommitted current_segment_text into last_result_preview", () => {
  for (const terminalStatus of ["cancelled", "failed"]) {
    let state = applyWsMessage(
      createInitialState(),
      makeSnapshotMsg({
        seq: 1,
        data: {
          active_job: {
            ...makeJobSummary({ job_id: "job_abort", status: "running", seg_done: 0, seg_total: 2, control_version: 2 }),
            budget_source: "engine",
            tok_per_sec_est: 8.0,
            output_text: "",
            current_segment_text: "未落盘的半截流式文本",
          },
        },
      })
    ).state;

    state = applyWsMessage(state, {
      seq: 2,
      event: "job_updated",
      job: makeJobSummary({
        job_id: "job_abort",
        status: terminalStatus,
        seg_done: 0,
        seg_total: 2,
        control_version: 3,
        finished_at: 1795710050,
        error: terminalStatus === "failed" ? "推理首字超时" : null,
      }),
      queue_len: 0,
    }).state;

    assert.equal(state.active_job, null);
    assert.equal(state.last_result_preview.job_id, "job_abort");
    assert.equal(state.last_result_preview.status, terminalStatus);
    assert.equal(state.last_result_preview.output_text, "");
  }
});

test("promoting queued job without budget_source leaves budget_source null instead of mislabeling as engine", () => {
  let state = applyWsMessage(
    createInitialState(),
    makeSnapshotMsg({
      seq: 1,
      data: {
        queue: [
          makeJobSummary({
            job_id: "job_q1",
            status: "queued",
            queue_position: 1,
            control_version: 1,
          }),
        ],
      },
    })
  ).state;

  // job_updated carries JobSummary (which does not include budget_source)
  state = applyWsMessage(state, {
    seq: 2,
    event: "job_updated",
    job: makeJobSummary({
      job_id: "job_q1",
      status: "running",
      queue_position: null,
      control_version: 2,
    }),
    queue_len: 0,
  }).state;

  assert.equal(state.active_job.job_id, "job_q1");
  assert.equal(state.active_job.budget_source, null);

  // Subsequent job_updated for same active job preserves null until snapshot provides authoritative value
  state = applyWsMessage(state, {
    seq: 3,
    event: "job_updated",
    job: makeJobSummary({
      job_id: "job_q1",
      status: "pausing",
      queue_position: null,
      control_version: 3,
    }),
    queue_len: 0,
  }).state;
  assert.equal(state.active_job.budget_source, null);
});

test("HTTP cancel before WS job_updated merges authoritative finished_at, duration_s, and error into last_result_preview", () => {
  let state = applyWsMessage(
    createInitialState(),
    makeSnapshotMsg({
      seq: 10,
      data: {
        active_job: {
          ...makeJobSummary({
            job_id: "job_race",
            status: "running",
            seg_done: 1,
            seg_total: 3,
            control_version: 3,
            duration_s: 4.0,
            finished_at: null,
          }),
          budget_source: "engine",
          tok_per_sec_est: 10.0,
          output_text: "第一段已落盘正文。",
          current_segment_text: "第二段未落盘内容",
        },
      },
    })
  ).state;

  // 1) HTTP cancel response arrives first -> clears active_job and creates provisional last_result_preview
  state = applyControlResponse(state, {
    ok: true,
    job_id: "job_race",
    status: "cancelled",
    control_version: 4,
  });
  assert.equal(state.active_job, null);
  assert.equal(state.last_result_preview.job_id, "job_race");
  assert.equal(state.last_result_preview.status, "cancelled");
  assert.equal(state.last_result_preview.finished_at, null);
  assert.equal(state.last_result_preview.output_text, "第一段已落盘正文。");

  // 2) WS job_updated arrives shortly after with same control_version and authoritative terminal metadata
  state = applyWsMessage(state, {
    seq: 11,
    event: "job_updated",
    job: makeJobSummary({
      job_id: "job_race",
      status: "cancelled",
      seg_done: 1,
      seg_total: 3,
      control_version: 4,
      duration_s: 6.7,
      finished_at: 1795710123,
      error: "用户主动取消",
    }),
    queue_len: 0,
  }).state;

  assert.equal(state.active_job, null);
  assert.equal(state.last_result_preview.job_id, "job_race");
  assert.equal(state.last_result_preview.finished_at, 1795710123);
  assert.equal(state.last_result_preview.duration_s, 6.7);
  assert.equal(state.last_result_preview.error, "用户主动取消");
  assert.equal(state.last_result_preview.output_text, "第一段已落盘正文。");
});
