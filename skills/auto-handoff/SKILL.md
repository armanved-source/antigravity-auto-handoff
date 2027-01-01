---
name: auto-handoff
description: >-
  Cleanly hands off a long Antigravity conversation into a fresh pinned chat
  (defaulting to Orchestrator Neon) while unpinning and archiving the old one
  via the local ConversationService API. Trigger when the user asks for a
  handoff, or automatically on a `[context-handoff-guard]` Stop-hook signal
  at a clean stage boundary during autonomous/overnight runs.
---

# `auto-handoff` Skill

## Hard Stop-Gates (When Handoff Is Forbidden)

1. **Active background tasks or subagents** (running tests, builds, CI watchdogs, or live workers): wait for them to finish first. *(Remote detached jobs such as `nohup` training on a cloud GPU or VPS do NOT block handoff — simply record the session/PID/log path in the handoff file.)*
2. **Active `/swarm` with unmerged workers**: a swarm is bound to its coordinator conversation and does not migrate automatically. Land/merge worker branches and close every worker (`swarm kill`) before handing off.
3. **Mid-debug or broken half-edited state**: finish or cleanly checkpoint the current step first.
4. **Interactive turn waiting for user input**: do not hijack a conversation while the user is reading your answer. Append one short line noting the context size and suggesting `handoff` or `/compact`, then stop.
   - Exception: **autonomous / overnight tasks** (for example `/goal` with remaining stages ahead) — execute the handoff automatically on a clean stage boundary and pass `--continue-immediately`.

## Step-by-Step Procedure

1. **Write a concise handoff markdown file (`<= 40` lines, zero secrets or PII):**
   - Place it in `<workspace>/handoff/YYYY-MM-DD-HHMM-handoff.md` (keep outside git) or `<artifactDir>/scratch/handoff.md`.
   - Include only verified facts:
     - Goal and exact current state (commits/SHAs, branches, worktrees).
     - Decisions already approved by the user (so the next chat does not re-ask).
     - Exact **next step** and hard constraints.
     - Relevant artifact/report paths.

2. **Run the bundled CLI (resolve `auto_handoff.py` relative to this skill directory):**
   ```bash
   python3 "<path-to-this-skill>/auto_handoff.py" \
     --title "<Short clear title>" \
     --handoff-file "<absolute-path-to-handoff.md>" \
     --model "gemini-pro-orchestrator-neon" \
     --continue-immediately
   ```
   - Omit `--continue-immediately` (or pass `--next-prompt "..."`) when the new chat should wait for the user.
   - **Always pass an explicit model ID** (default `gemini-pro-orchestrator-neon`, explicit fallback `gemini-4-neon-high`). **NEVER** pass `"model": "pro"` or omit `model` in `CreateConversation` — due to an Antigravity bug, `"pro"` silently routes to `gemini-helium-tiered-xhigh` and sticks on Helium even after switching in the UI.
   - The CLI validates there are no leaked secrets, blocks forbidden aliases (`pro`/`flash`/`flash_lite`/empty), rejects child/subagent/`/btw` chats, creates the new chat in the same project, preserves `pinned`/`starred`/`conversationGroupId`/`tags`, and unpins + archives the old chat.

3. **Close the old conversation in one short message:**
   Include the clickable link returned by the CLI (`[Continue in new chat](conversation://<new-cid>)`), the handoff file path, and the resolved `model_used`.
