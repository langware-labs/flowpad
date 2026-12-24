#!/usr/bin/env node
// Writes THIRD_PARTY_LICENSES.txt (repo root, git-ignored): the license texts and copyright
// notices of the npm and Rust dependencies bundled into one distributed package.
//
//   node scripts/third-party-licenses.js wheel     # after build_ui.py (scripts/deploy_to_github.sh)
//   node scripts/third-party-licenses.js electron  # before electron-builder (electron/package.json)
//   node scripts/third-party-licenses.js launcher [--rust-manifest <Cargo.toml>]
//                                                  # beside Flowpad-Setup.exe (flowpad-desktop build-launcher.yml)
//
// Exits 1 when any component has no license text, so a release build cannot ship without them.
//
// wheel:    npm packages whose code is in the built web UI (the sourcemaps under
//           flow_sdk/server/static, plus ui's and ts_sdk's declared dependencies) and the
//           Rust crates linked into the flow-rs binaries the wheel ships.
// electron: the production npm packages electron-builder packs (electron/package-lock.json)
//           and the Rust crates linked into flow-rs. On macOS it also writes
//           LICENSES.chromium.html (repo root, git-ignored): electron-builder deletes Electron's
//           Chromium credits from a macOS app, so electron-builder.json ships this copy instead.
// launcher: the Rust crates linked into the Windows launcher (the crate's Windows closure,
//           which also covers flow-rs; no npm code ships in the launcher). Resolved with
//           --locked from the Cargo.lock the launcher was built with, so the versions are exact.
// Standard library only. Vendored components are covered by THIRD_PARTY_NOTICES.md.

'use strict';

const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..');
const OUT = path.join(ROOT, 'THIRD_PARTY_LICENSES.txt');
const DEFAULT_RUST_MANIFEST = path.join(ROOT, 'flow_sdk', 'rust', 'Cargo.toml');
const RUST_TARGETS = {
  wheel: ['x86_64-pc-windows-msvc', 'aarch64-apple-darwin', 'x86_64-apple-darwin'],
  electron: ['x86_64-pc-windows-msvc', 'aarch64-apple-darwin', 'x86_64-apple-darwin', 'x86_64-unknown-linux-gnu'],
  launcher: ['x86_64-pc-windows-msvc'],
};
const ARTIFACT_NAME = { wheel: 'Python wheel', electron: 'desktop application', launcher: 'Windows launcher (Flowpad-Setup.exe)' };
const LICENSE_FILE = /^(licen[cs]e|copying|notice|copyright|unlicense)([-._].*)?$/i;
const CARRIED = /^(third[-_]?party[-_]?(notices|licen[cs]es)([-._].*)?|licen[cs]es)$/i;
// Upstream texts for npm packages that publish none in their package, per verified version (see its index.json).
const UPSTREAM_DIR = path.join(__dirname, 'third-party-license-texts');
const UPSTREAM = JSON.parse(fs.readFileSync(path.join(UPSTREAM_DIR, 'index.json'), 'utf8')).entries;

const readJson = (p) => JSON.parse(fs.readFileSync(p, 'utf8'));

function licenseFiles(dir) {
  return fs.readdirSync(dir).filter((f) => LICENSE_FILE.test(f) && fs.statSync(path.join(dir, f)).isFile()).sort();
}

// The texts of what a package carries from others, such as fonts and compiled code. They never stand in
// for the package's own license.
function carriedFiles(dir) {
  const stat = (f) => fs.statSync(path.join(dir, f));
  return fs.readdirSync(dir)
    .filter((f) => CARRIED.test(f))
    .flatMap((f) => (stat(f).isDirectory() ? fs.readdirSync(path.join(dir, f)).map((name) => `${f}/${name}`) : f))
    .filter((f) => stat(f).isFile())
    .sort();
}

const matches = (pattern, name) => pattern === name || (pattern.endsWith('*') && name.startsWith(pattern.slice(0, -1)));

// The upstream text for an npm package@version, or null. Only a version verified in index.json
// gets a text: a newer version may carry a different notice, so it is reported missing instead.
function upstreamText(e, entries = UPSTREAM) {
  if (e.source !== 'npm') return null;
  const entry = entries.find((x) => matches(x.match, e.name));
  const verified = entry?.versions[`${e.name}@${e.version}`];
  return verified ? { file: entry.file, ...verified } : null;
}

function npmEntry(pkgDir) {
  const pkg = readJson(path.join(pkgDir, 'package.json'));
  const license = typeof pkg.license === 'string' ? pkg.license : pkg.license?.type || JSON.stringify(pkg.licenses || 'UNKNOWN');
  return { source: 'npm', name: pkg.name, version: pkg.version, license, dir: pkgDir, author: pkg.author };
}

// "a/node_modules/@s/b/dist/x.js" (path after the first node_modules/) -> "a/node_modules/@s/b"
function packagePrefix(rest) {
  const parts = rest.split('/');
  let last = 0;
  parts.forEach((p, i) => { if (p === 'node_modules') last = i + 1; });
  const n = parts[last]?.startsWith('@') ? 2 : 1;
  return parts.slice(0, last + n).join('/');
}

function walk(dir, ext, out = []) {
  if (!fs.existsSync(dir)) return out;
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, ext, out);
    else if (p.endsWith(ext)) out.push(p);
  }
  return out;
}

function wheelNpm() {
  const roots = [path.join(ROOT, 'ui', 'node_modules'), path.join(ROOT, 'ts_sdk', 'node_modules')];
  const maps = walk(path.join(ROOT, 'flow_sdk', 'server', 'static'), '.map');
  if (!maps.length) throw new Error('no sourcemaps under flow_sdk/server/static: run python3 build_ui.py first');
  const prefixes = new Set();
  for (const m of maps) {
    for (const s of readJson(m).sources || []) {
      const i = s.replace(/\\/g, '/').indexOf('node_modules/');
      if (i >= 0) prefixes.add(packagePrefix(s.replace(/\\/g, '/').slice(i + 'node_modules/'.length)));
    }
  }
  // Declared dependencies too: a package can reach the bundle as CSS or a font, which has no JS sourcemap.
  for (const pj of ['ui/package.json', 'ts_sdk/package.json']) {
    for (const name of Object.keys(readJson(path.join(ROOT, pj)).dependencies || {})) prefixes.add(name);
  }
  const entries = [];
  for (const prefix of prefixes) {
    const dir = roots.map((r) => path.join(r, prefix)).find((d) => fs.existsSync(path.join(d, 'package.json')));
    if (!dir) throw new Error(`bundled package ${prefix} not found under ui/ or ts_sdk/ node_modules`);
    entries.push(npmEntry(dir));
  }
  return entries;
}

function electronNpm() {
  const dir = path.join(ROOT, 'electron');
  const lock = readJson(path.join(dir, 'package-lock.json'));
  const entries = [];
  for (const [key, meta] of Object.entries(lock.packages || {})) {
    if (!key || meta.dev || meta.devOptional) continue;
    const pkgDir = path.join(dir, key);
    if (!fs.existsSync(path.join(pkgDir, 'package.json'))) {
      if (meta.optional) continue; // an optional dependency for another OS
      throw new Error(`${key} is not installed: run npm ci in electron/ first`);
    }
    entries.push(npmEntry(pkgDir));
  }
  // The Electron runtime is a devDependency in the lockfile, but it is the application itself.
  entries.push(npmEntry(path.join(dir, 'node_modules', 'electron')));
  return entries;
}

function rustCrates(targets, manifest = DEFAULT_RUST_MANIFEST, locked = false) {
  const byId = new Map();
  for (const target of targets) {
    const meta = JSON.parse(execFileSync('cargo', ['metadata', '--format-version', '1', '--manifest-path', manifest, '--filter-platform', target, ...(locked ? ['--locked'] : [])], { encoding: 'utf8', maxBuffer: 1 << 28 }));
    const pkgs = new Map(meta.packages.map((p) => [p.id, p]));
    const nodes = new Map(meta.resolve.nodes.map((n) => [n.id, n]));
    // Normal (linked) dependencies only; build scripts, dev-dependencies and proc-macros are not in the binary.
    const seen = new Set();
    const stack = [meta.resolve.root];
    while (stack.length) {
      const id = stack.pop();
      if (seen.has(id)) continue;
      seen.add(id);
      for (const d of nodes.get(id)?.deps || []) {
        if (d.dep_kinds.some((k) => k.kind === null)) stack.push(d.pkg);
      }
    }
    for (const id of seen) {
      const p = pkgs.get(id);
      if (id === meta.resolve.root || !p.source) continue; // first-party
      if (p.targets.every((t) => t.kind.includes('proc-macro'))) continue;
      byId.set(id, { source: 'crates.io', name: p.name, version: p.version, license: p.license || 'UNKNOWN', dir: path.dirname(p.manifest_path), author: p.authors?.join(', ') });
    }
  }
  return [...byId.values()];
}

function render(entries, artifact) {
  const rule = '='.repeat(80);
  const missing = [];
  const lines = [
    'THIRD-PARTY SOFTWARE LICENSES',
    '',
    `Bundled dependencies of the FlowPad ${ARTIFACT_NAME[artifact]}.`,
    'FlowPad itself is licensed under the Apache License, Version 2.0 (see LICENSE and NOTICE).',
    'The components below are not licensed under the Apache License unless stated; each remains',
    'under its own license, reproduced below as shipped by the component.',
    'Vendored components and Microsoft runtime components: see THIRD_PARTY_NOTICES.md.',
  ];
  if (artifact === 'electron') {
    lines.push('Electron: its license is included below. Chromium third-party licenses: LICENSES.chromium.html,', 'beside the application on Windows and Linux and in the application\'s Resources folder on macOS.');
  }
  lines.push('', `Components: ${entries.length}`, '');
  for (const e of entries) {
    lines.push(rule, `${e.name} ${e.version}  (${e.source})`, `License: ${e.license}`);
    const files = licenseFiles(e.dir);
    const upstream = files.length ? null : upstreamText(e);
    if (upstream) {
      lines.push('-'.repeat(80), `The package ships no license file. From the upstream repository: ${upstream.source || 'none published'}`);
      if (upstream.note) lines.push(`Note: ${upstream.note}`);
      lines.push('-'.repeat(80), fs.readFileSync(path.join(UPSTREAM_DIR, upstream.file), 'utf8').trimEnd());
    } else if (!files.length) {
      missing.push(`${e.name}@${e.version}`);
      const author = typeof e.author === 'object' ? e.author?.name : e.author;
      lines.push(`The package ships no license file. Declared license: ${e.license}${author ? `; author: ${author}` : ''}.`);
    }
    for (const f of [...files, ...carriedFiles(e.dir)]) {
      lines.push('-'.repeat(80), f, '-'.repeat(80), fs.readFileSync(path.join(e.dir, f), 'utf8').replace(/\r\n/g, '\n').trimEnd());
    }
    lines.push('');
  }
  return { text: lines.join('\n') + '\n', missing };
}

// The Chromium credits from the Electron release zips of the installed version (electron's own
// downloader and cache, so no new dependency and usually no download). The universal macOS app
// holds both architectures, so the x64 and arm64 credits must be the same file.
function sameCredits(byArch) {
  const [first, ...rest] = Object.values(byArch);
  if (!first || first.length < 1e6) throw new Error('LICENSES.chromium.html is missing or unexpectedly small');
  for (const [arch, html] of Object.entries(byArch)) {
    if (!html.equals(first)) throw new Error(`LICENSES.chromium.html differs for ${arch}: ship the credits of every architecture`);
  }
  return first;
}

async function chromiumCredits() {
  const electronDir = path.join(ROOT, 'electron', 'node_modules', 'electron');
  const { downloadArtifact } = require(require.resolve('@electron/get', { paths: [electronDir] }));
  const { version } = readJson(path.join(electronDir, 'package.json'));
  const byArch = {};
  for (const arch of ['arm64', 'x64']) {
    const zip = await downloadArtifact({ version, platform: 'darwin', arch, artifactName: 'electron' });
    byArch[arch] = execFileSync('unzip', ['-p', zip, 'LICENSES.chromium.html'], { maxBuffer: 1 << 28 });
  }
  fs.writeFileSync(path.join(ROOT, 'LICENSES.chromium.html'), sameCredits(byArch));
  console.log(`[third-party-licenses] electron: Chromium credits of Electron ${version} (darwin arm64 = x64) -> LICENSES.chromium.html`);
}

// A component without a license text fails the build: the release scripts stop on it.
function missingExitCode(missing) {
  if (!missing.length) return 0;
  console.error(`[third-party-licenses] ${missing.length} without a license text: ${missing.join(', ')}`);
  console.error('Add the upstream text for that exact version to scripts/third-party-license-texts/index.json.');
  return 1;
}

async function main(argv) {
  const artifact = argv[0];
  if (!RUST_TARGETS[artifact]) {
    console.error('usage: node scripts/third-party-licenses.js wheel|electron|launcher [--rust-manifest <Cargo.toml>]');
    return 2;
  }
  const i = argv.indexOf('--rust-manifest');
  const manifest = i > 0 ? path.resolve(argv[i + 1]) : DEFAULT_RUST_MANIFEST;
  const npm = { wheel: wheelNpm, electron: electronNpm, launcher: () => [] }[artifact]();
  const all = new Map();
  for (const e of [...npm, ...rustCrates(RUST_TARGETS[artifact], manifest, artifact === 'launcher')]) all.set(`${e.source}:${e.name}@${e.version}`, e);
  const entries = [...all.values()].sort((a, b) => a.name.localeCompare(b.name) || a.version.localeCompare(b.version));
  const { text, missing } = render(entries, artifact);
  // Incomplete notices are never left behind for a release build to pick up.
  if (missingExitCode(missing)) {
    fs.rmSync(OUT, { force: true });
    return 1;
  }
  fs.writeFileSync(OUT, text);
  console.log(`[third-party-licenses] ${artifact}: ${entries.length} components -> ${path.relative(ROOT, OUT)}`);
  if (artifact === 'electron' && process.platform === 'darwin') await chromiumCredits();
  return 0;
}

module.exports = { upstreamText, matches, render, sameCredits, missingExitCode, UPSTREAM, UPSTREAM_DIR };

if (require.main === module) {
  main(process.argv.slice(2)).then((code) => { process.exitCode = code; }, (err) => { console.error(err); process.exitCode = 1; });
}
