# BankAI scoped skills lock

Development resumed on 2026-11-27. The local app-server rediscovery found all 12 repo-scoped skills enabled, including the required Unslop adaptation. Prompt preview loaded the resumed instructions. The original 11-skill discovery below records the earlier takeover.

Reviewed and installed on 2026-11-27 in the project’s `.agents/skills/` directory. Codex app-server `skills/list` with cache reload returned all 11 as enabled with repo scope and no project errors. `codex debug prompt-input` separately loaded root `AGENTS.md` including the pause instruction. Both checks were local. The active chat can keep its original skill catalog, while a fresh project session can load the installed skills.

The [Codex skills guide](https://developers.openai.com/codex/skills) and [AGENTS.md guide](https://developers.openai.com/codex/guides/agents-md) document repository discovery. The [pinned OpenAI check-skills review method](https://github.com/openai/codex-security/blob/256cddf5eb503a8e34b991c86265ec85776a9b07/plugins/codex-security/skills/check-skills/SKILL.md) was applied statically to the selected archives, their instructions, metadata, local references and helper entry points. Each install retains its source license. The installed skill bodies contain instructions and reference material. No upstream executable helpers or setup hooks were installed.

| Skill | Upstream and pinned commit | Scoped decision |
| --- | --- | --- |
| `grill-me` | [`skills/productivity/grill-me`](https://github.com/mattpocock/skills/tree/6f7f7831a625f040a8e06a0e7954826b87ce775a/skills/productivity/grill-me) `6f7f7831a625f040a8e06a0e7954826b87ce775a` | Explicit non-code decision review. Load grilling by project path. |
| `grilling` | [`skills/productivity/grilling`](https://github.com/mattpocock/skills/tree/6f7f7831a625f040a8e06a0e7954826b87ce775a/skills/productivity/grilling) `6f7f7831a625f040a8e06a0e7954826b87ce775a` | Use the decision-tree frontier. Resolve facts directly and ask only material questions. |
| `grill-with-docs` | [`skills/engineering/grill-with-docs`](https://github.com/mattpocock/skills/tree/6f7f7831a625f040a8e06a0e7954826b87ce775a/skills/engineering/grill-with-docs) `6f7f7831a625f040a8e06a0e7954826b87ce775a` | Load grilling and domain-modeling by project path. Record settled decisions in existing docs. |
| `domain-modeling` | [`skills/engineering/domain-modeling`](https://github.com/mattpocock/skills/tree/6f7f7831a625f040a8e06a0e7954826b87ce775a/skills/engineering/domain-modeling) `6f7f7831a625f040a8e06a0e7954826b87ce775a` | Use current BankAI terminology and decision records. Both upstream format templates included. |
| `tdd` | [`skills/engineering/tdd`](https://github.com/mattpocock/skills/tree/6f7f7831a625f040a8e06a0e7954826b87ce775a/skills/engineering/tdd) `6f7f7831a625f040a8e06a0e7954826b87ce775a` | Use the pre-agreed public seams. Includes tests and mocking references. Routes interface choices to codebase-design. |
| `diagnosing-bugs` | [`skills/engineering/diagnosing-bugs`](https://github.com/mattpocock/skills/tree/6f7f7831a625f040a8e06a0e7954826b87ce775a/skills/engineering/diagnosing-bugs) `6f7f7831a625f040a8e06a0e7954826b87ce775a` | Use local replay and reproduction. Upstream interactive Bash template stays archived. |
| `codebase-design` | [`skills/engineering/codebase-design`](https://github.com/mattpocock/skills/tree/6f7f7831a625f040a8e06a0e7954826b87ce775a/skills/engineering/codebase-design) `6f7f7831a625f040a8e06a0e7954826b87ce775a` | Use a separate local review pass by default. Removed the mandatory delegation worksheet. |
| `verification-before-completion` | [`skills/verification-before-completion`](https://github.com/obra/superpowers/tree/22f0b463e7a5e579904dd6211a520321035526f7/skills/verification-before-completion) `22f0b463e7a5e579904dd6211a520321035526f7` | Use fresh command and real user-flow evidence with the project authorization rules. |
| `playwright` | [`skills/.curated/playwright`](https://github.com/openai/skills/tree/49f948faa9258a0c61caceaf225e179651397431/skills/.curated/playwright) `49f948faa9258a0c61caceaf225e179651397431` | Windows adaptation exercised with locked Python Playwright and installed Chrome on loopback. Original npm/Bash workflow stays in the review archive. |
| `security-best-practices` | [`skills/.curated/security-best-practices`](https://github.com/openai/skills/tree/49f948faa9258a0c61caceaf225e179651397431/skills/.curated/security-best-practices) `49f948faa9258a0c61caceaf225e179651397431` | Defensive reviews only. Bundled Python references cover adjacent frameworks. BankAI uses Streamlit and SQLite and uses their applicable documentation. |
| `bankai-quality-gate` | Verified handoff ZIP | Exact verified handoff bytes. Used for backup, source, receipt and browser verification during this handoff. |
| `unslop` | [`skills/unslop`](https://github.com/heydamir/unslop/tree/620163eedb3529d9cd23a3994ed8d287d06f760d/skills/unslop) `620163eedb3529d9cd23a3994ed8d287d06f760d` | Required for scoped UI/UX polish. BankAI adaptation retains read-only references and CC BY 4.0 attribution. Use with Playwright and bankai-quality-gate. |

The Unslop archive passed CRC and has the pinned SHA-256 below. The upstream entry point SHA-256 is `54e74d73afedb70dd556495f03a13ab7a5724b948cad20c3c7452684f3cb65e9`. Review identified local filesystem writes, browser resource fetching, and ffmpeg/subprocess use in the upstream snapshot and video helpers. The installed adaptation is Markdown and CC BY 4.0 license text, uses local Playwright, and has no helper binaries, scripts, hooks or additional runtime dependencies. The pinned upstream copy remains in the ignored review archive.

## Reviewed and deferred

- Matt Pocock `code-review`. Reviewed its scoped process and upstream dependency expectations. Use Codex local review, existing project spec and a separate review pass. Architecture refactoring is outside the takeover.
- OpenAI `check-skills`. Use the pinned read-only review method as a reference. Keep the plugin uninstalled.
- `GBrain` and `GStack`. Deferred per the handoff plan. Current Git, docs, SQLite and scoped browser verification cover the present workflow.

## Dependencies

- Python 3.12.13, existing locked project virtual environment, existing Chrome. The offline lock check and environment dependency check succeeded. The already installed Streamlit skill resolves its version-matched local documentation.
- The isolated acceptance runner uses pytest 8.4.2, colorama 0.4.6, iniconfig 2.1.0, packaging 25.0, pluggy 1.6.0 and pygments 2.19.2. These are scoped to the ignored handoff directory. The existing project dependency files remain unchanged.

## SHA-256

Public ZIPs were saved outside discovery paths and CRC-checked. This list pins the archive and installed file bytes. The unmodified upstream skill entry point hashes also appear in the ignored local `skill-review-manifest.json`.

- `heydamir/unslop` `620163eedb3529d9cd23a3994ed8d287d06f760d` `e3c92d2dbf4e508ae76c8f860aee06f18f9523bf97e4c0b5162911a117fe9b4b`
- `mattpocock/skills` `6f7f7831a625f040a8e06a0e7954826b87ce775a` `91bc6347e87f4ba7ddd795107d6529f56b3b5c65455a59a41dccbcc3eba6567a`
- `obra/superpowers` `22f0b463e7a5e579904dd6211a520321035526f7` `211294b8df6ce0362068fd9e783fb9e8418721124fd7855ffe4067c9e802cb9b`
- `openai/codex-security` `256cddf5eb503a8e34b991c86265ec85776a9b07` `3d07c8b372f018709b01a0267e90a72193b488f776aa0b02946158df3b3d9a84`
- `openai/skills` `49f948faa9258a0c61caceaf225e179651397431` `0bdf4c58d334509076ff62d92dbe38fc5e44bcdc1d21b27cc500cccc9ec3bfe0`

| Project skill file | SHA-256 |
| --- | --- |
| `grill-me/agents/openai.yaml` | `c061e39c3e0f9d865fb1b97556d485704af2a8a58f4b8221a8917a5c2074a32b` |
| `grill-me/LICENSE` | `0e7ac423bf2c6e223b7c5b156f8cf72da49d748e56a1641402c31f22ad07dbb5` |
| `grill-me/SKILL.md` | `bb179f865a1d464a5b81f3d5d718a52d293e3868a3443270db7658ba0a2f8e4b` |
| `grilling/agents/openai.yaml` | `1411d7df7d99b7e621a1ff8283c8133cc2464be63d064e52d8ce169c6800ee9b` |
| `grilling/LICENSE` | `0e7ac423bf2c6e223b7c5b156f8cf72da49d748e56a1641402c31f22ad07dbb5` |
| `grilling/SKILL.md` | `d9b43b80dd95f5b6d7dfe20d1e86e20ece1bb9eb408b6502660a3d24a38e9aac` |
| `grill-with-docs/agents/openai.yaml` | `94cd0ab161fb468a836349f5ed482ba58ce8e709a05c57ce533d739dbd35cca9` |
| `grill-with-docs/LICENSE` | `0e7ac423bf2c6e223b7c5b156f8cf72da49d748e56a1641402c31f22ad07dbb5` |
| `grill-with-docs/SKILL.md` | `63be69878d70fb35292ed156a6b9b5d9e11197f18a01d26be5e03e42657d2794` |
| `domain-modeling/ADR-FORMAT.md` | `944c92aa790e8fbdc9199640b170979abb8a34ba8d0fe18c2a01a63bce140ca0` |
| `domain-modeling/agents/openai.yaml` | `f6bf2aa996c6e6f53fdd0708e18a0d16a56aed8322cca59fedbe3c0d2c75f06b` |
| `domain-modeling/GLOSSARY-FORMAT.md` | `479bb4d9cae0ef5cca8fa23ffb5ed5b1b93b41490878315551ceb0c727146cb6` |
| `domain-modeling/LICENSE` | `0e7ac423bf2c6e223b7c5b156f8cf72da49d748e56a1641402c31f22ad07dbb5` |
| `domain-modeling/SKILL.md` | `4e4be4a0a8360ce79963b945823e91f667cf09c9b213d0de6cc73725009ce86c` |
| `tdd/agents/openai.yaml` | `ea6f01cf1b8c06a4b0f5b649d74b1b8ce8685e72af1b38d70d877693e092af0b` |
| `tdd/LICENSE` | `0e7ac423bf2c6e223b7c5b156f8cf72da49d748e56a1641402c31f22ad07dbb5` |
| `tdd/mocking.md` | `3ceb807fdf4a47d6a93d4d9a891e5ba6d362a6247bd08adc451feebfc17361ef` |
| `tdd/SKILL.md` | `e42a0444bfecc344bf572e32d67d904b4e15590d73a1d980f9e312e5c4bf15cf` |
| `tdd/tests.md` | `859f9e592c188fda4fc7277dd180e4ce9c7a2e13f6efe1f6f29eccc9d28c106a` |
| `diagnosing-bugs/agents/openai.yaml` | `3e430dbe4334a87597488c060cb3dc3786bb00c9182877d6f5ec41f62490e90b` |
| `diagnosing-bugs/LICENSE` | `0e7ac423bf2c6e223b7c5b156f8cf72da49d748e56a1641402c31f22ad07dbb5` |
| `diagnosing-bugs/SKILL.md` | `8bc5784e755166eaca81a7b99f39bd8261ba8c2f33f98ca2c989acc55ce201d4` |
| `codebase-design/agents/openai.yaml` | `edebc9e4fcfe102114012575eaa9600b9b5fd08c311664f389c36e7bc717740f` |
| `codebase-design/DEEPENING.md` | `f3dd099ce99289bd213914d8ee3e2429b78309c3957ca4583f7659551b1d53c1` |
| `codebase-design/LICENSE` | `0e7ac423bf2c6e223b7c5b156f8cf72da49d748e56a1641402c31f22ad07dbb5` |
| `codebase-design/SKILL.md` | `8522951d8a0e41941d924ee23253fe953acb4cbd9f49fd441bfdbef7b32de272` |
| `verification-before-completion/LICENSE` | `a37e0e9697144819e1d965176ac4ae5bc3fa02d11e7812036bbcadf6dafe2400` |
| `verification-before-completion/SKILL.md` | `fa89737502aff831937462ab40c6b15673811d4709e1020e19b5807ea492f3c9` |
| `playwright/agents/openai.yaml` | `ddda43720fc566fffa45264be8f17f7745a3cee28d5245d41d3b963bc9967230` |
| `playwright/assets/playwright-small.svg` | `f1d213c0f76735d8272c3d3e9fbf71fe7b894e2d1588907044c780f2c33a9732` |
| `playwright/assets/playwright.png` | `521669f088c838196c6c852ccc9abdd7234d8f37fc9a8a7a9af7db2d50193381` |
| `playwright/LICENSE.txt` | `9a7110fc2d2f964038e5dc49128f908f29f47a574c961cba16085914e879cbda` |
| `playwright/NOTICE.txt` | `417d5d3372914ecfd9fe102ac1d7dc2119253209f9718d6c222f616876c1904b` |
| `playwright/SKILL.md` | `7f1a06b998fa3ee6d2d03ccc381686df41b200c8b2b2f261dbf3ffc92044c6c0` |
| `security-best-practices/agents/openai.yaml` | `6e9c6f2edce448eb2b589f81ad6e3f722665021785513bcbfd0bf7b86b529171` |
| `security-best-practices/LICENSE.txt` | `4dd13869245e356246a5b770723247bbb80a8f07a181d1d3d873a1734297cdb9` |
| `security-best-practices/references/golang-general-backend-security.md` | `a73c47c34497b120672d48411fe51dc90d426a571801a0b3f649e2ce4ec658b4` |
| `security-best-practices/references/javascript-express-web-server-security.md` | `427835cbb5be7ba96172ea6ca9af80ddd4419c833e9ebf870996740c80d8406c` |
| `security-best-practices/references/javascript-general-web-frontend-security.md` | `3a7bc7b3f6e7ff043db9dbaa8933894d7a19d987d0607e4ddae5d70184a63d63` |
| `security-best-practices/references/javascript-jquery-web-frontend-security.md` | `bcbad2fa6c2a02709e47e889e70102c76886bf36bc798624d27db570eccf40da` |
| `security-best-practices/references/javascript-typescript-nextjs-web-server-security.md` | `71c773f7a97ce60c853adfa100b3d88b3b7bc4c6b8acaef1432ffabd923ee182` |
| `security-best-practices/references/javascript-typescript-react-web-frontend-security.md` | `d3030c0f24bddb56b9bbb91bbec1ee49eb7778bce4d3e0297b2641b2fc6b0d9c` |
| `security-best-practices/references/javascript-typescript-vue-web-frontend-security.md` | `77c6a747f9f17e3df03aad0fcb20d99ac7898001b81aef8b80908e45ac14a688` |
| `security-best-practices/references/python-django-web-server-security.md` | `4fb69b5d45f10e588d1a8c35cdc5f59e18910f6b46a93e2d342d90f286f8dfd2` |
| `security-best-practices/references/python-fastapi-web-server-security.md` | `7383c7f4fc271190b05e562ada7e825982a2c76b6c79a9f95a1da7687b65a616` |
| `security-best-practices/references/python-flask-web-server-security.md` | `9606d69190c04c167fdeac57e61297547a57b0542fd89dede36f355970446929` |
| `security-best-practices/SKILL.md` | `70499dd86ab7cf8bd30f5b3b1a65a58fe3686d23a463a4429f1c628bf720fe9d` |
| `bankai-quality-gate/SKILL.md` | `e43f931cb53f0edc76fc0253a5a1bf5752bd3a58ec280f7c538ccfb0ccc1fbf7` |
| `unslop/LICENSE` | `9ba9550ad48438d0836ddab3da480b3b69ffa0aac7b7878b5a0039e7ab429411` |
| `unslop/references/rtl.md` | `d33ad69324e2b7c27107185f3fc99e50ba0f7f81b7c67c4e4f53e59cd5802be4` |
| `unslop/references/signs.md` | `ed051b2ed17758145ff5563a3b20fbc9203380f882130b1f25bf6c2e22b69120` |
| `unslop/references/tokens.md` | `b8beace96055e8097ff5a788b874e290393de56eff946bc1c650cc445e8965c2` |
| `unslop/SKILL.md` | `6d5108a1f04e178af5970187bb8cadacd0b639dc54b2e3a3e490ae9ccde0fe5c` |
