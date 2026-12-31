import asyncio
import json
from collections.abc import AsyncGenerator, Callable, Coroutine
from typing import Any
from fastapi import HTTPException
from fastapi.responses import StreamingResponse


def format_sse(event: str, data: dict) -> str:
    """Serialize one Server-Sent Event frame with JSON payload."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _iter_word_chunks(text: str, target_chars: int = 24) -> list[str]:
    """Split finalized reply text cleanly along whitespace boundaries for smooth SSE streaming."""
    if not text:
        return []
    out: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for token in text.split(" "):
        piece = token if not cur else f" {token}"
        cur.append(piece)
        cur_len += len(piece)
        if cur_len >= target_chars or "\n" in token:
            out.append("".join(cur))
            cur = []
            cur_len = 0
    if cur:
        out.append("".join(cur))
    return out


def make_verified_chat_stream_response(
    coro_factory: Callable[[], Coroutine[Any, Any, dict]],
) -> StreamingResponse:
    """Run an existing verified chat handler, stream status while tools run, then stream the sanitized answer via SSE."""

    async def _event_gen() -> AsyncGenerator[str, None]:
        yield format_sse("status", {"text": "Thinking..."})
        task = asyncio.create_task(coro_factory())
        sent_tool_hint = False
        try:
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=1.6)
                if done:
                    break
                if not sent_tool_hint:
                    sent_tool_hint = True
                    yield format_sse("status", {"text": "Checking live workspace..."})
                else:
                    yield ": keepalive\n\n"

            try:
                result = await task
            except HTTPException as http_exc:
                yield format_sse(
                    "error",
                    {"status": http_exc.status_code, "detail": str(http_exc.detail or "Request could not be completed.")},
                )
                return
            except Exception as exc:
                print(f"[SSE Stream Chat Error] {type(exc).__name__}: {exc}")
                yield format_sse(
                    "error",
                    {"status": 500, "detail": "Something went wrong on our side while loading this request. Please try again."},
                )
                return

            if not isinstance(result, dict):
                yield format_sse("error", {"status": 500, "detail": "Unexpected response format."})
                return

            reply_txt = str(result.get("reply") or "")
            chunks = _iter_word_chunks(reply_txt)
            for chunk in chunks:
                yield format_sse("delta", {"delta": chunk})
                await asyncio.sleep(0.015)

            yield format_sse("done", result)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
