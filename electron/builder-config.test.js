'use strict';

/*
 * Tests for ./electron-builder.config.cjs — the CI release-signing contract.
 *
 * The repo's electron-builder.json carries PLACEHOLDER Windows signing identity
 * (win.azureSignOptions: empty account/profile, publisherName "Your Company LTD");
 * the desktop release workflow patches the real values in. If that patch is
 * incomplete the build must FAIL, not ship: a placeholder publisherName is baked
 * into app-update.yml and makes electron-updater reject every Windows update.
 *
 * Each case loads the config in a fresh node process (its own env, its own module
 * cache) with electron-builder.json replaced through require.cache.
 * Run: `node electron/builder-config.test.js` (exits non-zero on failure).
 */

const assert = require('assert');
const path = require('path');
const { spawnSync } = require('child_process');

const JSON_PATH = require.resolve('./electron-builder.json');
const CONFIG_PATH = require.resolve('./electron-builder.config.cjs');
const committed = require('./electron-builder.json');

const REAL_IDENTITY = {
  endpoint: 'https://eus.codesigning.azure.net/',
  codeSigningAccountName: 'acct',
  certificateProfileName: 'profile',
  publisherName: 'Langware INC.',
};
const CREDS = { AZURE_TENANT_ID: 't', AZURE_CLIENT_ID: 'c', AZURE_CLIENT_SECRET: 's' };

/** Load the config with `azure` as win.azureSignOptions (null → the committed JSON as is). */
function load({ azure = null, env = {} } = {}) {
  const script = `
    const json = JSON.parse(${JSON.stringify(JSON.stringify(committed))});
    const azure = ${JSON.stringify(azure)};
    if (azure) json.win.azureSignOptions = azure;
    require.cache[${JSON.stringify(JSON_PATH)}] = { id: ${JSON.stringify(JSON_PATH)}, filename: ${JSON.stringify(JSON_PATH)}, loaded: true, exports: json };
    try {
      const cfg = require(${JSON.stringify(CONFIG_PATH)});
      console.log(JSON.stringify({ ok: true,
        azure: cfg.win.azureSignOptions || null,
        hooks: { afterPack: !!cfg.afterPack, afterSign: !!cfg.afterSign, artifactBuildCompleted: !!cfg.artifactBuildCompleted } }));
    } catch (e) { console.log(JSON.stringify({ ok: false, error: e.message })); }
  `;
  const cleanEnv = { PATH: process.env.PATH };
  const res = spawnSync(process.execPath, ['-e', script], { env: { ...cleanEnv, ...env }, encoding: 'utf8' });
  const line = (res.stdout || '').trim().split('\n').filter(l => l.startsWith('{')).pop();
  assert.ok(line, `config load printed no result:\n${res.stdout}\n${res.stderr}`);
  return JSON.parse(line);
}

let passed = 0;
const ok = (cond, msg) => { assert.ok(cond, msg); passed++; };
const eq = (a, b, msg) => { assert.deepStrictEqual(a, b, msg); passed++; };

// ── the committed JSON is what the CI patch step expects to find ────────────
{
  const azure = committed.win && committed.win.azureSignOptions;
  ok(azure, 'committed JSON keeps win.azureSignOptions (the CI patch target)');
  for (const k of ['endpoint', 'codeSigningAccountName', 'certificateProfileName', 'publisherName']) {
    ok(Object.prototype.hasOwnProperty.call(azure, k), `committed JSON keeps azureSignOptions.${k} for the CI patch step`);
  }
  ok(!azure.codeSigningAccountName && !azure.certificateProfileName,
    'committed JSON must not carry a real signing account/profile (they come from CI variables)');
}

// ── a release build (FLOWPAD_SIGNING=required) cannot ship unpatched or half-patched ─
{
  const r = load({ env: { FLOWPAD_SIGNING: 'required', ...CREDS } });
  eq(r.ok, false, 'required + the unpatched committed JSON → build fails');
  ok(/codeSigningAccountName/.test(r.error) && /certificateProfileName/.test(r.error) && /publisherName/.test(r.error),
    `unpatched failure names every missing identity key: ${r.error}`);
}
{
  const r = load({ azure: { ...REAL_IDENTITY, publisherName: 'Your Company LTD' }, env: { FLOWPAD_SIGNING: 'required', ...CREDS } });
  eq(r.ok, false, 'required + placeholder publisherName (account/profile patched) → build fails');
  ok(/publisherName/.test(r.error), `failure names publisherName: ${r.error}`);
}
{
  const r = load({ azure: { ...REAL_IDENTITY, publisherName: ['your company ltd'] }, env: { FLOWPAD_SIGNING: 'required', ...CREDS } });
  eq(r.ok, false, 'placeholder is detected case-insensitively and inside an array publisherName');
}
{
  const r = load({ azure: REAL_IDENTITY, env: { FLOWPAD_SIGNING: 'required' } });
  eq(r.ok, false, 'required + identity patched but no Azure credentials → build fails');
  ok(/AZURE_TENANT_ID/.test(r.error) && /AZURE_CLIENT_SECRET/.test(r.error), `failure names the missing credentials: ${r.error}`);
}
{
  const r = load({ azure: { ...REAL_IDENTITY, codeSigningAccountName: '' }, env: { FLOWPAD_SIGNING: 'required', ...CREDS } });
  eq(r.ok, false, 'required + an empty signing account name → build fails');
}

// ── a correctly patched release build keeps the identity and attaches the gates ─
{
  const r = load({ azure: REAL_IDENTITY, env: { FLOWPAD_SIGNING: 'required', ...CREDS } });
  eq(r.ok, true, 'required + full identity + credentials → config loads');
  eq(r.azure.publisherName, 'Langware INC.', 'the real publisherName is what app-update.yml will carry');
  eq(r.hooks, { afterPack: true, afterSign: true, artifactBuildCompleted: true },
    'signing gates (afterPack sign, afterSign verify, artifactBuildCompleted verify) are attached');
}

// ── a local build is allowed to be unsigned, loudly, and never half-signed ───
{
  const r = load({ env: {} });
  eq(r.ok, true, 'not required + nothing configured → unsigned local build loads');
  eq(r.azure, null, '…with azureSignOptions removed, so no placeholder identity is packaged');
  eq(r.hooks, { afterPack: false, afterSign: false, artifactBuildCompleted: false }, '…and no signing gates');
}
{
  const r = load({ azure: { ...REAL_IDENTITY, publisherName: 'Your Company LTD' }, env: CREDS });
  eq(r.azure, null, 'not required + placeholder publisherName → unsigned (never signs with a placeholder identity)');
}

// ── every local module the app requires is packaged ──────────────────────────
// `files` is an explicit allow-list: a new `require('./x')` that is not listed
// works in `npm run dev` and every unit test, and crashes only the packaged app
// at launch ("Cannot find module './x'").
{
  const fs = require('fs');
  const shipped = new Set(committed.files.filter((f) => !f.startsWith('!')));
  const seen = new Set();
  const walk = (file) => {
    if (seen.has(file)) return;
    seen.add(file);
    const src = fs.readFileSync(path.join(__dirname, file), 'utf8');
    for (const [, rel] of src.matchAll(/require\(\s*['"](\.\/[^'"]+)['"]\s*\)/g)) {
      const resolved = path.relative(__dirname, require.resolve(path.join(__dirname, rel)));
      if (resolved.endsWith('.json')) continue; // package.json is packaged by electron-builder itself
      eq(shipped.has(resolved), true, `${file} requires ${rel} → "${resolved}" must be in electron-builder.json "files"`);
      walk(resolved);
    }
  };
  ['main.js', 'preload.js', 'loading-renderer.js'].forEach(walk);
}

// ── uninstall drops the flowpad:// protocol key ──────────────────────────────
// main.js registers flowpad:// at runtime (HKCU\Software\Classes\flowpad); a
// leftover key makes browsers keep treating Flowpad as installed after uninstall.
{
  const fs = require('fs');
  const nsh = fs.readFileSync(path.join(__dirname, committed.nsis.include), 'utf8');
  ok(/!macro customUnInstall[\s\S]*DeleteRegKey HKCU "Software\\Classes\\flowpad"[\s\S]*!macroend/.test(nsh),
    'nsis.include defines customUnInstall that deletes HKCU\\Software\\Classes\\flowpad');
  ok(/\$\{ifNot\} \$\{isUpdated\}/.test(nsh), '…and skips the delete during an auto-update (uninstall --updated)');
}

// ── the uninstaller removes only what flow-rs proves is FlowPad's (FLOWPAD-2250) ─────────────
// installer.nsh is the UI around `flow-rs uninstall`; these pin the safety rules of that UI.
{
  const fs = require('fs');
  const nsh = fs.readFileSync(path.join(__dirname, committed.nsis.include), 'utf8');
  const code = nsh.split(/\r?\n/).filter((l) => !/^\s*;/.test(l)).join('\n');
  const macro = (name) => (code.match(new RegExp(`!macro ${name}\\b[\\s\\S]*?!macroend`)) || [''])[0];

  ok(!/REBOOTOK/i.test(code), 'no /REBOOTOK: per-user reboot deletion fails silently; flow-rs schedules and verifies its own');
  ok(!/RMDir\s+\/r/i.test(code) && !/rmdir\s+\/s/i.test(code), 'no recursive delete in NSIS: only flow-rs deletes, by handle');
  ok(!/powershell|Get-CimInstance/i.test(code.replace(/!insertmacro (IS_POWERSHELL_AVAILABLE|_CHECK_APP_RUNNING)/g, '')),
    'no PowerShell/WMI of our own (it hung on the VM)');

  const uninstall = macro('customUnInstall');
  ok(/\$\{ifNot\} \$\{isUpdated\}[\s\S]*flow-rs\.exe|FLOWPAD_RS\}" uninstall[\s\S]*\$\{endIf\}/.test(uninstall)
    && uninstall.indexOf('${ifNot} ${isUpdated}') < uninstall.indexOf('" uninstall --install-dir'),
    'customUnInstall runs flow-rs uninstall only outside an update');
  ok(/--delete-app-data/.test(uninstall) && /--delete-instance-data/.test(uninstall) && /--remove-engine/.test(uninstall),
    'data and engine flags are passed only from the user\'s choices');
  ok(!/Sign out or restart to finish"[\s\S]*\$\{If\} \$1 == 0/.test(uninstall) && /\$\{If\} \$1 == 0/.test(uninstall),
    'the finish title follows flow-rs\'s exit code');
  ok(!/StrCpy \$FlowpadFinishTitle "FlowPad was uninstalled"\s*\n\s*\$\{EndIf\}/.test(uninstall),
    'no unconditional success title');

  const page = macro('flowpadOptionsPage');
  ok(/\$FlowpadUpdating == 1[\s\S]*\$\{OrIf\} \$\{Silent\}[\s\S]*Abort/.test(page), 'the options page is skipped during an update and in silent mode');
  ok(!/NSD_Check\b|BST_CHECKED\}\s*$/m.test(page.replace(/\$\{If\} \$0 == \$\{BST_CHECKED\}/g, '')), 'nothing on the page starts checked');
  ok(/MB_YESNO\|[^"]*MB_DEFBUTTON2[^"]*"This permanently deletes/.test(page), 'deleting data needs a confirmation whose default is No');
  ok(/IDYES flowpad_confirmed[\s\S]*StrCpy \$FlowpadDeleteAppData 0[\s\S]*StrCpy \$FlowpadDeleteData 0/.test(page), 'answering No deletes nothing');
  ok(/IDYES flowpad_confirmed[\s\S]*\bAbort\b[\s\S]*flowpad_confirmed:/.test(page), 'answering No keeps the page open (the uninstall does not start)');
  const leave = (page.match(/Function un\.flowpadOptionsLeave[\s\S]*?FunctionEnd/) || [''])[0];
  ok(['RemoveEngine', 'DeleteAppData', 'DeleteData'].every((v) => new RegExp(`StrCpy \\$Flowpad${v} 0\\s*\\n\\s*\\$\\{NSD_GetState\\}`).test(leave)),
    'each choice is reset before its box is read: a box unticked after "No" does not keep an earlier tick');
  ok(/--classify-only/.test(page), 'the page shows what flow-rs classified, read-only');

  ok(/app-running --install-dir/.test(macro('customCheckAppRunning')), 'the uninstaller checks the app with flow-rs (bounded), not electron-builder\'s WMI call');
  const install = macro('customInstall');
  ok(/deferred-cleanup --trigger installer/.test(install), 'a new install finishes a pending cleanup before the first launch');
  ok(/\$FlowpadWasInstalled == 1[\s\S]*--trigger reinstall[\s\S]*\$\{Else\}[\s\S]*--trigger installer/.test(install)
    && /ReadRegStr \$R0 SHELL_CONTEXT "\$\{UNINSTALL_REGISTRY_KEY\}"/.test(macro('customInit')),
    'over an installed FlowPad the pending cleanup is only dropped: its folders may be that install\'s');
  ok(/\$\{IfNot\} \$\{FileExists\} \$FlowpadIni\s*\n\s*StrCpy \$FlowpadAppOnly 1/.test(page)
    && /\$FlowpadAppOnly == 1\s*\n\s*StrCpy \$0 "\$0 --app-only"/.test(uninstall),
    'a page that could not classify says "only the app is removed", and the run removes only the app');
  const init = macro('customUnInit');
  ok(['/REMOVEENGINE', '/DELETEAPPDATA', '/DELETEDATA'].every((s) => init.includes(`"${s}"`)), 'silent switches are documented and parsed');
}

// ── a release build refuses to package without the generated licence notices (FLOWPAD-2345) ──
{
  const fs = require('fs');
  const os = require('os');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'notices-'));
  const release = { RELEASE_VERSION: 'v9.9.9', FLOWPAD_NOTICES_DIR: dir };
  const none = load({ env: release });
  ok(!none.ok && /release build without THIRD_PARTY_LICENSES\.txt/.test(none.error), 'a release without THIRD_PARTY_LICENSES.txt fails');
  fs.writeFileSync(path.join(dir, 'THIRD_PARTY_LICENSES.txt'), 'x');
  fs.writeFileSync(path.join(dir, 'LICENSES.chromium.html'), 'x');
  ok(load({ env: release }).ok, 'a release with its notices loads');
  ok(load({ env: { FLOWPAD_NOTICES_DIR: fs.mkdtempSync(path.join(os.tmpdir(), 'notices-')) } }).ok, 'a non-release build (no RELEASE_VERSION) is not gated');
}

console.log(`${path.basename(__filename)}: ${passed} assertions passed`);
