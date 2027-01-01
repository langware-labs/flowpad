// node --test scripts/third-party-licenses.test.js  (run by tests/unit/test_third_party_licenses.py)
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { upstreamText, render, sameCredits, missingExitCode, UPSTREAM, UPSTREAM_DIR } = require('./third-party-licenses.js');

const npm = (name, version, dir = os.tmpdir()) => ({ source: 'npm', name, version, license: 'MIT', dir });
const emptyDir = () => fs.mkdtempSync(path.join(os.tmpdir(), 'tpl-'));

test('an exact package name resolves only for its verified version', () => {
  assert.equal(upstreamText(npm('input-otp', '1.4.2')).file, 'input-otp.txt');
  assert.equal(upstreamText(npm('input-otp', '1.4.3')), null);
  assert.equal(upstreamText(npm('input-otp-extra', '1.4.2')), null);
});

test('a prefix entry applies to every matching package, per version', () => {
  assert.equal(upstreamText(npm('@radix-ui/react-id', '1.0.0')).file, 'radix-ui-primitives.txt');
  assert.equal(upstreamText(npm('@radix-ui/react-id', '1.1.1')).file, 'radix-ui-primitives.txt');
  assert.equal(upstreamText(npm('micromark-util-chunked', '1.1.0')).file, 'micromark.txt');
  assert.equal(upstreamText(npm('micromark', '3.2.0')).file, 'micromark.txt');
  assert.equal(upstreamText(npm('micromark', '4.0.2')), null);
  assert.equal(upstreamText({ ...npm('@radix-ui/react-id', '1.1.1'), source: 'crates.io' }), null);
});

test('every index entry names an existing text and a source for each version', () => {
  for (const entry of UPSTREAM) {
    assert.ok(fs.existsSync(path.join(UPSTREAM_DIR, entry.file)), entry.file);
    for (const [key, v] of Object.entries(entry.versions)) {
      assert.ok(key.lastIndexOf('@') > 0, key);
      assert.ok(upstreamText(npm(key.slice(0, key.lastIndexOf('@')), key.slice(key.lastIndexOf('@') + 1))), `${key} does not match ${entry.match}`);
      assert.ok(v.source || v.note, `${key} has neither a source nor a note`);
    }
  }
});

test('the upstream text is rendered with its source and note', () => {
  const { text, missing } = render([npm('lazy-val', '1.0.5', emptyDir()), npm('dagre-d3-es', '7.0.10', emptyDir())], 'electron');
  assert.deepEqual(missing, []);
  assert.match(text, /From the upstream repository: none published\nNote: No license file and no copyright notice/);
  assert.match(text, /github\.com\/tbo47\/dagre-es\/blob\/6fcb947af659adc9cbb4d50b3d6e7530f2367c89\/LICENSE\.md/);
  assert.doesNotMatch(text, /Copyright \(c\) Vladimir Krivosheev/);
});

test('a package without any license text is missing and fails the build', () => {
  const { text, missing } = render([npm('no-such-package', '1.0.0', emptyDir())], 'wheel');
  assert.deepEqual(missing, ['no-such-package@1.0.0']);
  assert.match(text, /ships no license file\. Declared license: MIT/);
  const error = console.error;
  console.error = () => {};
  try {
    assert.equal(missingExitCode(missing), 1);
  } finally {
    console.error = error;
  }
  assert.equal(missingExitCode([]), 0);
});

test('a shipped license file wins over the upstream text', () => {
  const dir = emptyDir();
  fs.writeFileSync(path.join(dir, 'LICENSE'), 'shipped text\n');
  const { text, missing } = render([npm('input-otp', '1.4.2', dir)], 'wheel');
  assert.deepEqual(missing, []);
  assert.match(text, /shipped text/);
  assert.doesNotMatch(text, /From the upstream repository/);
});

test('the texts of fonts and code a package carries are included, and do not count as its own license', () => {
  const dir = emptyDir();
  fs.mkdirSync(path.join(dir, 'licenses'));
  fs.writeFileSync(path.join(dir, 'THIRD_PARTY_NOTICES.md'), 'bundled code text\n');
  fs.writeFileSync(path.join(dir, 'licenses', 'OFL-Carlito.txt'), 'font text\n');
  assert.deepEqual(render([npm('some-fonts', '1.0.0', dir)], 'wheel').missing, ['some-fonts@1.0.0']);
  fs.writeFileSync(path.join(dir, 'LICENSE'), 'package text\n');
  const { text, missing } = render([npm('some-fonts', '1.0.0', dir)], 'wheel');
  assert.deepEqual(missing, []);
  assert.match(text, /package text[\s\S]*bundled code text/);
  assert.match(text, /licenses\/OFL-Carlito\.txt\n-+\nfont text/);
});

test('the launcher file names the launcher and lists Rust crates', () => {
  const dir = emptyDir();
  fs.writeFileSync(path.join(dir, 'LICENSE-MIT'), 'crate text\n');
  const { text, missing } = render([{ source: 'crates.io', name: 'demo', version: '1.2.3', license: 'MIT', dir }], 'launcher');
  assert.deepEqual(missing, []);
  assert.match(text, /Bundled dependencies of the FlowPad Windows launcher \(Flowpad-Setup\.exe\)\./);
  assert.match(text, /demo 1\.2\.3 {2}\(crates\.io\)\nLicense: MIT\n-+\nLICENSE-MIT/);
});

test('Chromium credits must be identical for every macOS architecture', () => {
  const big = Buffer.alloc(2e6, 'a');
  assert.equal(sameCredits({ arm64: big, x64: Buffer.from(big) }), big);
  assert.throws(() => sameCredits({ arm64: big, x64: Buffer.alloc(2e6, 'b') }), /differs for x64/);
  assert.throws(() => sameCredits({ arm64: Buffer.from('tiny'), x64: Buffer.from('tiny') }), /unexpectedly small/);
});
