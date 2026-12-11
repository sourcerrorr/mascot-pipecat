---
name: feedback-no-edits
description: User wants to make all code edits by hand — only describe what to change, never use Edit/Write on project files
metadata:
  type: feedback
---

Never edit project files directly. Describe the changes (what to change, where, what the new code should look like) and let the user make the edits themselves.

**Why:** User explicitly asked for this — they want to understand and control every change.
**How to apply:** When suggesting code changes, show the code snippets but do not use the Edit or Write tools on project source files. Reverting with git checkout is acceptable if an accidental edit was made.
