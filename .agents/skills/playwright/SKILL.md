---
name: playwright
description: Use for BankAI real browser acceptance and UI debugging with the locked Python Playwright package and local Chromium on Windows.
---

# Browser verification with Playwright

This is the Windows project adaptation of the OpenAI Playwright skill. Use the repository’s existing Python Playwright and installed Chrome or Edge via `sync_playwright()` and Chromium’s `channel` option. Start the actual Streamlit app bound to loopback on an isolated project copy with verified SQLite snapshots, no .env and external dispatch disabled. Keep the browser sandbox enabled and use an ephemeral profile. Block requests and WebSockets to external destinations. Use locators grounded in the current DOM and accessibility roles, reacquiring them after reruns.

Check real user interactions and visible outcomes, including relevant navigation, filters, localization, source downloads and free Analyze actions. Inspect console/page errors, check the actual downloaded bytes when source identity matters and verify paid receipt journals remain unchanged. Keep screenshots and logs within the ignored local evidence directory. Stop the app and browser afterward. Keep paid routes within the authorization scope in AGENTS.md. The installed Windows workflow uses Python and the existing browser dependency. The upstream Bash/npm wrapper and its CLI-specific references are retained in the local review archive.
