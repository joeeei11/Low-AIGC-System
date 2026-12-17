from __future__ import annotations

import mimetypes
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import AppConfig
from app.db import SQLiteRepository
from app.discovery import UdpDiscoveryResponder
from app.inference.base import InferenceEngine
from app.inference.llamacpp import LlamaServerAdapter
from app.inference.rkllm import RKLLMServerAdapter
from app.metrics import SystemMetricsCollector
from app.models import (
    ClearHistoryTextsResponse,
    CreateJobRequest,
    CreateJobResponse,
    HealthResponse,
    JobControlResponse,
    JobDetail,
    JobsListResponse,
    ModeChangeSource,
    PowerProfileResponse,
    RewriteMode,
    SegmentRetryRequest,
    SegmentUpdateResponse,
    SetModeRequest,
    SetModeResponse,
    SetPowerProfileRequest,
    SnapshotResponse,
    StatsResponse,
    SystemMetricsResponse,
)
from app.orchestrator import (
    EmptyTextError,
    JobNotFoundError,
    Orchestrator,
    QueueFullError,
    SegmentActionConflictError,
    SegmentNotFoundError,
    TextTooLongError,
)
from app.power import PowerProfileController
from app.security import NetworkAllowlist, NetworkAllowlistMiddleware
from app.transport.base import DisplayTransport
from app.transport.display_link import DisplayLinkManager
from app.transport.serial_transport import UsbSerialDisplayTransport
from app.ws import EventHub


def create_app(
    *,
    config: AppConfig | None = None,
    engine: InferenceEngine | None = None,
    event_hub: EventHub | None = None,
    display_transport: DisplayTransport | None = None,
) -> FastAPI:
    """Application factory enabling dependency injection for Testing Seam 1 and production."""
    cfg = config or AppConfig.from_env()
    if engine is not None:
        inf_engine: InferenceEngine = engine
    elif cfg.engine_type == "rkllm":
        inf_engine = RKLLMServerAdapter(
            base_url=cfg.rkllm_base_url,
            configured_n_ctx=cfg.n_ctx,
            model_name=cfg.rkllm_model_name,
        )
    else:
        inf_engine = LlamaServerAdapter(
            base_url=cfg.llama_base_url,
            configured_n_ctx=cfg.n_ctx,
            model_name=cfg.llama_model_name,
        )
    repo = SQLiteRepository(cfg.db_path, default_mode=RewriteMode(cfg.default_mode))
    hub = event_hub or EventHub()
    orchestrator = Orchestrator(
        config=cfg,
        repo=repo,
        engine=inf_engine,
        event_hub=hub,
    )

    resolved_transport = display_transport
    if resolved_transport is None and cfg.display_serial_port is not None:
        resolved_transport = UsbSerialDisplayTransport(
            port=cfg.display_serial_port,
            baudrate=cfg.display_baudrate,
            discovery_listen_s=cfg.display_discovery_listen_s,
        )

    display_link: DisplayLinkManager | None = None
    if resolved_transport is not None:
        display_link = DisplayLinkManager(
            orchestrator=orchestrator,
            transport=resolved_transport,
            heartbeat_interval_s=cfg.display_heartbeat_interval_s,
            offline_timeout_s=cfg.display_offline_timeout_s,
            job_state_throttle_s=cfg.display_job_state_throttle_s,
        )

    metrics_collector = SystemMetricsCollector(stm32_port=cfg.stm32_serial_port)
    power_controller = PowerProfileController()
    discovery_responder: UdpDiscoveryResponder | None = None
    if cfg.discovery_enabled:
        discovery_responder = UdpDiscoveryResponder(
            port=cfg.discovery_port,
            payload_provider=orchestrator.get_discovery_payload,
        )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        await orchestrator.start()
        # Apply persisted power profile on boot
        saved_profile = repo.get_power_profile()
        power_controller.apply_profile(saved_profile)
        if display_link is not None:
            await display_link.start()
        if discovery_responder is not None:
            await discovery_responder.start()
        try:
            yield
        finally:
            if discovery_responder is not None:
                await discovery_responder.stop()
            if display_link is not None:
                await display_link.stop()
            await orchestrator.stop()

    application = FastAPI(
        title="Edge AIGC Rewriter Inference Node",
        version="0.1.0",
        lifespan=lifespan,
    )
    allowlist = NetworkAllowlist(cfg.allowed_networks)
    application.add_middleware(NetworkAllowlistMiddleware, allowlist=allowlist)
    application.state.config = cfg
    application.state.orchestrator = orchestrator
    application.state.display_link = display_link
    application.state.discovery_responder = discovery_responder
    application.state.metrics_collector = metrics_collector
    application.state.power_controller = power_controller
    application.state.allowlist = allowlist

    @application.get("/api/health", response_model=HealthResponse)
    async def get_health() -> HealthResponse:
        return await orchestrator.get_health()

    @application.get("/api/system/metrics", response_model=SystemMetricsResponse)
    async def get_system_metrics() -> SystemMetricsResponse:
        return SystemMetricsResponse(
            **metrics_collector.collect(power_profile=power_controller.profile.value)
        )

    @application.get("/api/system/power", response_model=PowerProfileResponse)
    async def get_power_profile() -> PowerProfileResponse:
        return PowerProfileResponse(**power_controller.get_status())

    @application.put("/api/system/power", response_model=PowerProfileResponse)
    async def set_power_profile(req: SetPowerProfileRequest) -> PowerProfileResponse:
        repo.set_power_profile(req.profile)
        m = metrics_collector.collect(power_profile=req.profile.value)
        status = power_controller.apply_profile(
            req.profile,
            soc_temp_c=float(m["soc_temp_c"]) if m["available"] else None,
        )
        async with orchestrator.state_lock:
            orchestrator.event_hub.broadcast_locked("power_changed", status)
        return PowerProfileResponse(**status)

    @application.get("/api/snapshot", response_model=SnapshotResponse)
    async def get_snapshot() -> SnapshotResponse:
        return await orchestrator.get_snapshot()

    @application.post("/api/jobs", response_model=CreateJobResponse, status_code=201)
    async def create_job(req: CreateJobRequest) -> CreateJobResponse:
        try:
            return await orchestrator.submit_job(text=req.text, mode=req.mode)
        except EmptyTextError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except TextTooLongError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except QueueFullError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc

    @application.get("/api/jobs", response_model=JobsListResponse)
    async def list_jobs(limit: int = Query(default=20, ge=1, le=100)) -> JobsListResponse:
        return await orchestrator.get_jobs_list(limit=limit)

    @application.get("/api/jobs/{job_id}", response_model=JobDetail)
    async def get_job_detail(job_id: str) -> JobDetail:
        detail = await orchestrator.get_job_detail(job_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return detail

    @application.post("/api/jobs/{job_id}/pause", response_model=JobControlResponse)
    async def pause_job(job_id: str) -> JobControlResponse:
        try:
            return await orchestrator.pause_job(job_id)
        except JobNotFoundError as exc:
            raise HTTPException(status_code=404, detail="任务不存在") from exc

    @application.post("/api/jobs/{job_id}/resume", response_model=JobControlResponse)
    async def resume_job(job_id: str) -> JobControlResponse:
        try:
            return await orchestrator.resume_job(job_id)
        except JobNotFoundError as exc:
            raise HTTPException(status_code=404, detail="任务不存在") from exc

    @application.post("/api/jobs/{job_id}/cancel", response_model=JobControlResponse)
    async def cancel_job(job_id: str) -> JobControlResponse:
        try:
            return await orchestrator.cancel_job(job_id)
        except JobNotFoundError as exc:
            raise HTTPException(status_code=404, detail="任务不存在") from exc

    @application.post(
        "/api/jobs/{job_id}/segments/{seg_index}/retry",
        response_model=SegmentUpdateResponse,
    )
    async def retry_segment(
        job_id: str,
        seg_index: int,
        req: SegmentRetryRequest | None = None,
    ) -> SegmentUpdateResponse:
        try:
            return await orchestrator.retry_segment(
                job_id,
                seg_index,
                mode=req.mode if req is not None else None,
            )
        except (JobNotFoundError, SegmentNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="任务或分片不存在") from exc
        except SegmentActionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post(
        "/api/jobs/{job_id}/segments/{seg_index}/revert",
        response_model=SegmentUpdateResponse,
    )
    async def revert_segment(job_id: str, seg_index: int) -> SegmentUpdateResponse:
        try:
            return await orchestrator.revert_segment(job_id, seg_index)
        except (JobNotFoundError, SegmentNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="任务或分片不存在") from exc
        except SegmentActionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.put("/api/mode", response_model=SetModeResponse)
    async def set_mode(req: SetModeRequest) -> SetModeResponse:
        return await orchestrator.set_default_mode(
            req.mode, source=ModeChangeSource.WORKBENCH
        )

    @application.get("/api/stats", response_model=StatsResponse)
    async def get_stats() -> StatsResponse:
        return await orchestrator.get_stats()

    @application.delete(
        "/api/history/texts", response_model=ClearHistoryTextsResponse
    )
    async def clear_history_texts() -> ClearHistoryTextsResponse:
        return await orchestrator.clear_history_texts()

    @application.websocket("/ws")
    async def websocket_events(ws: WebSocket) -> None:
        await ws.accept()
        queue = await orchestrator.register_ws_client()
        try:
            async with anyio.create_task_group() as tg:

                async def _sender() -> None:
                    try:
                        while True:
                            msg: dict[str, Any] | None = await queue.get()
                            if msg is None:
                                tg.cancel_scope.cancel()
                                return
                            await ws.send_json(msg)
                    except (WebSocketDisconnect, RuntimeError):
                        tg.cancel_scope.cancel()

                async def _receiver() -> None:
                    try:
                        while True:
                            message = await ws.receive()
                            if message.get("type") == "websocket.disconnect":
                                tg.cancel_scope.cancel()
                                return
                    except WebSocketDisconnect:
                        tg.cancel_scope.cancel()

                tg.start_soon(_sender)
                tg.start_soon(_receiver)
        finally:
            orchestrator.unregister_ws_client_nowait(queue)

    # --- Static Workbench Hosting (offline native HTML/CSS/JS, zero Node build) ---
    mimetypes.add_type("application/javascript", ".js")
    mimetypes.add_type("text/css", ".css")

    web_root = (
        Path(cfg.web_dir).resolve()
        if cfg.web_dir is not None
        else Path(__file__).resolve().parents[2] / "web"
    )
    application.state.web_root = web_root

    def _serve_web_file(filename: str, media_type: str) -> FileResponse:
        target = web_root / filename
        if not target.is_file():
            raise HTTPException(status_code=404, detail="工作台静态资源不存在")
        return FileResponse(
            target,
            media_type=media_type,
            headers={"Cache-Control": "no-cache"},
        )

    @application.get("/", include_in_schema=False)
    async def workbench_index() -> FileResponse:
        return _serve_web_file("index.html", "text/html; charset=utf-8")

    @application.get("/styles.css", include_in_schema=False)
    async def workbench_styles() -> FileResponse:
        return _serve_web_file("styles.css", "text/css; charset=utf-8")

    @application.get("/state.js", include_in_schema=False)
    async def workbench_state_js() -> FileResponse:
        return _serve_web_file("state.js", "application/javascript; charset=utf-8")

    @application.get("/app.js", include_in_schema=False)
    async def workbench_app_js() -> FileResponse:
        return _serve_web_file("app.js", "application/javascript; charset=utf-8")

    @application.get("/diff.js", include_in_schema=False)
    async def workbench_diff_js() -> FileResponse:
        return _serve_web_file("diff.js", "application/javascript; charset=utf-8")

    @application.get("/doc_io.js", include_in_schema=False)
    async def workbench_doc_io_js() -> FileResponse:
        return _serve_web_file("doc_io.js", "application/javascript; charset=utf-8")

    if web_root.is_dir():
        application.mount(
            "/static",
            StaticFiles(directory=str(web_root)),
            name="workbench-static",
        )

    return application


app = create_app()
