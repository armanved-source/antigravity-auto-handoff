"""Zero-dependency CLI to hand off a long Antigravity conversation into a fresh chat.

Uses the local Antigravity ConversationService HTTP+JSON API:
- Rejects child/subagent and `/btw` side conversations.
- Scans the handoff markdown file for common API keys/private keys before creating a chat.
- Creates a new conversation in the same project using an explicit model ID
  (defaulting to `gemini-pro-orchestrator-neon` with explicit fallback to `gemini-4-neon-high`;
  never passes `"pro"` or omits `model`, which triggers the `gemini-helium-tiered-xhigh` bug).
- Preserves pin/star/group/tags metadata on the new chat and unpins + archives the old chat.
- Supports `--inspect` and `--dry-run`.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request

DEFAULT_MODEL = "gemini-pro-orchestrator-neon"
MODEL_FALLBACKS = ("gemini-4-neon-high",)
FORBIDDEN_MODEL_ALIASES = frozenset({"", "pro", "flash", "flash_lite"})
EXPLICIT_MODEL_HINT = (
    "gemini-pro-orchestrator-neon, gemini-4-neon-high, gemini-4-neon-xhigh, "
    "gemini-4-carbon-high, gemini-helium-high, gemini-helium-medium, gemini-helium-xhigh"
)
TAIL_BYTES = 262_144


def validate_explicit_model(model: str) -> str:
    cleaned = model.strip()
    if cleaned.lower() in FORBIDDEN_MODEL_ALIASES:
        raise ValueError(
            f"Refusing model={model!r} in CreateConversation: tier alias 'pro' (or omitted model) "
            f"silently routes to gemini-helium-tiered-xhigh and sticks on Helium. "
            f"Pass an explicit model ID instead (e.g. {EXPLICIT_MODEL_HINT})."
        )
    return cleaned

SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"\b[A-Z0-9_]{2,}(?:API_KEY|SECRET_KEY|ACCESS_TOKEN|BOT_TOKEN|PRIVATE_KEY|PASSWORD)\s*[:=]\s*['\"]?[^\s'\"<>]{8,}"
    ),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
)


def api_call(method: str, payload: dict) -> dict:
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not csrf:
        raise RuntimeError("ANTIGRAVITY_LS_ADDRESS or ANTIGRAVITY_CSRF_TOKEN is not set")
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/{method}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def latest_context_tokens(transcript_path: pathlib.Path) -> tuple[int, str]:
    """Read tail of transcript.jsonl and return (input+cache tokens, model)."""
    if not transcript_path.is_file():
        return 0, ""
    size = transcript_path.stat().st_size
    with transcript_path.open("rb") as fh:
        if size > TAIL_BYTES:
            fh.seek(size - TAIL_BYTES)
            fh.readline()
        chunk = fh.read().decode("utf-8", errors="replace")
    last_tokens = 0
    last_model = ""
    for line in chunk.splitlines():
        if '"PLANNER_RESPONSE"' not in line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if row.get("type") == "PLANNER_RESPONSE":
            total = int(row.get("input_tokens") or 0) + int(row.get("cache_read_tokens") or 0)
            if total > 0:
                last_tokens = total
                last_model = str(row.get("model") or "")
    return last_tokens, last_model


def check_handoff_no_secrets(path: pathlib.Path) -> None:
    text = path.read_text(encoding="utf-8")
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            raise RuntimeError(f"Secret guard blocked handoff: suspicious secret/key found in {path}")


def build_initial_prompt(
    handoff_file: pathlib.Path,
    next_prompt: str,
    prev_cid: str,
    *,
    continue_immediately: bool = False,
) -> str:
    parts = [
        f"This is an automatic handoff from conversation `{prev_cid}` to keep context lean and save quota.",
        f"First, read the handoff file at `{handoff_file}` and verify current workspace state if needed (`git status` / `git log -n 3`).",
    ]
    if next_prompt.strip():
        parts.append(f"Next step:\n{next_prompt.strip()}")
    elif continue_immediately:
        parts.append(
            "Continue executing the next step from the handoff immediately without pausing or asking for confirmation "
            "(stop only if the handoff explicitly waits for user input, sign-in, or payment)."
        )
    else:
        parts.append("Confirm in 2-3 short lines that the context is loaded and state the immediate next step.")
    return "\n\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="Hand off a long Antigravity conversation into a fresh pinned chat and archive the old one."
    )
    parser.add_argument("--from-cid", default=os.environ.get("ANTIGRAVITY_CONVERSATION_ID", ""), help="Source conversation ID")
    parser.add_argument("--project-id", default=os.environ.get("ANTIGRAVITY_PROJECT_ID", ""), help="Target project ID")
    parser.add_argument("--title", default="", help="Title for the new conversation")
    parser.add_argument("--handoff-file", default="", help="Path to the handoff markdown file")
    parser.add_argument("--next-prompt", default="", help="Explicit next-step instruction for the new conversation")
    parser.add_argument(
        "--continue-immediately",
        action="store_true",
        help="Instruct the new chat to execute the next step right away without waiting for a reply",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("AUTO_HANDOFF_MODEL", DEFAULT_MODEL),
        help=f"Explicit model ID for the new chat (default: {DEFAULT_MODEL}; aliases like 'pro' are rejected)",
    )
    parser.add_argument("--no-pin", action="store_true", help="Do not pin the new conversation")
    parser.add_argument("--no-unpin-old", action="store_true", help="Do not unpin the old conversation")
    parser.add_argument("--no-archive-old", action="store_true", help="Do not archive the old conversation")
    parser.add_argument("--inspect", action="store_true", help="Inspect current context tokens and conversation metadata")
    parser.add_argument("--dry-run", action="store_true", help="Validate everything and print the plan without mutating")
    args = parser.parse_args(argv)

    cid = args.from_cid.strip()
    if not cid:
        print(json.dumps({"ok": False, "error": "Missing conversationId (--from-cid / ANTIGRAVITY_CONVERSATION_ID)"}))
        return 2

    brain_dir = pathlib.Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR", str(pathlib.Path.home() / ".gemini" / "antigravity" / "brain")))
    transcript = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
    ctx_tokens, last_model = latest_context_tokens(transcript)

    try:
        conv_info = api_call("GetConversation", {"conversationId": cid})
    except urllib.error.HTTPError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"GetConversation HTTP {exc.code} (likely a /btw side chat or subagent)",
                    "cid": cid,
                    "ctx_tokens": ctx_tokens,
                },
                ensure_ascii=False,
            )
        )
        return 3

    meta = conv_info.get("metadata") or {}
    ann = conv_info.get("annotations") or {}
    if meta.get("parentConversationId"):
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "Handoff is not allowed from a child/subagent conversation",
                    "parent": meta["parentConversationId"],
                },
                ensure_ascii=False,
            )
        )
        return 4

    project_id = args.project_id.strip() or str(meta.get("projectId") or "")
    old_title = str(ann.get("title") or (conv_info.get("state") or {}).get("summary") or "Session").strip()
    new_title = args.title.strip() or f"{old_title} (cont.)"

    if args.inspect:
        print(
            json.dumps(
                {
                    "ok": True,
                    "cid": cid,
                    "projectId": project_id,
                    "title": old_title,
                    "pinned": bool(ann.get("pinned")),
                    "starred": bool(ann.get("starred")),
                    "archived": bool(ann.get("archived")),
                    "conversationGroupId": ann.get("conversationGroupId") or "",
                    "tags": ann.get("tags") or meta.get("tags") or [],
                    "ctx_tokens": ctx_tokens,
                    "last_model": last_model,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if not args.handoff_file:
        print(json.dumps({"ok": False, "error": "Missing --handoff-file"}))
        return 2
    handoff_path = pathlib.Path(args.handoff_file).resolve()
    if not handoff_path.is_file():
        print(json.dumps({"ok": False, "error": f"Handoff file not found: {handoff_path}"}))
        return 2
    check_handoff_no_secrets(handoff_path)

    try:
        explicit_model = validate_explicit_model(args.model)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2

    existing_tags = list(dict.fromkeys([*(ann.get("tags") or []), *(meta.get("tags") or []), "auto-handoff"]))
    prompt_text = build_initial_prompt(
        handoff_path,
        args.next_prompt,
        cid,
        continue_immediately=args.continue_immediately,
    )
    create_payload: dict = {
        "title": new_title,
        "model": explicit_model,
        "tags": existing_tags,
        "prompt": [{"text": prompt_text}],
    }
    if project_id:
        create_payload["projectId"] = project_id

    new_annotations: dict = {"title": new_title}
    if not args.no_pin:
        new_annotations["pinned"] = True
    if ann.get("starred"):
        new_annotations["starred"] = True
    if ann.get("conversationGroupId"):
        new_annotations["conversationGroupId"] = ann["conversationGroupId"]
    if existing_tags:
        new_annotations["tags"] = existing_tags

    old_patch: dict = {}
    if not args.no_unpin_old:
        old_patch["pinned"] = False
        if ann.get("starred"):
            old_patch["starred"] = False
    if not args.no_archive_old:
        old_patch["archived"] = True

    if args.dry_run:
        print(
            json.dumps(
                {
                    "ok": True,
                    "dry_run": True,
                    "from_cid": cid,
                    "ctx_tokens": ctx_tokens,
                    "create_payload": create_payload,
                    "new_annotations": new_annotations,
                    "old_patch": old_patch,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    model_used = explicit_model
    fallbacks = [m for m in MODEL_FALLBACKS if m != explicit_model]
    while True:
        try:
            created = api_call("CreateConversation", create_payload)
            break
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 422) and fallbacks:
                model_used = fallbacks.pop(0)
                create_payload["model"] = model_used
            else:
                raise

    new_conv = created.get("conversation") or created
    new_cid = str(new_conv.get("id") or "")
    if not new_cid:
        raise RuntimeError(f"CreateConversation did not return an id: {created}")

    if new_annotations:
        api_call("UpdateConversation", {"conversationId": new_cid, "annotations": new_annotations})
    if old_patch:
        api_call("UpdateConversation", {"conversationId": cid, "annotations": old_patch})

    print(
        json.dumps(
            {
                "ok": True,
                "old_cid": cid,
                "new_cid": new_cid,
                "link": f"[Continue in new chat](conversation://{new_cid})",
                "new_title": new_title,
                "model_used": model_used,
                "new_annotations": new_annotations,
                "old_updated": old_patch,
                "handoff_file": str(handoff_path),
                "old_ctx_tokens": ctx_tokens,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
