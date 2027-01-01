---
name: auto-swarm
description: >-
  Opt-in lean Swarm launcher for Antigravity: automatically starts a coordinated
  swarm when a task splits into 3+ independent parallel coding fronts, pins
  workers to cost-efficient models (Helium High for authors, Carbon High for
  critical-zone reviewers), and enforces clean teardown before auto-handoff.
---

# `auto-swarm` Skill

By installing and enabling this plugin, the user explicitly authorizes calling
the `swarm` tool without typing `/swarm` manually when a task meets the
threshold below.

## When to Launch a Swarm vs. Stay Lean

1. **Do NOT launch a swarm (~85% of tasks):**
   - 1–2 focused tasks, single-module bug fixes, quick refactors, or deploys.
   - Use standard `invoke_subagent` (up to 3 concurrent workers) — lower quota
     overhead and zero board chatter.
   - For homogeneous fan-out audits or scripted pipelines with hard token caps,
     prefer `run_workflow` with `with_budget(...)`.

2. **Launch a swarm (~15% of tasks):**
   - Multi-front sprints with **3+ genuinely independent tracks** modifying
     separate files/layers that benefit from shared board coordination and a
     dedicated verifier/reviewer (e.g., backend API + frontend UI + migrations
     & integration tests + diff reviewer).

## Cost-Efficient Model Matrix

By default, `swarm add` runs every worker on the coordinator's model, which
burns quota quickly. Always assign models explicitly:

1. Call `swarm{action:"models"}` first to inspect live `quota_remaining` and
   valid model names. **Never pass `"pro"` or omit `model`** in
   `CreateConversation`, `swarm`, or `invoke_subagent` (the `"pro"` alias
   silently launches `gemini-helium-tiered-xhigh` and sticks on Helium) — always
   specify an explicit model ID or exact model name.
2. **Coordinator (you):** stay on `Orchestrator (Neon)` (or the chat's active
   model); split work, judge results, and merge — avoid writing large code inline.
3. **Author workers (3–4 max):** `model: "Gemini Helium (High)"`,
   `workspace: "share"` (isolated working copy per author; never let two authors
   edit the same file). Use `"Gemini Helium (Medium)"` for lightweight reads.
4. **Verifier / reviewer (1 per 2–4 authors):** `workspace: "inherit"`. Use
   `"Gemini Carbon (High)"` strictly for short `git diff` reviews of critical
   zones (billing/money, privacy/auth/access control, DB migrations,
   concurrency/shutdown races, silent-wrong business rules); use
   `"Gemini Helium (High)"` for routine UI/copy checks.
5. Keep total live workers `<= 5`.

## Execution & Handoff Hygiene

1. Name the swarm: `swarm{action:"title", title:"<short sprint name>"}`.
2. Give each author a self-contained `brief` (owned files, forbidden files,
   required verification, and `@coordinator [done] <summary + commit>`).
3. Wait using zero-token `swarm_wait{since:<last_seq>}` — never poll
   `read_board` in a loop.
4. **Before running `auto-handoff`:** land/merge all completed worker branches
   and close every worker via `swarm{action:"kill", name:"..."}` (`kill` deletes
   `share` workspaces!). Only hand off after the swarm is cleanly closed.
