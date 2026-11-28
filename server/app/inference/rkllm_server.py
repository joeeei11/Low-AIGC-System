from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.inference.rkllm import (
    RKLLMRuntime,
    RKLLMRuntimeBinding,
    RKLLMStreamChunk,
)

logger = logging.getLogger(__name__)


def _extract_system_and_user_prompts(messages: Any) -> tuple[str, str]:
    system_parts: list[str] = []
    user_parts: list[str] = []
    if isinstance(messages, list):
        for item in messages:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role", "")).strip().lower()
            content = str(item.get("content", ""))
            if not content:
                continue
            if role == "system":
                system_parts.append(content)
            elif role == "user":
                user_parts.append(content)
    return "\n".join(system_parts), "\n".join(user_parts)


def create_rkllm_server_app(
    *,
    runtime: RKLLMRuntime | None = None,
    model_path: str | None = None,
    lib_path: str = "librkllmrt.so",
    platform: str = "rk3576",
    n_ctx: int = 2048,
    max_new_tokens: int = 1024,
) -> FastAPI:
    """Create the local RK3576 RKLLM NPU HTTP daemon (OpenAI-compatible SSE + /abort)."""

    state: dict[str, Any] = {
        "runtime": runtime,
        "loading": runtime is None,
        "error": None,
        "n_ctx": runtime.n_ctx if runtime is not None else n_ctx,
        "platform": platform,
    }
    infer_lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if state["runtime"] is None and model_path:
            state["loading"] = True
            try:
                rt = await asyncio.to_thread(
                    RKLLMRuntimeBinding,
                    model_path=model_path,
                    lib_path=lib_path,
                    platform=platform,
                    max_context_len=n_ctx,
                    max_new_tokens=max_new_tokens,
                )
                state["runtime"] = rt
                state["n_ctx"] = rt.n_ctx
                state["error"] = None
            except Exception as exc:
                logger.exception("Failed to initialize RKLLM runtime")
                state["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                state["loading"] = False
        try:
            yield
        finally:
            rt = state.get("runtime")
            if rt is not None and runtime is None:
                rt.close()
                state["runtime"] = None

    app = FastAPI(title="Edge AIGC RKLLM Local NPU Server", lifespan=lifespan)

    @app.get("/health")
    async def health() -> JSONResponse:
        if state["loading"]:
            return JSONResponse(status_code=503, content={"status": "loading"})
        if state["error"] is not None:
            return JSONResponse(
                status_code=503,
                content={"status": "error", "error": state["error"]},
            )
        rt: RKLLMRuntime | None = state["runtime"]
        if rt is None or not rt.ready:
            return JSONResponse(status_code=503, content={"status": "loading"})
        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "engine": "rkllm",
                "platform": state["platform"],
                "model": rt.model_name,
            },
        )

    @app.get("/props")
    async def props() -> JSONResponse:
        rt: RKLLMRuntime | None = state["runtime"]
        if rt is None or not rt.ready:
            return JSONResponse(status_code=503, content={"status": "loading"})
        return JSONResponse(
            status_code=200,
            content={
                "engine": "rkllm",
                "platform": state["platform"],
                "model": rt.model_name,
                "tokenizer_source": "estimate",
                "default_generation_settings": {
                    "n_ctx": rt.n_ctx,
                },
            },
        )

    @app.post("/abort")
    async def abort_generation() -> dict[str, Any]:
        rt: RKLLMRuntime | None = state["runtime"]
        if rt is not None and rt.ready:
            rt.abort()
            return {"ok": True, "aborted": True}
        return {"ok": False, "aborted": False}

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> Any:
        rt: RKLLMRuntime | None = state["runtime"]
        if rt is None or not rt.ready:
            raise HTTPException(status_code=503, detail="RKLLM runtime is loading")

        body = await request.json()
        messages = body.get("messages", [])
        system_prompt, user_prompt = _extract_system_and_user_prompts(messages)
        if not user_prompt:
            raise HTTPException(status_code=400, detail="Missing user message")

        temperature = float(body.get("temperature", 0.62))
        top_p = float(body.get("top_p", 0.9))
        frequency_penalty = float(body.get("frequency_penalty", 0.2))
        presence_penalty = float(body.get("presence_penalty", 0.0))
        req_max_tokens = int(body.get("max_tokens") or max_new_tokens)

        chat_kwargs = body.get("chat_template_kwargs")
        enable_thinking = bool(body.get("enable_thinking", False))
        if isinstance(chat_kwargs, dict) and "enable_thinking" in chat_kwargs:
            enable_thinking = bool(chat_kwargs["enable_thinking"])

        stream = bool(body.get("stream", True))
        req_id = f"rkllm-{uuid.uuid4().hex[:16]}"
        created = int(time.time())
        model_name = str(body.get("model") or rt.model_name)

        async def sse_generator() -> AsyncIterator[str]:
            async with infer_lock:
                loop = asyncio.get_running_loop()
                out_q: asyncio.Queue[RKLLMStreamChunk | None] = asyncio.Queue()
                stop_flag = False

                def _run_sync() -> None:
                    try:
                        for item in rt.generate_stream(
                            system_prompt=system_prompt,
                            user_prompt=user_prompt,
                            temperature=temperature,
                            top_p=top_p,
                            frequency_penalty=frequency_penalty,
                            presence_penalty=presence_penalty,
                            max_new_tokens=req_max_tokens,
                            enable_thinking=enable_thinking,
                        ):
                            loop.call_soon_threadsafe(out_q.put_nowait, item)
                            if stop_flag or item.done:
                                break
                    finally:
                        loop.call_soon_threadsafe(out_q.put_nowait, None)

                worker_fut = loop.run_in_executor(None, _run_sync)
                try:
                    while True:
                        if await request.is_disconnected():
                            stop_flag = True
                            rt.abort()
                            break
                        try:
                            item = await asyncio.wait_for(out_q.get(), timeout=0.2)
                        except TimeoutError:
                            continue
                        if item is None:
                            break
                        if item.error:
                            err_chunk = {
                                "id": req_id,
                                "object": "chat.completion.chunk",
                                "created": created,
                                "model": model_name,
                                "error": {"message": item.error},
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {},
                                        "finish_reason": "error",
                                    }
                                ],
                            }
                            yield f"data: {json.dumps(err_chunk, ensure_ascii=False)}\n\n"
                            break

                        if item.delta:
                            chunk_obj = {
                                "id": req_id,
                                "object": "chat.completion.chunk",
                                "created": created,
                                "model": model_name,
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {"content": item.delta},
                                        "finish_reason": None,
                                    }
                                ],
                            }
                            yield f"data: {json.dumps(chunk_obj, ensure_ascii=False)}\n\n"

                        if item.done:
                            final_chunk: dict[str, Any] = {
                                "id": req_id,
                                "object": "chat.completion.chunk",
                                "created": created,
                                "model": model_name,
                                "choices": [
                                    {
                                        "index": 0,
                                        "delta": {},
                                        "finish_reason": item.finish_reason,
                                    }
                                ],
                            }
                            if item.generated_tokens is not None:
                                final_chunk["timings"] = {
                                    "predicted_n": item.generated_tokens
                                }
                                final_chunk["usage"] = {
                                    "prompt_tokens": item.prefill_tokens or 0,
                                    "completion_tokens": item.generated_tokens,
                                    "total_tokens": (item.prefill_tokens or 0)
                                    + item.generated_tokens,
                                }
                            yield f"data: {json.dumps(final_chunk, ensure_ascii=False)}\n\n"
                            yield "data: [DONE]\n\n"
                            break
                except (asyncio.CancelledError, GeneratorExit):
                    stop_flag = True
                    rt.abort()
                    raise
                finally:
                    stop_flag = True
                    try:
                        await asyncio.shield(worker_fut)
                    except (asyncio.CancelledError, RuntimeError, OSError) as exc:
                        logger.debug("RKLLM worker cleanup caught %s", type(exc).__name__)

        if stream:
            return StreamingResponse(sse_generator(), media_type="text/event-stream")

        # Non-streaming fallback
        async with infer_lock:
            parts: list[str] = []
            gen_tokens = 0
            finish_reason = "stop"
            for item in rt.generate_stream(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=temperature,
                top_p=top_p,
                frequency_penalty=frequency_penalty,
                presence_penalty=presence_penalty,
                max_new_tokens=req_max_tokens,
                enable_thinking=enable_thinking,
            ):
                if item.delta:
                    parts.append(item.delta)
                if item.done:
                    finish_reason = item.finish_reason
                    if item.generated_tokens is not None:
                        gen_tokens = item.generated_tokens
                    break
            return {
                "id": req_id,
                "object": "chat.completion",
                "created": created,
                "model": model_name,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "".join(parts)},
                        "finish_reason": finish_reason,
                    }
                ],
                "usage": {"completion_tokens": gen_tokens},
                "timings": {"predicted_n": gen_tokens},
            }

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(
        description="Local RK3576 RKLLM NPU OpenAI-compatible SSE server"
    )
    parser.add_argument(
        "--model-path",
        default=os.getenv("RKLLM_MODEL_PATH", ""),
        required=not bool(os.getenv("RKLLM_MODEL_PATH")),
        help="Path to the .rkllm model file",
    )
    parser.add_argument(
        "--lib-path",
        default=os.getenv("RKLLM_LIB_PATH", "librkllmrt.so"),
        help="Path to Rockchip librkllmrt.so (v1.3.1)",
    )
    parser.add_argument(
        "--platform",
        default=os.getenv("RKLLM_PLATFORM", "rk3576"),
        help="Target Rockchip platform (default: rk3576)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind address (strictly loopback 127.0.0.1 by default)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("RKLLM_PORT", "8182")),
        help="Listen port (default: 8182)",
    )
    parser.add_argument(
        "--n-ctx",
        type=int,
        default=int(os.getenv("RKLLM_N_CTX", "2048")),
        help="Maximum context length (default: 2048)",
    )
    parser.add_argument(
        "--max-new-tokens",
        type=int,
        default=int(os.getenv("RKLLM_MAX_NEW_TOKENS", "1024")),
        help="Maximum new tokens per segment (default: 1024)",
    )
    args = parser.parse_args()

    app = create_rkllm_server_app(
        model_path=args.model_path,
        lib_path=args.lib_path,
        platform=args.platform,
        n_ctx=args.n_ctx,
        max_new_tokens=args.max_new_tokens,
    )
    uvicorn.run(app, host=args.host, port=args.port, workers=1, log_level="info")


if __name__ == "__main__":
    main()
