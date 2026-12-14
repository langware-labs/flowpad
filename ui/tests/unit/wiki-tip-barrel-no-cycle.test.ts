import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const UI_SRC = path.resolve(__dirname, '../../src');

function resolveLocalImport(fromFile: string, spec: string): string | null {
  let base: string;
  if (spec.startsWith('@src/')) base = path.join(UI_SRC, spec.slice(5));
  else if (spec.startsWith('@/')) base = path.join(UI_SRC, spec.slice(2));
  else if (spec.startsWith('.')) base = path.resolve(path.dirname(fromFile), spec);
  else return null;

  for (const cand of [base, `${base}.ts`, `${base}.tsx`, path.join(base, 'index.ts'), path.join(base, 'index.tsx')]) {
    if (fs.existsSync(cand) && fs.statSync(cand).isFile()) return cand;
  }
  return null;
}

function collectRuntimeImports(file: string): string[] {
  const src = fs.readFileSync(file, 'utf8');
  const re = /(?:^|\n)\s*(?:import|export)\s+(?!type\b)(?:[\s\S]*?\s+from\s+)?['"]([^'"]+)['"]/g;
  const out: string[] = [];
  let m: RegExpExecArray | null;
  while ((m = re.exec(src))) {
    const resolved = resolveLocalImport(file, m[1]);
    if (resolved && resolved !== file) out.push(resolved);
  }
  return out;
}

// tag: breadcrumb.test.wiki_tip_barrel_no_cycle.rules
describe('wiki-tip barrel avoids circular UI boot cycle', () => {
  it('does not re-export WikiModalRoot or pull AssetEditorRouter into wiki-tip/index.ts', () => {
    const barrel = path.join(UI_SRC, 'components/wiki-tip/index.ts');
    const forbidden = new Set([
      path.join(UI_SRC, 'components/wiki-tip/WikiModalRoot.tsx'),
      path.join(UI_SRC, 'components/assets/editor/AssetEditorRouter.tsx'),
    ]);

    const visited = new Set<string>([barrel]);
    const queue: string[] = [barrel];
    while (queue.length > 0) {
      const cur = queue.shift()!;
      for (const next of collectRuntimeImports(cur)) {
        expect(forbidden.has(next), `${path.relative(UI_SRC, cur)} transitively imports ${path.relative(UI_SRC, next)}`).toBe(false);
        if (!visited.has(next)) {
          visited.add(next);
          queue.push(next);
        }
      }
    }
  });
});
