/**
 * One document = one tab, however it is addressed.
 *
 * `flow show file <path>` answers a PATH target while the file has no record and
 * an ENTITY target once it has one. Opening the path tab is what creates the
 * record, so: show → open → show used to leave two tabs for the same file.
 *
 * Real backend, real WS. Enters where the app does: `proc.show()` → `on_show` →
 * `dockForDisplayTarget` → `presentDockTab` (the body of `useShowTargetListener`).
 */

import { AgenticProcess, Project, systemTools, Tab, type ShowTarget } from '@sdk';
import { dockForDisplayTarget } from '@src/navigation/display-target-pointer';
import { presentDockTab } from '@src/navigation/present-dock-tab';
import { afterEach, expect, it } from 'vitest';
import { purgeTracked, trackForCleanup } from '../_cleanup';
import { apiTestSetup, getTestSignupInfo } from '../utils/test-utils';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

let workdir: string | null = null;
let opened: Tab[] = [];

afterEach(async () => {
  await Tab.closeManyByIds(opened.map((t) => t.id));
  await purgeTracked();
  if (workdir) fs.rmSync(workdir, { recursive: true, force: true });
  workdir = null;
  opened = [];
});

it('showing a file again after it was opened lands on the tab it already has', async (ctx: any) => {
  await apiTestSetup(getTestSignupInfo(), ctx.task.name);
  workdir = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'show-one-tab-')));
  const project = trackForCleanup(
    await new Project({ name: `show-one-tab-${Date.now()}`, fs_storage_mount_path: workdir }).save([]),
  );
  const file = path.join(workdir, 'reports', 'final', 'response.md');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, '# response\n');

  const proc = await new AgenticProcess({ workdir, pty_mode: false, project_id: project.id }).save([]);
  await proc.watch();

  /** What the show listener does with one `flow show file`. */
  const show = async (): Promise<string> => {
    const shown = new Promise<ShowTarget>((resolve) => {
      const off = proc.onShow((target) => {
        off();
        resolve(target);
      });
    });
    await proc.show({ path: file });
    const target = await shown;
    await presentDockTab(dockForDisplayTarget(target)!, { projectId: project.id });
    return String(target.kind);
  };

  const first = await show();
  const record = await systemTools.resolveByPath(file); // what opening the path tab calls
  const second = await show();

  opened = (await Tab.listAll()).filter((t) => t.pointer.includes(file) || t.target_id === record?.id);
  expect({ kinds: [first, second], tabs: opened.map((t) => JSON.parse(t.pointer).pointer) }).toEqual({
    kinds: ['vfs', 'entity'],
    tabs: [expect.any(String)],
  });
}, 30_000); // do not increase timeout without approval
