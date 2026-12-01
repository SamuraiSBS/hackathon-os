# Skills, plugins, and MCP tools

This repository works without external plugins or MCP connectors. `AGENTS.md` and the workflow documents are the durable project instructions; optional tools can speed up a task but never choose the product stack or replace a brief-based decision.

For a new computer, see [TOOLS-SETUP.md](TOOLS-SETUP.md) for optional, selective profile setup and verification.

## Included skills

Selected Superpowers skills are included under `.agents/skills/` and pinned to the source revision recorded in `THIRD-PARTY-NOTICES.md`. They cover brainstorming, planning, delegation, debugging, review, and verification. Follow the repository instructions when a skill's generic advice conflicts with the agreed hackathon scope. Update bundled skill files deliberately and retain their notices.

The included skill names are `using-superpowers`, `brainstorming`, `writing-plans`, `dispatching-parallel-agents`, `subagent-driven-development`, `systematic-debugging`, `receiving-code-review`, `requesting-code-review`, and `verification-before-completion`. They provide stage-specific workflows; use the ones that fit the current task and keep delegated tasks bounded by the rules in `docs/EXECUTION-AND-DELEGATION.md`.

The project also includes the portable `improve-project` skill and project-scoped Codex/OpenCode agent profiles. It works from `.agents/skills/`; only agent registration and fresh-session launch vary by runtime. See `docs/PROJECT-IMPROVEMENT-LOOP.md`.

## Optional external skill: Impeccable

`impeccable` is not bundled with this template. When the active runtime provides it, use it for UI design, critique, accessibility or responsive audits, and focused refinement; follow its own setup and the playbook for the requested work. Load its context once per session, preserve the accepted Hackathon OS brief, platform, direction, and scope, and inspect the rendered result when the target can run. Do not require installing it, or load it for backend-only work. If it is unavailable, the workflow remains complete using `AGENTS.md`, `docs/WORKFLOW.md`, `docs/PRODUCT-QUALITY.md`, and `docs/DESIGN-CATALOG.md`.

## Optional profile tools

Plugins and their authentication belong to each user's Codex profile. Check the active session before relying on a connector; setup commands and capabilities can change, so use each provider's current official installation instructions.

- **21st** is the preferred additional source for UI exploration and component discovery when available. It is selected for the owner's profile; other users of this reusable template are not required to install or authenticate it. Check the MCP and authentication in the current session. Choose the stack from the brief first; check source, license, dependencies and accessibility before reuse. If unavailable, use browser research and public registries. Never commit credentials or use paid features without explicit agreement.
- **shadcn MCP** can search the public registries listed in `components.json`. Those URLs are discovery sources and do not require a React, Tailwind, or shadcn application.
- **GitHub CLI** is optional. A user can create a project repository from the GitHub template page without installing it.
- Use browser automation only after a runnable project and a real user flow exist.

## Choosing an MCP

Prefer a built-in tool, a focused CLI, or a skill for a one-shot request. Add or enable an MCP when its session state, interactive workflow, or specialized view provides a concrete benefit. Keep the set small: MCP tool descriptions consume context even when a particular task does not need them.

Never put secrets in this repository. Do not create paid accounts, purchase components, or incur external service costs without an explicit decision for the current hackathon.

## Task-to-tool map

Use the smallest relevant set; no external tool replaces the brief, evidence, project decisions or a working end-to-end demo. Check tools in the current session, not just installation records. Use the existing workflow if an optional tool is unavailable.

For the owner's setup, Figma and Pencil are excluded from this workflow. References to them in the dated research review describe historical research, not a current recommendation or installation instruction.

| Task | Tools and boundaries |
| --- | --- |
| Research and concept | Web and primary sources; when available, `customer-research`, `competitor-profiling`, and `product-marketing` can structure the work. Label hypotheses and cite evidence. |
| Product and onboarding | Existing project profile and brief take priority; use `onboarding` or `product-marketing` only when useful. Do not require a duplicate marketing-context file. |
| Interface and design | `impeccable` for relevant UX and UI work; 21st and shadcn for discovery; verify actual interactions in the running product. Choose components only after stack and licensing checks. |
| Copy and pitch | `copywriting`, `copy-editing`, and `humanizer` when available. Preserve facts, the user's voice and accepted scope; do not treat stylistic changes as evidence. |
| Development and documentation | Repository instructions, official docs, Git and project tools first. Context7 may assist with library documentation if connected; verify version-specific claims against the source. |
| Quality and security | Targeted tests, review and browser checks; Playwright and axe where suitable. Automated accessibility checks do not replace manual inspection. Review sensitive features and integrations. |
| Demo and submission | Follow `DEMO-AND-SUBMISSION.md`; use presentation/document tools as needed. For video choose screen recording and editing or `remotion-best-practices` when a code-driven video is justified. |
| Launch and growth | Select pricing, launch, SEO or analytics tools only for a relevant task; untested metrics and assumptions are not verified outcomes. |

Marketing skills may suggest their own files or third-party services. Reuse existing product context, avoid mandatory duplicate artifacts and do not call paid services or send external messages without authorization. The 21st plugin and other services may require account setup, permissions or authentication; a configured MCP is not proof of a successful connection. Record observed checks and limitations.
