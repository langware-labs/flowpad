# Flowpad Known-Issue Catalog

Quick reference for the flow-diagnose skill. Each entry: cause, detection command(s) per
platform, repair class, and repair action or workaround.

> **Ports:** use `$PORT` / `$VITE_PORT` resolved in SKILL.md Step 1 — do not hardcode. `9007` /
> `4097` shown below are the packaged-desktop / dev defaults (the desktop app pins `9007`).

---

## A. Runtime / Backend — AUTO-REPAIRABLE

### A1 Port occupied ($PORT, default 9007)
- **Cause**: a process OTHER than this instance's live backend holds the port — a foreign program, or a stale/dead backend. The port being held by this instance's own healthy backend (`server_pid` in `server.json`) is the normal running state, NOT A1.
- **Detection**:
  - macOS/Linux: `lsof -ti tcp:$PORT`
  - Windows: `netstat -ano | findstr ":$PORT"`
  - Then compare the PID to `server_pid` in `server.json`: if it matches and the backend answers healthy, there is no conflict — stop.
- **Repair**: only when the holder is NOT this instance's live `server_pid`: free the port. Prefer `flow proc kill <pid>` — the broker refuses by `server.json` identity, not by "who holds the port": it spares any live FlowPad process (this and other instances' backends/monitors, and their workers), while a stale/dead or foreign holder stays killable. A `refused_protected` PID in its JSON means the target was a live FlowPad process — leave it; if it is this instance's own `server_pid`, report no conflict. Fall back to SIGTERM/SIGKILL (mac/linux) or `taskkill /PID <pid> /F` (win) only where `flow` is unavailable. Then tell the user to relaunch. Never `flow stop` or signal the live `server_pid` of the instance you run inside — it kills the backend this skill runs in.

### A2 Backend unhealthy / failed to respond within 30 s
- **Cause**: Stale lock from dead PID, DB corruption, or disk full.
- **Detection**: `curl -fsS -H "X-Cookie-Gate: $(cat ~/.flow/instances/${FLOW_INSTANCE:-prod}/.cookie_gate)" http://localhost:$PORT/health/status` → not `{"data":true}` (a 403 is the cookie gate: up, but the token was not sent).
- **Repair**:
  - Stale lock: verify `server.pid` PID is dead → delete `server.lock` + `server.pid` → relaunch.
  - DB corruption: backend auto-recovers from `~/.flow/instances/<name>/backups/` on next launch.
  - Disk full: `df -h ~/.flow` (mac/linux) / `Get-PSDrive C` (win) → free space.
- **NEVER** raise the 30 s health-check timeout.

### A3 Instance not running / no server.json
- **Cause**: `FLOW_INSTANCE` env var points to an instance with no live server.
- **Detection**: `ls ~/.flow/instances/` + `echo $FLOW_INSTANCE`.
- **Repair**: Desktop app → relaunch Flowpad (always uses "prod"). CLI → `flow start` or `FLOW_INSTANCE=<name> flow start`.

### A4 Sodot/secrets undecryptable
- **Cause**: Keychain key lost or changed; stored secrets are now unreadable.
- **Self-heal**: `recover_orphaned_sodot` runs automatically on next launch, resets the secrets store.
- **User action**: Re-enter any API keys after restarting.

---

### A5 Computer low on memory
- **Cause**: the machine is out of memory (available < 1.5 GB or < 10 %, or page file/swap ≥ 90 % used),
  so it pages hard and the Flowpad window stops answering. Not a Flowpad bug.
- **Detection**: the sweep's `A5.memory_low` finding (psutil: available memory, page file, the biggest
  processes). On Windows Electron's `swapTotal`/`swapFree` are the commit limit, not the page file.
- **Repair**: none on the machine. Tell the user which processes hold the most memory and to close
  what they are not using (many Claude sessions / terminals left open add up), then restart Flowpad.

## B. Packaging (pip path) — REINSTALL

### B5 Blank page / 404 on /assets/*.js or *.css
- **Cause**: Wheel built without running `build_ui.py`; `server/static/assets/` is empty.
- **Detection**: Open http://localhost:$PORT → 404 errors on JS/CSS assets.
- **Repair**: `uv tool install flowpad --force` (or `pip install --force-reinstall flowpad`), restart backend.

---

## C. Hub / Cloud — INFORMATIONAL (non-fatal)

### C6 Cloud not available / hub unreachable / expired token
- **Cause**: Internet issue, hub down, or expired auth token.
- **Impact**: Sharing/sync/realtime degrade. Local app fully functional.
- **Action**: Expired token → log in again from Settings. Hub unreachable on localhost:8093 → local hub process not running (dev scenario only).

---

## D. Distribution / First-launch — NOT USER-REPAIRABLE (CI/signing side)

### D7 macOS "app is damaged / can't be opened"
- **Cause**: Signing/notarization/stapling failed in CI.
- **Workaround**: `xattr -dr com.apple.quarantine /Applications/Flowpad.app` (per-app, does not disable Gatekeeper).
- **Report to**: https://github.com/langware-labs/flowpad-desktop/issues

### D8 Windows SmartScreen / unknown publisher
- **Cause**: Azure Trusted Signing creds missing in CI → unsigned .exe ships.
- **Workaround**: "More info" → "Run anyway".
- **Report**: Windows version + Flowpad version in the issue tracker.

### D9 Linux AppImage won't launch (FUSE missing)
- **Cause**: AppImage requires FUSE; not present on all distros.
- **Options** (ask user to choose; do not run sudo automatically):
  - `sudo apt-get install -y libfuse2`
  - Extract: `./Flowpad-*.AppImage --appimage-extract && ./squashfs-root/AppRun`

---

## E. Auto-update — CI/manifest side, NOT user-repairable

### E10 Apple Silicon gets Intel (x64) build
- **Cause**: CI manifest merge bug; both arch builds emit same-named `latest-mac.yml`.
- **Detection**: `~/.flow/logs/main_desktop/` shows electron-updater downloading `x64` artifact on arm64.
- **Workaround**: Manually download `arm64` .dmg from GitHub Releases.

### E11 Updates never detected
- **Cause**: `RELEASE_VERSION` override empty in CI → manifest version = `package.json`, diverges from GitHub tag.
- **Detection**: `~/.flow/logs/main_desktop/` → `[electron-updater] update-not-available` despite newer release existing.
- **Workaround**: Manual install from GitHub Releases.

### E12 macOS auto-update broken
- **Cause**: CI did not upload `.zip` + `.blockmap`; electron-updater on macOS needs `.zip`.
- **Workaround**: Download and reinstall from `.dmg` on GitHub Releases.

---

## F. Two-updater Drift — PARTIALLY USER-REPAIRABLE

### F13 Electron shell and Python backend on mismatched versions
- **Detection**: `uv tool list | grep flowpad` vs Electron version in logs or About screen.
- **Backend repair**: `uv tool install flowpad@latest --force` → relaunch.
- **Shell repair**: auto-updates on next launch if manifest is correct. If not, see E11/E12.

---

## G. Electron desktop app — STARTUP / RUNTIME (read `~/.flow/logs/main_desktop/`)

> The Electron shell (`flowpad/electron/`) spawns and waits for the Python backend. **A healthy
> backend RIGHT NOW does not mean the shell is fine** — the shell can be stuck on "Starting…" or
> have shown a "Startup Error" because it gave up *earlier* (its health window is only 30 s). Always
> read the **newest `~/.flow/logs/main_desktop/*.log`** and reason about the Electron↔backend
> timeline — even when `/health/status` is currently `{"data":true}`.

### G14 App stuck on "Starting…" / backend health timeout
- **Cause**: The shell polls `http://localhost:$PORT/health/status` for **30 s** (60 × 500 ms,
  `main.js` `waitForBackend`). If the backend isn't healthy within that window, the loader stays on
  "Waiting for server" / shows the **"Startup Error"** dialog ("Backend server failed to respond
  within 30 seconds") — even though the backend may finish booting a few seconds later.
- **Detection** (`main_desktop` log): `"Waiting for backend"` **not** followed by `"Backend is
  ready!"`; `"Backend failed to start within timeout"`; `"[startup error details]"`. Cross-check the
  newest `server` log to see the backend actually became healthy *after* the shell gave up.
- **Root causes to look for**: a slow/cold backend boot — fresh `uv tool install` (see G15), large
  first-run FS index, slow disk, or **Windows antivirus scanning python/flow.exe**.
- **Repair**: usually just **relaunch** — the backend is warm/installed now, so the second launch
  fits inside the 30 s window. (NEVER raise the 30 s timeout.) If it recurs every launch, the
  startup path is genuinely too slow → report it.

### G15 Auto-update mid-session reinstall → next-launch hang
- **Cause**: The shell detected a new version and ran `uv tool install flowpad@latest --force`
  (`uv-manager.js` `upgrade()`), or a desktop self-update landed. The freshly installed backend
  (often 100+ packages) then exceeds the 30 s health window on the *next* launch → G14 hang.
- **Detection** (`main_desktop` log): `"[update] desktop upgraded <old> → <new>"`, `"[uv] Upgrading
  flowpad..."`, `"[electron-updater] update downloaded"`, followed by a `waitForBackend` timeout.
  `uv tool list | grep flowpad` shows the new version; the `server` log shows a fresh first-boot.
- **Repair**: relaunch (install is done; the backend is warm now). If shell/backend versions are
  mismatched afterwards, see F13.

### G16 Shell can't install or run `flow` (first run / Windows Device Guard)
- **Cause**: First launch installs `uv` then `uv tool install flowpad`; this can fail (no network,
  PyPI down, install timeout) or, on **Windows**, the uv-generated `flow` shim is blocked by
  **Device Guard / WDAC**.
- **Detection** (`main_desktop` log): `"[uv] uv not found, installing..."` / `"uv install failed"`
  / `"uv install timed out after 120s"`; `"[uv] PyPI version lookup failed"`; `"flow CLI binary not
  found"`; **`"[uv] flow shim blocked by Windows Device Guard — falling back to \`uv tool run\`"`**;
  `"[uv] Failed to spawn flow start"`; `"Failed to start Python backend"`.
- **Repair**: network/PyPI issues → retry once online. Device Guard → the shell already falls back
  to `uv tool run --from flowpad flow start`; if that also fails, advise installing `uv tool install
  flowpad` manually. Don't fake a fix you can't verify.

### G17 Backend spawned but crashes / port not freed
- **Detection** (`main_desktop` log): `"[flow stderr]"` lines with errors; `"[uv] Port 9007 is in
  use, cleaning up..."` / `"[uv] Killed PID … on port 9007"` (overlaps **A1**); `"[uv] could not
  create backend cwd"`.
- **Repair**: per **A1/A2** (free the port / clear stale lock), then relaunch.

### G18 Window freezes and is restarted ("Flowpad stopped responding and was restarted")
- **Detection**: the sweep's `G18.renderer_hangs` finding, from `~/.flow/logs/main_desktop/renderer-failures/*_hang.json`,
  and `main_desktop` log lines `[hang] renderer hung (heartbeat, silent Ns)` →
  `[renderer] process gone: crashed` → `[hang] clean restart done`. Each report has `systemMemory`
  (KB), `visibility.page`, `detail.probes`, `heartbeatGaps` and `machineProcesses`. Newer desktops add
  `rendererMemory` (the window's memory in RAM and out of it), `flowpad` (app version, bundle, and the
  page's last health sample with its loaded `terminals`) and `terminalOutput` (bytes each terminal printed
  in the minute before); the finding prints one line per freeze from them, and the diagnosis attaches the
  server log around each freeze. Other signs in the `main_desktop` log: `[page] blocked Nms` (a block over
  a second) and `[hang] page answered again Ns after a failed probe` (a stall that ended before the restart).
  A terminal recording (`<shell>.pty`) carries `["t", <epoch ms>]` time marks: what was printed when.
- **Root cause**: read the reports. Low free memory at the freezes → **A5** (the machine, not Flowpad).
  Free memory alone does not rule memory out: a window with more memory out of RAM than in it
  (`rendererMemory`) stalls when it runs again, whatever is free at that moment.
  A JS stack in `jsCallStack` → a real UI freeze, in use or not: report it as a Flowpad bug with the stack.
  **No stack and `visibility.windowFocused: false`** → no freeze: Flowpad closed a window that was only in the
  background (`problem-types.md` A, "Was it a freeze at all?").
  No stack in a window in use → its `error` says whether the page ran no JavaScript at all; go on with what happened
  right before (`problem-types.md` A).
- **Repair**: nothing to change on disk. Memory → A5 advice. Closed in the background → a desktop version
  newer than the one in the report, once it is out; until then it can happen again. Real freeze → bug report.

> Build-side desktop issues (unsigned installer, notarization, wrong-arch / broken auto-update
> manifests) are **D7/D8/E10–E12** — not fixable on the machine; advise + point at the
> `langware-labs/flowpad-desktop` CI.

---

## Architecture Quick Reference

| Item | Value |
|------|-------|
| Backend port | 9007 (hardcoded, no fallback) |
| Health endpoint | GET http://localhost:9007/health/status → `{"data":true}` |
| Electron startup timeout | 30 s (60 × 500 ms polls) — NEVER raise this |
| Log dirs | `~/.flow/logs/{server,monitor,main_desktop}/` |
| Default instance | `prod` |
| Instance data | `~/.flow/instances/<name>/{flowpad.db,server.lock,server.pid,server.json,backups/}` |
| Backend updater | `uv tool install flowpad@latest --force` |
| Electron updater | GitHub via electron-updater (latest-mac.yml / latest.yml / latest-linux.yml) |
| Hub (prod) | https://app.flowpad.ai (OPTIONAL — app works without it) |
