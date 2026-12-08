# Protocol-level browser control (CDP, WebDriver, WebDriver BiDi) and MCP servers built on them, as of Dec 2026

## CDP via --remote-debugging-port / --remote-debugging-pipe, the Chrome 136 default-profile change, and Chrome 144 autoConnect

### Takeaway
Since Chrome 136, the classic CDP flags are ignored on the user's default profile, so a bare `--remote-debugging-port` can no longer expose the real signed-in browser. Chrome 144+ adds a sanctioned route instead: the user turns on remote debugging at `chrome://inspect/#remote-debugging`, and each agent attach then needs a per-session Allow click.

### Cited Findings
- Chrome 136 change, announced Mar 17, 2025:
  - `--remote-debugging-port` and `--remote-debugging-pipe` are ignored when they target the default data directory. They must be paired with `--user-data-dir` pointing to a non-standard directory, which uses a different encryption key — [Chrome blog](https://developer.chrome.com/blog/remote-debugging-port)
  - Rationale: after App-Bound Encryption shipped, attackers increasingly used remote debugging to extract cookies, and Google wanted to raise the cost of that attack — [Chrome blog](https://developer.chrome.com/blog/remote-debugging-port)
  - Workarounds: for developer debugging, launch with a custom `--user-data-dir`; for automation, use Chrome for Testing, which keeps the old behavior. The post gives no way to keep remote debugging on the default profile — [Chrome blog](https://developer.chrome.com/blog/remote-debugging-port)
- Chrome 144+ auto-connect:
  - Remote debugging is off by default. The user enables it in the running Chrome at `chrome://inspect/#remote-debugging`, then adds `--autoConnect` to the chrome-devtools-mcp args. When Chrome asks for permission, the user clicks Allow — [Chrome docs: auto-connect](https://developer.chrome.com/docs/devtools/agents/use-cases/auto-connect)
  - Chrome shows the dialog every time the MCP server requests a remote debugging session, and a banner shows while a session is active. The blog post is dated Dec 11, 2025, when Chrome 144 was in beta, and its example used `--channel=beta`. The user must start Chrome themselves — [Chrome blog: debug your browser session](https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session)
  - Auto-connect gives the agent access to the whole profile: open tabs, session and local storage, cookies, and other data reachable from JavaScript. It connects to Chrome Stable by default — [Chrome docs: auto-connect](https://developer.chrome.com/docs/devtools/agents/use-cases/auto-connect)
- The `--autoConnect` option connects to a locally running Chrome 144+ "using the user data directory for the `channel`" (default `stable`) — [chrome-devtools-mcp configuration.md](https://raw.githubusercontent.com/ChromeDevTools/chrome-devtools-mcp/main/docs/configuration.md)
- browser-use 1.0 relies on the same toggle: `Browser('chrome')` drives the Chrome you have open, with your logins, after remote debugging is enabled once at `chrome://inspect/#remote-debugging` — [browser-use README](https://github.com/browser-use/browser-use)

### Inferences
- In late 2026 there are two ways to reach the real signed-in profile over CDP: (a) the Chrome 144+ toggle plus a per-session Allow, or (b) an extension bridge (see Playwright MCP). The classic flag on the default profile no longer works.
- With the classic `--remote-debugging-port` on a non-default `--user-data-dir`, nothing authenticates the HTTP/WebSocket endpoint. Any local process that can reach the port can drive that browser. The auto-connect Allow dialog is the first per-session consent gate. This is my understanding of how the port works, not something a source here states.
- Chrome publishes the actual port and WebSocket path through a `DevToolsActivePort` file in the user-data-dir. auto-connect very likely discovers the running browser by reading that file, which matches "using the user data directory for the channel". This is not confirmed by the pages I read.

### Gaps
- Not confirmed: that auto-connect reads `DevToolsActivePort`, and the exact Chrome 144 stable date (likely early 2026).
- Not found: whether Edge or other Chromium browsers ship the same toggle and dialog.
- Not found: whether `--remote-debugging-pipe` gets an equivalent consent route.

## Chrome DevTools MCP (ChromeDevTools/chrome-devtools-mcp)

### Takeaway
This is Google's official CDP-based MCP server, built on Puppeteer, with about 67 tools. It has four modes:
- launch its own persistent profile (default)
- `--isolated` temporary profile
- attach with `--browserUrl` / `--wsEndpoint`
- `--autoConnect` to the user's real Chrome 144+

It also ships a CLI and skills.

### Cited Findings
- Options — [configuration.md](https://raw.githubusercontent.com/ChromeDevTools/chrome-devtools-mcp/main/docs/configuration.md):
  - `--browserUrl`/`-u`, e.g. `http://127.0.0.1:9222`
  - `--wsEndpoint`/`-w` (plus `--wsHeaders`)
  - `--autoConnect` (default false)
  - `--isolated`: temporary user-data-dir, removed when the browser closes
  - `--userDataDir`: defaults to `$HOME/.cache/chrome-devtools-mcp/chrome-profile`, with a channel suffix for non-stable channels
  - `--channel` (canary/dev/beta/stable)
  - `--headless`
  - The only security warning is that the config file and its parent directory should not be writable by the agent.
- Tools: 67 across about 14 categories — [tool-reference.md](https://raw.githubusercontent.com/ChromeDevTools/chrome-devtools-mcp/main/docs/tool-reference.md)
  - input (click, fill, fill_form, upload_file…)
  - navigation (new_page, list_pages, navigate_page…)
  - emulation
  - performance traces
  - network
  - debugging (evaluate_script, take_snapshot, take_screenshot, lighthouse_audit, screencast…)
  - memory/heap snapshots
  - Opt-in only, behind flags: network mocks, extensions, third-party tools, WebMCP, PWA, WebAuthn.
- From the README — [README](https://github.com/ChromeDevTools/chrome-devtools-mcp):
  - Other flags: `--slim` (reduced tool set), `--executablePath`, `--no-performance-crux`, `--no-usage-statistics`.
  - Usage statistics are on by default.
  - Officially supported browsers are only Chrome and Chrome for Testing.
  - Disclaimer: "exposes content of the browser instance to the MCP clients".
  - CLI: `npm i chrome-devtools-mcp@latest -g`, with commands such as `navigate_page`, `take_screenshot`, `stop` (docs/cli.md).
  - Skills include `chrome-devtools`, `chrome-devtools-cli`, `a11y-debugging`, `memory-leak-debugging`.
- Harness docs:
  - The client configuration guide covers Antigravity, Claude Code, Cursor and VS Code. Plugin install commands are given for Claude Code, Codex, Copilot/VS Code and Gemini CLI. Copilot CLI and OpenCode are not mentioned — [README](https://github.com/ChromeDevTools/chrome-devtools-mcp)
  - `--autoConnect` config example: `"args": ["chrome-devtools-mcp@latest", "--autoConnect"]` — [Chrome docs](https://developer.chrome.com/docs/devtools/agents/use-cases/auto-connect)

### Inferences
- `--browserUrl` against a port Chrome opened with a separate `--user-data-dir` works on any platform but cannot reach the default profile (Chrome 136+). `--autoConnect` is the only way this server reaches the user's real profile.
- The server is a plain stdio MCP command, so any harness with generic MCP config can run it (Codex `config.toml`, Copilot `~/.copilot/mcp-config.json`, OpenCode `opencode.json`; paths are in the Playwright section).

### Gaps
- Not found: the exact current npm version (the README says use `@latest`) and the release date of `--autoConnect`.

## Playwright MCP (microsoft/playwright-mcp) and Puppeteer

### Takeaway
Playwright MCP has four ways to run:
- a persistent dedicated profile (default)
- `--isolated` with optional `--storage-state`
- `--cdp-endpoint` to an existing Chromium
- `--extension` through the "Playwright MCP Bridge" Chrome/Edge extension

The extension route reaches the user's real logged-in tabs without any debugging port. Microsoft now recommends its separate Playwright CLI plus skills for coding agents.

### Cited Findings
- Profiles and connection options — [playwright-mcp README](https://github.com/microsoft/playwright-mcp):
  - Persistent profile by default, stored at:
    - macOS: `~/Library/Caches/ms-playwright/mcp-{channel}-{workspace-hash}`
    - Linux: `~/.cache/ms-playwright/mcp-{channel}-{workspace-hash}`
    - Windows: `%USERPROFILE%\AppData\Local\ms-playwright\…`
  - `--user-data-dir` overrides the profile path. Only one browser can use a persistent profile at a time.
  - `--isolated` discards storage on close. `--storage-state` loads cookies and localStorage into an isolated context.
  - `--cdp-endpoint` (plus `--cdp-header`, `--cdp-timeout` defaulting to 30000 ms) attaches to a Chromium browser.
  - `--browser` accepts chrome, firefox, webkit or msedge. The Docker image is headless Chromium only.
- Harness setup, from the same README:
  - Codex: `codex mcp add playwright npx "@playwright/mcp@latest"`, or `~/.codex/config.toml`
  - Copilot CLI: `/mcp add`, or `~/.copilot/mcp-config.json`
  - OpenCode: `~/.config/opencode/opencode.json`
  - The README recommends Playwright CLI with skills (github.com/microsoft/playwright-cli) as more token-efficient for coding agents.
- Extension mode:
  - The "Playwright MCP Bridge" extension (Chrome Web Store id `mmlmfjhmonkocbjadbfplnigmagldckm`) connects to existing tabs, reusing logged-in sessions, cookies and installed extensions. It is enabled with `npx @playwright/mcp@latest --extension` — [Playwright docs: browser extension](https://playwright.dev/mcp/configuration/browser-extension); [Chrome Web Store](https://chromewebstore.google.com/detail/playwright-mcp-bridge/mmlmfjhmonkocbjadbfplnigmagldckm)
  - It works through a WebSocket relay between the extension and the MCP server. `PLAYWRIGHT_MCP_EXTENSION_TOKEN` skips the approval dialog — [DeepWiki (secondary)](https://deepwiki.com/microsoft/playwright-mcp/7-browser-extension-integration)
- Puppeteer:
  - Puppeteer 23 made Firefox support stable through WebDriver BiDi. Chrome support over CDP is unchanged — [Chrome blog: BiDi production-ready](https://developer.chrome.com/blog/firefox-support-in-puppeteer-with-webdriver-bidi?hl=en)
  - chrome-devtools-mcp is built on Puppeteer (from my background knowledge; the README pages I read did not state it).

### Inferences
- Extension mode sidesteps the Chrome 136 restriction because no debugging port is opened. The extension uses `chrome.debugger`, which is CDP inside the extension (background knowledge). The trust boundary becomes the extension's approval prompt or token.
- `--cdp-endpoint` against a classic port has the same unauthenticated-localhost exposure described in the first section.

### Gaps
- Not found: the current version of `@playwright/mcp` and the release date of extension mode.

## Agent-oriented libraries and CLIs: browser-use, Stagehand, agent-browser (Vercel), similar

### Takeaway
All three have converged on raw CDP and dropped Playwright as a dependency, and each exposes an MCP server or skills. browser-use and agent-browser can attach to the user's running Chrome. Stagehand/Browserbase is centered on the cloud.

### Cited Findings
- browser-use 1.0 (1.0.11 in its examples) — [browser-use README](https://github.com/browser-use/browser-use):
  - The agent writes Python against raw CDP in a persistent REPL (Pydantic AI).
  - `Browser('chrome')` attaches to the user's open Chrome. This needs the `chrome://inspect/#remote-debugging` toggle.
  - `Browser('chrome', profile='Work')` opens a new Chrome on a temporary copy of that profile.
  - `Browser('chromium', user_data_dir=...)` keeps a profile between runs.
  - `Browser()` defaults to a cloud browser at $0.06 per browser-hour.
  - MCP: `browser-use --mcp` exposes a single `browser_exec` tool. Setup is `uv tool install browser-use`, then `browser-use skill install`; `--doctor` diagnoses problems.
- agent-browser (vercel-labs, Rust, Apache-2.0) — [agent-browser README](https://github.com/vercel-labs/agent-browser):
  - A daemon drives Chrome for Testing over CDP by default. Other engines: Lightpanda, Obscura, Firefox (per a guide), iOS Simulator Safari, and cloud providers.
  - `--cdp` and `--auto-connect` attach to a running Chrome. `--session` isolates sessions. It has `state`/`auth`/`profiles` commands.
  - `agent-browser mcp` runs an MCP server over stdio. Skills install via `npx skills add vercel-labs/agent-browser`.
  - Builds for macOS, Linux (glibc and musl) and Windows x64.
  - `snapshot` returns an accessibility tree with refs such as `@e1`.
- Stagehand (Browserbase):
  - v3 removed the Playwright dependency and talks to Chrome directly over CDP. Playwright can still connect over CDP — [Stagehand v3 blog](https://browserbase.com/blog/stagehand-v3); [Stagehand docs: Playwright](https://docs.stagehand.dev/v3/integrations/playwright)
  - The Browserbase MCP server moved to Stagehand v3 (PR #128 removed playwright-core and cookie injection) — [PR #128](https://github.com/browserbase/mcp-server-browserbase/pull/128)
  - The hosted MCP moved to Browserbase infrastructure in March 2026 — search summary; primary source not verified.
  - A Stagehand v4 blog post exists ([v4](https://browserbase.com/blog/stagehand-v4)); I did not read it.
- Similar tools:
  - "Playwriter" (remorses/playwriter) is a Chrome extension MCP that controls the user's tabs — [GitHub](https://github.com/remorses/playwriter)

### Inferences
- The industry pattern is CDP plus an accessibility-tree snapshot with element refs, delivered as a CLI and skills rather than as many MCP tools, to save tokens.

### Gaps
- Not checked: Stagehand v4 details and the current agent-browser version.

## WebDriver classic and WebDriver BiDi: Firefox and Safari, and whether any agent tool uses BiDi

### Takeaway
BiDi is the cross-browser successor protocol. It is supported in Chrome, Edge and Firefox, but is still a W3C Working Draft and not available in Safari. Firefox has removed CDP entirely, so Firefox automation means BiDi (Puppeteer, Selenium, likely Playwright). Safari only has classic WebDriver through safaridriver. I found no agent MCP server that uses BiDi as its primary transport.

### Cited Findings
- W3C status: WebDriver BiDi is still a Working Draft. Snapshots run through Dec 2025 — [W3C WD 2025-12-12](https://www.w3.org/TR/2025/WD-webdriver-bidi-20251212/)
- Browser support: Baseline lists Chrome, Edge and Firefox as supported and Safari as unsupported, "blocked since October 2022 by Safari" — [web-features explorer](https://web-platform-dx.github.io/web-features-explorer/features/webdriver-bidi); [caniuse](https://caniuse.com/wf-webdriver-bidi)
- WebKit work: Igalia's 2025 BiDi work targets the open-source WebKit driver, not Apple's safaridriver. Apple's docs cover only classic WebDriver (`safaridriver --enable`, plus Develop menu "Allow Remote Automation") — [Igalia slides](https://www.igalia.com/downloads/slides/lauromoura-advancingwebdriverbidisupportinwebkit.pdf); [Apple: About WebDriver for Safari](https://developer.apple.com/documentation/webkit/about-webdriver-for-safari)
- Firefox CDP retirement — [Mozilla dev-platform](https://groups.google.com/a/mozilla.org/g/dev-platform/c/Z6Qu3ZT1MJ0); [MDN Firefox 141 notes](https://developer.mozilla.org/en-US/docs/Mozilla/Firefox/Releases/141); [Selenium blog](https://www.selenium.dev/blog/2025/remove-cdp-firefox/)
  - Experimental CDP was deprecated (off by default) in Firefox 129 and removed in Firefox 141.
  - Selenium removed CDP for Firefox in 2025.
- Puppeteer 23 runs Firefox over BiDi — [Chrome blog](https://developer.chrome.com/blog/firefox-support-in-puppeteer-with-webdriver-bidi?hl=en)

### Inferences
- Playwright MCP's `--browser firefox` and `--browser webkit` use Playwright's own patched builds (background knowledge), not the user's Firefox or Safari profile. No route reached the user's signed-in Safari or Firefox profile, so for these agent tools, "real profile" control means Chromium.
- Safari's classic WebDriver always runs in a separate, clean automation session (background knowledge), so it cannot reach the user's logins.

### Gaps
- Not found: any agent MCP that uses BiDi natively. Firefox's own MCP efforts were not researched.

## Cross-cutting: real profile, user setup, security, platforms, harness support

### Takeaway
Ways to reach the user's real signed-in profile (Chromium only):
- Chrome 144+ `--autoConnect`, or attaching via browser-use or agent-browser, after a one-time `chrome://inspect` toggle plus a per-session Allow
- an extension bridge (Playwright MCP Bridge, Playwriter)

Everything else uses a dedicated or copied profile.

All these servers are stdio MCP commands, so Codex, Copilot CLI, OpenCode and Claude Code can all configure them.

| Tool | Real profile? | User setup | Platforms |
|---|---|---|---|
| chrome-devtools-mcp `--autoConnect` | Yes (Chrome 144+) | Toggle at chrome://inspect, Allow each session | Win/mac/Linux |
| chrome-devtools-mcp default or `--browserUrl` | No (separate profile, Chrome 136+) | Launch Chrome with a port and a non-default `--user-data-dir` | All |
| Playwright MCP `--extension` | Yes | Install the Bridge extension, approve (or set a token) | Chrome/Edge desktop |
| Playwright MCP default / `--isolated` / `--cdp-endpoint` | No / No / only via a port | none / storage-state file / port | All |
| browser-use `Browser('chrome')` | Yes | chrome://inspect toggle | All |
| agent-browser `--auto-connect` | Yes, presumably via the same toggle (unverified) | — | mac/Linux/Win x64 |
| safaridriver | No (clean automation session) | `safaridriver --enable` | macOS |

### Cited Findings
- MCP config locations for Codex, Copilot CLI and OpenCode — [playwright-mcp README](https://github.com/microsoft/playwright-mcp)
- Auto-connect's data exposure, telemetry defaults, and the advice to use it only with trusted agents — [Chrome docs](https://developer.chrome.com/docs/devtools/agents/use-cases/auto-connect)

### Inferences
- Prompt injection from page content is a risk whenever the agent drives a real profile. None of these tools sandbox it beyond the consent dialog.

### Gaps
- Not verified: agent-browser's `--auto-connect` mechanism and whether it triggers the Chrome Allow dialog.
