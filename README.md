# antigravity-auto-handoff

A tiny Antigravity plugin (~100 lines of Python + 1 rule) that stops long chats from burning through your quota.

## How it works

1. A lightweight `PreInvocation` hook (`0` tokens) checks `transcript.jsonl` size once per turn:
   - **>= 6 MB (`[QUOTA-GUARD]`):** reminds the agent to prepare a clean handoff after the current logical step.
   - **>= 10 MB (`[AUTO-HANDOFF]`):** once no step or background task is active, tells the agent to:
     1. Save a concise handoff (`<= 40` lines: goal, done, file paths/commits, next step).
     2. Create a fresh chat in the same project/group via the local Antigravity `ConversationService` API (keeping title/tags/pin).
     3. Archive the old chat and give you a clickable link to the new one.
     4. Instruct the new chat to read the handoff and **continue immediately without pausing**.

## Install

### macOS / Linux

```bash
git clone https://github.com/armanved-source/antigravity-auto-handoff ~/.gemini/config/plugins/auto-handoff
```

### Windows (PowerShell)

```powershell
git clone https://github.com/armanved-source/antigravity-auto-handoff "$env:USERPROFILE\.gemini\config\plugins\auto-handoff"
```

> **Windows note:** If `python3` opens the Microsoft Store alias on your system, change `"python3 -B hooks/quota_guard.py"` in `hooks.json` to `"python -B hooks/quota_guard.py"`.

Then open **Customizations -> Plugins** in Antigravity and enable **auto-handoff** (restart the app if it doesn't show up right away).

## Configuration (optional env vars)

| Variable | Default | Description |
|---|---:|---|
| `AUTO_HANDOFF_SOFT_MB` | `6` | Soft warning threshold in MB |
| `AUTO_HANDOFF_MB` | `10` | Auto-handoff threshold in MB |
| `AUTO_HANDOFF_STEP_MB` | `6` | Repeat interval above `AUTO_HANDOFF_MB` |

Requires Python 3.9+ (stdlib only, no dependencies). MIT License.
