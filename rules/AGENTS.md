# Auto-Handoff & Quota Hygiene Rules

- **Respect `[context-handoff-guard]` Stop-hook signals:** never interrupt active background tasks, running subagents, or unclosed `/swarm` workers.
- **On clean stage boundaries (`>= 180K` tokens) or user `handoff` command:** follow the `auto-handoff` skill to write a concise secret-free handoff file (`<= 40` lines), run `auto_handoff.py` (`gemini-pro-orchestrator-neon` by default), pin the new chat, archive the old one, and post one clickable `[Continue in new chat](conversation://<new-id>)` link.
- **Explicit model IDs only (strict):** NEVER pass `"model": "pro"` or omit `model` in `CreateConversation` (or in `invoke_subagent` / `swarm`) — due to an Antigravity bug, `"pro"` silently launches `gemini-helium-tiered-xhigh` and sticks on Helium even after switching in the UI. Always pass an explicit model ID (`gemini-pro-orchestrator-neon`, `gemini-4-neon-high`, `gemini-4-carbon-high`, `gemini-helium-high`, etc.).
- **No LLM polling loops:** never poll `manage_task status`, `manage_subagents list`, or `read_board` in a loop — wait passively, use `swarm_wait`, or rely on a zero-token watchdog.
- **Remote detached jobs:** run multi-hour remote jobs (e.g., cloud GPU training) detached (`nohup`) without a blocking local watchdog so chat handoffs remain unblocked; record session/PID/log paths in the handoff file.
- **Lean parallel scaling:** use `invoke_subagent` for 1–2 tasks; use the `auto-swarm` skill when a sprint splits into 3+ independent parallel fronts, and always merge + `swarm kill` before handoff.
- **Resuming from a handoff:** when a fresh chat starts from a handoff with `--continue-immediately`, read the handoff file first and execute the next step without unnecessary pauses.
