# Handling a Report That Isn't DONE

Part of superpowers:subagent-driven-development.

**DONE_WITH_CONCERNS:** The implementer completed the work but flagged doubts. Read the concerns before proceeding. If the concerns are about correctness or scope, address them before review. If they're observations (e.g., "this file is getting large"), note them and proceed to review.

**NEEDS_CONTEXT:** The implementer needs information that wasn't provided. Provide the missing context and re-dispatch.

**BLOCKED:** The implementer cannot complete the task. Assess the blocker:
1. If it's a context problem, provide the missing context and re-dispatch with the same allowed model/effort.
2. If the task requires more reasoning, move up the allowed ladder: Terra medium → Terra high → Luna max. Record and show the changed assignment before dispatch.
3. If the task is too large, break it into smaller pieces
4. If the plan itself is wrong, rule on the correction, ledger it, and re-dispatch with the ruling carried in the dispatch

If Luna max has already been used, do not select an unapproved model. Sharpen
the brief and use a fresh Luna max context only when that addresses a concrete
context failure; otherwise report the blocker and ask the user to revise scope.

**Never** ignore an escalation or force the same model to retry without changes. If the implementer said it's stuck, something needs to change.
