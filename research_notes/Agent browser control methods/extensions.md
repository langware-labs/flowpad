# Browser extensions as a way for a desktop AI coding agent to control the user's real browser (as of Dec 2026)

## Claude in Chrome (Anthropic): attachment, browsers, profiles, requirements, limits

### Takeaway
Claude Code attaches through a native messaging host config it installs, and through a cloud relay at `bridge.claudeusercontent.com`. You turn it on with `--chrome` or `/chrome`. It works in Chrome, Edge and other Chromium browsers. It needs a direct Anthropic plan and a `/login` session, and it does not work with API keys, Bedrock, Vertex, Foundry or WSL. When several browsers are connected, the user picks one. The docs describe no harness other than Claude Code (CLI and VS Code) that uses it.

### Cited Findings
- **Enabling it.**
  - `claude --chrome` turns the integration on for a session. `/chrome` shows status, manages permissions, reconnects, sets "enabled by default" and chooses the connected browser. `--no-chrome` opts one session out. The CLI and VS Code share the setting. — [Claude Code docs: Chrome](https://code.claude.com/docs/en/chrome)
- **Attachment mechanics.**
  - On first enable, Claude Code installs a native messaging host file, `com.anthropic.claude_code_browser_extension.json`, in each browser's `NativeMessagingHosts` directory. On Windows it uses a registry key under HKCU instead. Chrome reads the file at startup, so a restart may be needed. — [Claude Code docs: Chrome](https://code.claude.com/docs/en/chrome)
  - On Windows, the integration uses a named pipe. EADDRINUSE conflicts happen when another Claude Code session holds that pipe. — [same](https://code.claude.com/docs/en/chrome)
  - There is also a cloud relay. The errors "Browser extension is not connected" and "No browsers are connected" can come from an inability to reach `bridge.claudeusercontent.com`, or from an IP allowlist that blocks it. — [same](https://code.claude.com/docs/en/chrome)
  - The extension must be signed in to the same claude.ai account and organization as Claude Code. If it is not, the tools report "not connected". — [same](https://code.claude.com/docs/en/chrome)
- **Browsers.**
  - Supported: Google Chrome and Microsoft Edge. Claude Code also detects the extension in Brave, Arc, Vivaldi and Opera, using each browser's own config directory.
  - Not supported in WSL.
  - The platform paths documented are macOS, Linux and Windows.
  — [same](https://code.claude.com/docs/en/chrome)
- **Multiple browsers.**
  - If more than one browser is connected, the user is asked to choose one. The choice sticks even if another browser connects later. `/chrome` switches browsers. — [same](https://code.claude.com/docs/en/chrome)
  - Observation from the tool list in this environment, not documented on the page: the MCP server exposes `list_connected_browsers`, `select_browser` and `switch_browser` tools. This suggests the agent can enumerate connected browsers programmatically.
- **Requirements.**
  - Extension v1.0.36 or later.
  - A Pro, Max, Ultra, Team or Enterprise plan.
  - A `/login` session. API keys and `setup-token` tokens keep the integration off.
  - Not available through Bedrock, Google Cloud or Foundry.
  - Off under zero data retention (ZDR). Off by default for HIPAA organizations.
  — [same](https://code.claude.com/docs/en/chrome)
- **Tabs and visibility.**
  - Claude opens new tabs in a visible window, grouped in a tab group per session. The group is closed on `/clear`.
  - Claude uses the browser's existing login state. For logins and CAPTCHAs, it pauses and asks the user.
  — [same](https://code.claude.com/docs/en/chrome)
- **Limits.**
  - JavaScript modal dialogs block the extension.
  - The service worker can go idle and break the connection. Fix it with "Reconnect extension".
  - File uploads are capped at 10 MB. Files with credential-like names (`.env`, `.pem`, `.ssh`) are refused.
  — [same](https://code.claude.com/docs/en/chrome)
- **Consent.**
  - Per-site permission prompts ("Claude in Chrome wants to…") offer "allow all on this site for session".
  - In auto mode, the classifier's approval can skip the extension's own per-site check.
  - A project's `.claude/settings.json` cannot turn the integration on (`CLAUDE_CODE_ENABLE_CFC` is ignored).
  - Organizations can block it with `deniedMcpServers` or `managed-mcp.json`.
  — [same](https://code.claude.com/docs/en/chrome)

### Inferences
- The connection is account-bound through Anthropic's bridge, not purely local IPC. A different harness, such as Codex or OpenCode, has no documented way to use it.
- The agent can find out which *browser* it is driving. The docs do not say whether it can identify which *Chrome profile* within one browser it is driving. In practice the connected endpoint is the profile where the extension is installed and signed in.

### Gaps
- No doc says whether two profiles of the same Chrome, both with the extension, appear as separate connected browsers.
- No official statement on third-party harness access.

## Other agent extensions and how they attach

### Takeaway
Most open tools attach locally. They either run an MCP server that the extension connects to over a localhost WebSocket (Browser MCP, Playwright `--extension`), or use Chrome's own remote-debugging consent flow (chrome-devtools-mcp `--autoConnect`). Vendor extensions from OpenAI (Codex/ChatGPT) are tied to the vendor's desktop app, not to CLIs.

### Cited Findings
- **Playwright MCP `--extension`.**
  - Connects to existing tabs in Chrome or Edge to use the logged-in session. Requires the "Playwright Extension" (microsoft/playwright `packages/extension`).
  - Tabs are tab-grouped and named with `--session-name`.
  - `--profile-dir-name` picks the profile, e.g. "Profile 1". The default is the last-used profile that has the extension.
  - Separately, `--cdp-endpoint` attaches over CDP.
  — [microsoft/playwright-mcp README](https://github.com/microsoft/playwright-mcp)
- **Browser MCP (browsermcp.io).**
  - The client launches `npx @browsermcp/mcp@latest`. The extension shows "Connected/Waiting for the Browser MCP server".
  - First use requires a 6-digit code and an Allow click.
  - Works in Chrome, Edge and Brave. Firefox is unsupported because it has no debugger API for extensions.
  - Uses the real profile, in agent tabs.
  - Lists clients including Claude Code, Codex, Gemini CLI, opencode and Copilot CLI.
  - Version 2.0 exists ("Updating from 1.x").
  — [Browser MCP docs](https://browsermcp.io/docs/)
- **chrome-devtools-mcp `--autoConnect`.**
  - Attaches to the user's running Chrome (version 144 or later) after remote debugging is enabled at `chrome://inspect/#remote-debugging`.
  - Chrome shows a permission dialog for each session request, and a banner while debugging is active.
  - The fallback is `--browser-url=http://127.0.0.1:9222`.
  — [Chrome for Developers: auto-connect](https://developer.chrome.com/docs/devtools/agents/use-cases/auto-connect); [blog](https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session)
  - This is not a third-party extension. It is a built-in Chrome consent path.
- **OpenAI Codex / ChatGPT Chrome extension.**
  - Launched May 7, 2026 for macOS and Windows. Not available in the EU or UK at launch.
  - Installed through the Codex app's Plugins. Works in the background in tab groups.
  — [MacRumors](https://macrumors.com/2026/05/07/openai-codex-chrome-extension/); [Engadget](https://engadget.com/2167480/openai-debuts-a-codex-plugin-for-chrome)
  - The current docs, which now redirect to learn.chatgpt.com, describe control from the ChatGPT desktop app.
    - Browsers: Chrome, Edge, Brave, Opera and Vivaldi.
    - It uses the profile where the extension is installed.
    - It declares the "Communicate with cooperating native applications" permission, which implies native messaging, plus the debugger permission.
    - CLI support is not mentioned.
    — [ChatGPT docs: Chrome extension](https://learn.chatgpt.com/docs/chrome-extension)
  - A third-party guide says `codex exec`/CLI cannot trigger it. — [Daniel Vaughan blog](https://codex.danielvaughan.com/2026/05/07/codex-for-chrome-extension-browser-integration-authenticated-workflows/) (non-official)
- **BrowserOS.**
  - A Chromium-fork browser, not an extension, with a built-in MCP server.
  - The MCP URL is copied from settings, e.g. an HTTP endpoint on 127.0.0.1:9239, and added with `claude mcp add --transport http browseros <url>`.
  - The docs suggest `--dangerously-skip-permissions`.
  — [BrowserOS: use with Claude Code](https://docs.browseros.com/features/use-with-claude-code)
- **Nanobrowser.**
  - An open-source Chrome extension that runs a multi-agent loop with the user's own LLM API key.
  - The org has a separate `nanobrowser-mcp-host` repo. Its setup was not verified.
  — [github.com/Nanobrowser](https://github.com/Nanobrowser)
- **Other MCP-bridge extensions exist in the Chrome Web Store:** MCP-B, Algonius Browser MCP, Jan Browser MCP, and "MCP Chrome Extension". — [search listing, Chrome Web Store](https://chromewebstore.google.com/detail/mcp-b-extension/daohopfhkdelnpemnhlekblhnikhdhfa)

### Inferences
- **Harness-agnostic options** (any MCP client, including Codex CLI, Copilot CLI and OpenCode): Browser MCP, Playwright `--extension`, chrome-devtools-mcp `--autoConnect`, and BrowserOS. Claude in Chrome and OpenAI's extension are each locked to their vendor's app or account.
- **Profile identification:**
  - Only Playwright `--extension` lets the caller *choose* a profile, by directory name.
  - The others drive whichever profile has the extension, or for autoConnect, the running Chrome.
  - None was found to report the profile's identity, such as email or profile name, back to the agent.

### Gaps
- Perplexity Comet: not researched within the call budget. No source on a local API or MCP for CLI agents.
- Atlas (OpenAI's browser): no source found on external agent control.
- Nanobrowser MCP transport: unverified.
- Browser MCP transport details (WebSocket port): the "How it works" page was not fetched.

## Security: what a page or local process can do; prompt-injection mitigations

### Takeaway
Prompt injection is the main risk, and vendors say it is not solved. Anthropic reports the attack success rate falling from 23.6% to about 1% with layered defenses. Local-bridge designs (a localhost WebSocket or HTTP MCP, a debugging port) also expose the browser to any local process that can reach the endpoint, unless a pairing or consent step gates it.

### Cited Findings
- **Anthropic's measured attack success rates.**
  - At the pilot: 23.6% with no mitigations (123 tests, 29 scenarios), and 11.2% with mitigations. Browser-specific attacks dropped from 35.7% to 0%. — [Anthropic: Piloting Claude in Chrome](https://www.anthropic.com/news/claude-for-chrome)
  - Later, with improved safeguards against an adaptive attacker: Opus 4.5 at 1.4%. Anthropic says 1% "still represents meaningful risk". — [Anthropic: prompt injection defenses](https://www.anthropic.com/research/prompt-injection-defenses)
- **Anthropic's mitigations:**
  - RL training on injected content
  - Classifiers that scan untrusted content
  - Per-site permissions and confirmations for high-risk actions
  - Blocked categories such as financial services and adult content
  — [Anthropic](https://www.anthropic.com/news/claude-for-chrome)
- **Claude Code specifics:**
  - A repo cannot enable Chrome on its own.
  - Uploads refuse credential files.
  - GIF recordings capture account details.
  — [Claude Code docs](https://code.claude.com/docs/en/chrome)
- **OpenAI's mitigations:**
  - Per-site asks: allow once, allow for this site, allow for all sites, or decline.
  - Allowlist and blocklist.
  - History access is "Elevated Risk" and is asked for every time.
  - Broad install permissions: all sites, debugger, history, downloads.
  — [ChatGPT docs](https://learn.chatgpt.com/docs/chrome-extension)
- **Local-endpoint consent and exposure:**
  - chrome-devtools-mcp autoConnect requires a Chrome consent dialog for each session and shows a banner. — [Chrome docs](https://developer.chrome.com/docs/devtools/agents/use-cases/auto-connect)
  - Browser MCP requires a one-time 6-digit pairing code. — [Browser MCP docs](https://browsermcp.io/docs/)
  - A third-party analysis warns that BrowserOS's MCP exposure could allow lateral movement. Its advice is to keep the server on localhost and avoid skip-permissions. — [search summary; dev.co](https://dev.co/ai/frameworks/browseros)

### Inferences
- A pairing step, as in Browser MCP and chrome-devtools-mcp autoConnect, is the main defense against another local process hijacking the bridge.
- Claude in Chrome's account-bound relay prevents unauthenticated local processes from using it. In exchange, it adds a cloud dependency.

### Gaps
- No independent security audit was found for Browser MCP or Playwright extension mode, covering whether other local processes can connect.
- No independent prompt-injection numbers for OpenAI's extension.
