/**
 * Tags are built in layers, each on the ones under it: the TS SDK, its hook, the quick edit, then the places that
 * show it. (The Python half: `TAG_LAYERS` in tests/unit/test_layer_imports.py.)
 */
import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';

const ROOT = resolve(__dirname, '../../..');
const QUICK = 'ui/src/components/tags/quick';
const imports = (file: string) =>
  [...readFileSync(resolve(ROOT, file), 'utf8').matchAll(/from '([^']+)'|^import '([^']+)'/gm)].map(
    (m) => m[1] ?? m[2],
  );

it('the SDK and its hook know nothing of the app', () => {
  const files = [
    'ts_sdk/src/entities/tag.ts',
    'ts_sdk/src/react/hooks/use-tags.ts',
    'ts_sdk/src/react/hooks/use-follow-rows.ts',
  ];
  expect(files.flatMap(imports).filter((from) => from.startsWith('@src'))).toEqual([]);
  expect(imports(files[0]).filter((from) => from.includes('react'))).toEqual([]);
});

it('the quick edit knows nothing of the places that show it', () => {
  // All it may use of the app: the look of a tag, and controls and icons that know nothing of tags.
  const under = /^(\.\/|\.\.\/tag-chip$|@src\/(lib|components\/(ui|icons|graph-view\/icons))\/)/;
  const files = readdirSync(resolve(ROOT, QUICK));
  const above = files
    .filter((file) => /\.tsx?$/.test(file))
    .flatMap((file) => imports(`${QUICK}/${file}`))
    .filter((from) => /^(\.|@src)/.test(from) && !under.test(from));
  expect(above).toEqual([]);
  // Nor does its stylesheet name one of their classes (`tb-`: the tag browser's).
  const css = files
    .filter((file) => file.endsWith('.css'))
    .map((file) => readFileSync(resolve(ROOT, QUICK, file), 'utf8'));
  expect(css.join('').match(/\.(tb-|tag-browser|stream-inbox|fence-|milkdown)[\w-]*/g)).toBeNull();
});
