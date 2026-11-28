---
name: unslop
description: Use with Playwright and bankai-quality-gate for BankAI UI and UX evaluation or polish once the core workflow is usable. Review actual screens, evidence readability, visual hierarchy, and accessibility within the existing design.
license: CC-BY-4.0
---

# Unslop for BankAI

Based on Unslop by Damir Sokolovsky (@heydamir), CC BY 4.0. See the installed license and the pinned provenance in docs/CODEX_SKILLS_LOCK.md. This project adapts the visual audit to Streamlit and the existing navy sidebar, light content and English/Traditional Chinese layouts.

Use this skill when UI polish is in scope. First reproduce the actual workflow on an isolated local copy with the project's Playwright skill. Capture the settled screen and identify where the user has trouble finding the next action, understanding status, or tracing a result back to its source. Baseline and compare the affected viewport, language, keyboard focus and error or empty state.

Review spacing and alignment, semantic color and contrast, icons, copy, typography, layout, details, visuals and motion. Use [signs](references/signs.md) to spot recurring problems and [tokens](references/tokens.md) as a reference when the project has no corresponding token. The [RTL reference](references/rtl.md) applies to right-to-left locales. Keep visual emphasis on analysis status, charts or source evidence that carries real information. Favor a small change that improves a measured user task, then repeat the workflow with Playwright and check it against bankai-quality-gate.

The review uses local screens and artifacts. The upstream browser snapshot, story/video, external assets, and image generation workflows are outside the installed adaptation. Publish or transfer data only under the project's explicit authorization rules.
