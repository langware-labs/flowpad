#!/usr/bin/env node
// Writes THIRD_PARTY_LICENSES.txt (repo root, git-ignored): the license texts and copyright
// notices of the npm and Rust dependencies bundled into one distributed package.
//
//   node scripts/third-party-licenses.js wheel     # after build_ui.py (scripts/deploy_to_github.sh)
//   node scripts/third-party-licenses.js electron  # before electron-builder (electron/package.json)
//
// wheel:    npm packages whose code is in the built web UI (the sourcemaps under
//           flow_sdk/server/static, plus ui's and ts_sdk's declared dependencies) and the
//           Rust crates linked into the flow-rs binaries the wheel ships.
// electron: the production npm packages electron-builder packs (electron/package-lock.json)
//           and the Rust crates linked into flow-rs.
// Standard library only. Vendored components are covered by THIRD_PARTY_NOTICES.md.

'use strict';

const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..');
const OUT = path.join(ROOT, 'THIRD_PARTY_LICENSES.txt');
const RUST_MANIFEST = path.join(ROOT, 'flow_sdk', 'rust', 'Cargo.toml');
const RUST_TARGETS = {
  wheel: ['x86_64-pc-windows-msvc', 'aarch64-apple-darwin', 'x86_64-apple-darwin'],
  electron: ['x86_64-pc-windows-msvc', 'aarch64-apple-darwin', 'x86_64-apple-darwin', 'x86_64-unknown-linux-gnu'],
};
const LICENSE_FILE = /^(licen[cs]e|copying|notice|copyright|unlicense)([-._].*)?$/i;

const readJson = (p) => JSON.parse(fs.readFileSync(p, 'utf8'));

function licenseFiles(dir) {
  return fs.readdirSync(dir).filter((f) => LICENSE_FILE.test(f) && fs.statSync(path.join(dir, f)).isFile()).sort();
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

function rustCrates(targets) {
  const byId = new Map();
  for (const target of targets) {
    const meta = JSON.parse(execFileSync('cargo', ['metadata', '--format-version', '1', '--manifest-path', RUST_MANIFEST, '--filter-platform', target], { encoding: 'utf8', maxBuffer: 1 << 28 }));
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
    `Bundled dependencies of the FlowPad ${artifact === 'wheel' ? 'Python wheel' : 'desktop application'}.`,
    'FlowPad itself is licensed under the Apache License, Version 2.0 (see LICENSE and NOTICE).',
    'The components below are not licensed under the Apache License unless stated; each remains',
    'under its own license, reproduced below as shipped by the component.',
    'Vendored components and Microsoft runtime components: see THIRD_PARTY_NOTICES.md.',
  ];
  if (artifact === 'electron') {
    lines.push('Electron: its license is included below. On Windows and Linux, electron-builder also ships', 'LICENSE.electron.txt and LICENSES.chromium.html (Chromium third-party licenses) beside the application.');
  }
  lines.push('', `Components: ${entries.length}`, '');
  for (const e of entries) {
    lines.push(rule, `${e.name} ${e.version}  (${e.source})`, `License: ${e.license}`);
    const files = licenseFiles(e.dir);
    if (!files.length) {
      missing.push(`${e.name}@${e.version}`);
      const author = typeof e.author === 'object' ? e.author?.name : e.author;
      lines.push(`The package ships no license file. Declared license: ${e.license}${author ? `; author: ${author}` : ''}.`);
    }
    for (const f of files) {
      lines.push('-'.repeat(80), f, '-'.repeat(80), fs.readFileSync(path.join(e.dir, f), 'utf8').replace(/\r\n/g, '\n').trimEnd());
    }
    lines.push('');
  }
  return { text: lines.join('\n') + '\n', missing };
}

const artifact = process.argv[2];
if (!RUST_TARGETS[artifact]) {
  console.error('usage: node scripts/third-party-licenses.js wheel|electron');
  process.exit(2);
}
const npm = artifact === 'wheel' ? wheelNpm() : electronNpm();
const all = new Map();
for (const e of [...npm, ...rustCrates(RUST_TARGETS[artifact])]) all.set(`${e.source}:${e.name}@${e.version}`, e);
const entries = [...all.values()].sort((a, b) => a.name.localeCompare(b.name) || a.version.localeCompare(b.version));
const { text, missing } = render(entries, artifact);
fs.writeFileSync(OUT, text);
console.log(`[third-party-licenses] ${artifact}: ${entries.length} components -> ${path.relative(ROOT, OUT)}`);
if (missing.length) console.warn(`[third-party-licenses] ${missing.length} without a license file (declared license recorded): ${missing.join(', ')}`);
