# Auto-Handoff Rules

- Watch `[QUOTA-GUARD]` and `[AUTO-HANDOFF]` hook messages. Never interrupt an in-flight tool step or active background tasks when a threshold fires.
- Once the current logical step finishes on `[AUTO-HANDOFF]`, write a concise handoff (`<= 40` lines: goal, done, key file paths/commits, next step), create a fresh chat in the same workspace/group via the Antigravity Conversations API (`GetConversation` -> `CreateConversation` -> `UpdateConversation`), archive the old chat (`pinned=false, starred=false, archived=true`), and post one clickable `[Continue in new chat](conversation://<new-id>)` link.
- The opening prompt of the new chat must instruct the agent to read the handoff and start executing the next step immediately without pausing or asking to confirm readiness (pause only if the handoff explicitly waits for user input, sign-in, or payment).
- When opening a chat created from a handoff, read the handoff file right away and execute the next step without stopping.
