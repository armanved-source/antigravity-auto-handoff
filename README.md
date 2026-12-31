# antigravity-auto-handoff

**Zero-dependency Antigravity plugin** that stops long conversations from burning through your quota by rotating heavy chats into fresh, pinned **Orchestrator (Neon)** conversations cleanly and safely.

## What's new in v2.0

- **Token-aware `Stop` hook (`hooks/context_handoff_guard.py`):** reads actual `input_tokens + cache_read_tokens` from the tail of `transcript.jsonl` (O(1) tail read) instead of guessing by file megabytes.
- **Strict safety gates (100% fail-open):** fires **only** when `terminationReason == "NO_TOOL_CALL"`, `fullyIdle == true`, `continuationActive == false`, and the conversation is a top-level non-archived chat (never interrupts running background tasks, subagents, or `/btw` side chats).
- **Zero-dependency handoff CLI (`skills/auto-handoff/auto_handoff.py`):**
  - Creates a fresh chat in the same project defaulting to **`gemini-pro-orchestrator-neon`** (`Orchestrator (Neon)`), with automatic fallback `gemini-pro-orchestrator` -> `pro`.
  - Preserves `pinned`, `starred`, `conversationGroupId`, and `tags` on the new chat, then unpins and archives the old one.
  - Scans the handoff file for leaked API keys / private keys before creating a conversation.
  - Supports `--inspect`, `--dry-run`, and `--continue-immediately` for overnight/autonomous runs.
- **Swarm safety + opt-in `auto-swarm` skill:**
  - `context_handoff_guard.py` detects `/swarm` usage and warns the agent not to hand off before merging branches and running `swarm kill`.
  - `skills/auto-swarm/SKILL.md` provides a lean cost-aware model matrix (`Gemini Helium (High)` for authors, `Gemini Carbon (High)` for critical-zone diff reviewers) for 3+ parallel coding fronts.

## Architecture

```text
Long Antigravity chat (>= 180K tokens, fullyIdle=true)
        │
        ▼
Stop hook: hooks/context_handoff_guard.py (0 tokens, fail-open, debounced)
        │  returns {"decision": "continue", "reason": "..."}
        ▼
Agent writes secret-free handoff.md (<= 40 lines)
        │
        ▼
CLI: skills/auto-handoff/auto_handoff.py
  ├── Secret scanner (blocks keys/tokens/PEM)
  ├── GetConversation (rejects /btw & subagents, reads pin/star/group/tags)
  ├── CreateConversation (model: gemini-pro-orchestrator-neon -> fallback)
  └── UpdateConversation (pin new + copy metadata; unpin & archive old)
        │
        ▼
Fresh pinned Orchestrator (Neon) chat continues with clean context
```

## Install

### macOS / Linux

```bash
git clone https://github.com/armanved-source/antigravity-auto-handoff ~/.gemini/config/plugins/auto-handoff
```

### Windows (PowerShell)

```powershell
git clone https://github.com/armanved-source/antigravity-auto-handoff "$env:USERPROFILE\.gemini\config\plugins\auto-handoff"
```

> **Windows note:** If `python3` triggers the Microsoft Store stub on your machine, either disable the App Execution Alias for `python3.exe` in Windows Settings or change `"python3 -B hooks/context_handoff_guard.py"` in `hooks.json` to `"python -B hooks/context_handoff_guard.py"`.

Then open **Customizations -> Plugins** in Antigravity and confirm **Auto-Handoff & Quota Guard** (`auto-handoff`) is enabled (refresh/restart the desktop app if the new directory does not appear immediately).

## Usage

- **Automatic (autonomous / overnight `/goal` runs):** once context crosses `180K` tokens at a clean idle boundary, the `Stop` hook triggers the handoff automatically.
- **Manual:** simply type `handoff` in any top-level chat, or inspect your current token count directly:
  ```bash
  python3 skills/auto-handoff/auto_handoff.py --inspect
  ```
- **Dry-run:**
  ```bash
  python3 skills/auto-handoff/auto_handoff.py --dry-run --handoff-file ./handoff.md
  ```

## Configuration (optional env vars)

| Variable | Default | Description |
|---|---:|---|
| `AUTO_HANDOFF_THRESHOLD_TOKENS` | `180000` | Context token threshold (`input_tokens + cache_read_tokens`) |
| `AUTO_HANDOFF_STEP_TOKENS` | `100000` | Debounce step before re-triggering if you stay in the same chat |
| `AUTO_HANDOFF_MODEL` | `gemini-pro-orchestrator-neon` | Default model ID/alias for newly created handoff chats |

## Development & Tests

Requires Python 3.10+ (standard library only, zero external dependencies).

```bash
python -m unittest discover -s tests -v
```

Pull requests and improvements are welcome!

## License

MIT
