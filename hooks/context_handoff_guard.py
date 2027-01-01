"""Antigravity Stop hook: token-aware context guard for automatic chat handoff.

Contract (Antigravity Stop hook):
- Reads a camelCase JSON payload on stdin.
- Emits `{}` (do nothing) or `{"decision": "continue", "reason": "..."}` on stdout.
- Strictly fail-open: catches all errors and prints `{}` with exit code 0.

Triggers ONLY when ALL safety gates pass:
1. `terminationReason == "NO_TOOL_CALL"` (clean turn end, not error/cancel).
2. `fullyIdle is True` (no active background tasks or running subagents).
3. `continuationActive is False` (prevents recursive Stop-hook loops).
4. Latest `PLANNER_RESPONSE` context (`input_tokens + cache_read_tokens`) >= threshold.
5. Conversation is a top-level, non-archived chat (never fires in subagents or `/btw`).
6. Debounced per `(conversationId, bucket)` so it fires at most once per step interval.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import urllib.request


def _read_env_int(name: str, default: int) -> int:
    raw = str(os.environ.get(name, "")).strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


DEFAULT_THRESHOLD = _read_env_int(
    "AUTO_HANDOFF_THRESHOLD_TOKENS",
    _read_env_int("AGY_HANDOFF_THRESHOLD_TOKENS", 180_000),
)
DEFAULT_STEP = _read_env_int("AUTO_HANDOFF_STEP_TOKENS", 100_000)
TAIL_BYTES = 262_144


def read_latest_context(transcript_path: pathlib.Path) -> tuple[int, bool]:
    """Read tail of transcript.jsonl and return (context_tokens, saw_swarm_add)."""
    if not transcript_path.is_file():
        return 0, False
    size = transcript_path.stat().st_size
    with transcript_path.open("rb") as fh:
        if size > TAIL_BYTES:
            fh.seek(size - TAIL_BYTES)
            fh.readline()
        chunk = fh.read().decode("utf-8", errors="replace")

    last_ctx = 0
    saw_swarm = False
    for line in chunk.splitlines():
        compact = line.replace(" ", "")
        if '"swarm"' in compact and '"action":"add"' in compact:
            saw_swarm = True
        if '"PLANNER_RESPONSE"' not in line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if row.get("type") == "PLANNER_RESPONSE":
            total = int(row.get("input_tokens") or 0) + int(row.get("cache_read_tokens") or 0)
            if total > 0:
                last_ctx = total
    return last_ctx, saw_swarm


def is_top_level_conversation(cid: str) -> bool:
    """Verify via local ConversationService that `cid` is a top-level active chat."""
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not csrf or not cid:
        return False
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/GetConversation",
        data=json.dumps({"conversationId": cid}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=2) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    meta = data.get("metadata") or {}
    ann = data.get("annotations") or {}
    if meta.get("parentConversationId"):
        return False
    if ann.get("archived"):
        return False
    return True


def _state_file(payload: dict, transcript_path: pathlib.Path) -> pathlib.Path:
    art_dir = str(payload.get("artifactDirectoryPath") or "").strip()
    if art_dir:
        return pathlib.Path(art_dir) / "scratch" / ".context_handoff_guard.json"
    return transcript_path.parent / ".context_handoff_guard.json"


def _load_state(path: pathlib.Path) -> dict:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _save_state(path: pathlib.Path, state: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def evaluate(
    payload: dict,
    *,
    threshold: int = DEFAULT_THRESHOLD,
    step: int = DEFAULT_STEP,
) -> dict:
    if not isinstance(payload, dict):
        return {}
    if payload.get("terminationReason") != "NO_TOOL_CALL":
        return {}
    if payload.get("fullyIdle") is not True:
        return {}
    if payload.get("continuationActive") is True:
        return {}

    cid = str(payload.get("conversationId") or "").strip()
    tp_raw = str(payload.get("transcriptPath") or "").strip()
    if not cid or not tp_raw:
        return {}

    tp = pathlib.Path(tp_raw)
    ctx_tokens, saw_swarm = read_latest_context(tp)
    if ctx_tokens < threshold:
        return {}

    if not is_top_level_conversation(cid):
        return {}

    bucket = (ctx_tokens - threshold) // step + 1
    st_path = _state_file(payload, tp)
    state = _load_state(st_path)
    try:
        prev_bucket = int(state.get(cid, 0))
    except (TypeError, ValueError):
        prev_bucket = 0
    if prev_bucket >= bucket:
        return {}
    state[cid] = bucket
    _save_state(st_path, state)

    ctx_k = ctx_tokens // 1000
    thresh_k = threshold // 1000
    swarm_note = (
        " WARNING: /swarm was detected in this chat — do NOT hand off until all worker "
        "branches are landed/merged and every worker is closed (`swarm kill`)."
        if saw_swarm
        else ""
    )
    reason = (
        f"[context-handoff-guard] Context reached ~{ctx_k}K tokens (threshold {thresh_k}K) "
        f"with no active background tasks.{swarm_note} "
        "Assess the current state honestly: "
        "(1) If you are in an autonomous/overnight multi-stage task on a clean stage boundary "
        "with remaining work ahead, read the `auto-handoff` skill and execute a clean handoff "
        "(write a secret-free handoff file -> run `auto_handoff.py` with an explicit model ID, "
        "never 'pro' or omitted model, to create & pin a fresh chat "
        "and archive this one -> post the clickable link). "
        "(2) If you are waiting for user input/approval (or an active /swarm or mid-debug step is open), "
        "do NOT hand off automatically; append one short line noting the ~"
        f"{ctx_k}K context and suggest typing `handoff` or `/compact`, then stop."
    )
    return {"decision": "continue", "reason": reason}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        result = evaluate(payload)
    except Exception:
        result = {}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
