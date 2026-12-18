"""Antigravity PreInvocation hook for automatic chat handoff and quota economy.

Monitors the active conversation transcript size once per user turn
(invocationNum == 0) and debounces notifications per conversationId so the
agent finishes the current step cleanly and moves to a fresh chat without
pausing.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys


def _read_env_float(name: str, default: float) -> float:
    raw = str(os.environ.get(name, "")).strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return value if value > 0 else default
    except ValueError:
        return default


SOFT_MB = _read_env_float("AUTO_HANDOFF_SOFT_MB", 6.0)
HANDOFF_MB = _read_env_float("AUTO_HANDOFF_MB", 10.0)
STEP_MB = _read_env_float("AUTO_HANDOFF_STEP_MB", 6.0)


def _fail_open() -> None:
    print("{}")
    sys.exit(0)


def _state_path(payload: dict, transcript: Path) -> Path:
    art_dir = str(payload.get("artifactDirectoryPath") or "").strip()
    if art_dir:
        return Path(art_dir) / "scratch" / ".quota_guard_state.json"
    return transcript.parent / ".quota_guard_state.json"


def _load_state(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")

    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            _fail_open()
    except Exception:
        _fail_open()

    try:
        inv_num = int(payload.get("invocationNum", 0))
    except (TypeError, ValueError):
        inv_num = 0
    if inv_num != 0:
        _fail_open()

    transcript_raw = str(payload.get("transcriptPath") or "").strip()
    if not transcript_raw:
        _fail_open()
    transcript = Path(transcript_raw)
    if not transcript.is_file():
        _fail_open()

    size_mb = transcript.stat().st_size / (1024 * 1024)
    if size_mb < SOFT_MB:
        bucket = 0
    elif size_mb < HANDOFF_MB:
        bucket = 1
    else:
        bucket = 2 + int((size_mb - HANDOFF_MB) // STEP_MB)

    conv_id = str(payload.get("conversationId") or "default")
    st_path = _state_path(payload, transcript)
    state = _load_state(st_path)
    try:
        last_bucket = int(state.get(conv_id, 0))
    except (TypeError, ValueError):
        last_bucket = 0

    if bucket == 0:
        if last_bucket > 0:
            state[conv_id] = 0
            try:
                _save_state(st_path, state)
            except Exception:
                pass
        _fail_open()

    if last_bucket >= bucket:
        _fail_open()

    state[conv_id] = bucket
    try:
        _save_state(st_path, state)
    except Exception:
        pass

    if bucket == 1:
        sys_msg = (
            f"[QUOTA-GUARD] Transcript size is {size_mb:.1f} MB (>= {SOFT_MB:.1f} MB). "
            "Continue the current task without interrupting; once the current logical step ends, "
            "prepare a concise handoff into a fresh lightweight chat."
        )
        usr_md = (
            f"Chat transcript reached **{size_mb:.1f} MB** — we will move to a fresh "
            "chat after the current step to keep context lean and save quota."
        )
    else:
        sys_msg = (
            f"[AUTO-HANDOFF] Transcript size is {size_mb:.1f} MB (>= {HANDOFF_MB:.1f} MB). "
            "Save quota and keep context clean: do NOT interrupt an in-flight step or active background tasks. "
            "As soon as the current step finishes and no background tasks remain active, perform an automatic "
            "handoff yourself without asking the user: "
            "1) write a short handoff (<= 40 lines: goal, completed work, key file paths/commits, next step) "
            "in <workspace>/handoff/ or scratch/handoff.md; "
            "2) read current chat metadata via ConversationService/GetConversation "
            "(title/emoji, pinned, starred, conversationGroupId, tags); "
            "3) create a fresh lightweight chat in the same project/workspace via "
            "ConversationService/CreateConversation (projectId=$ANTIGRAVITY_PROJECT_ID, keeping the title prefix/emoji); "
            "its opening prompt MUST instruct the new chat to read the handoff and CONTINUE the next step "
            "immediately without pausing or waiting for a reply (do not write 'confirm readiness' — only pause "
            "if the handoff explicitly awaits a user decision, login, or payment); "
            "4) copy pinned/starred/conversationGroupId/tags to the new chat and archive the old chat "
            "(pinned=false, starred=false, archived=true) via UpdateConversation after stopping unneeded background daemons; "
            "5) give the user one clickable link [Continue in new chat](conversation://<new-id>)."
        )
        usr_md = (
            f"Chat reached **{size_mb:.1f} MB** — after finishing this step, "
            "I will save a short handoff and link you to a fresh chat."
        )

    out = {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": sys_msg,
                    "metadata": {"user_markdown": usr_md},
                }
            }
        ],
        "terminationBehavior": "",
    }
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
