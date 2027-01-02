/** Run a received skill (`useRunReceivedSkill`): a new session, the skill installed in its project, then run by NAME. */
import { renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { MessageAttachment, TypeId } from '@sdk';

const h = vi.hoisted(() => ({
  start: vi.fn(),
  process: { id: 'proc-1', project_id: 'proj-1', prompt: vi.fn(async () => undefined), delete: vi.fn(async () => undefined) },
  enterVibe: vi.fn(),
  error: vi.fn(),
}));
vi.mock('@src/components/workers/context-worker', () => ({ startContextWorker: h.start }));
vi.mock('@src/components/agents/use-agent-launcher', () => ({ prepareAgentSession: async () => h.process }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: { enterVibe: h.enterVibe } }) }));
vi.mock('@src/notifications', () => ({ notify: { error: h.error } }));

import { useRunReceivedSkill } from '@src/components/conversation/asset-review/useRunReceivedSkill';

const typeId = new TypeId(MessageAttachment.type, '11111111-1111-4111-8111-111111111111');
const attachment = (over = {}) => ({ typeId, installed: false, name: 'find-it', install: vi.fn(async () => undefined), ...over });
const run = (skill: ReturnType<typeof attachment>, prompt?: string) =>
  renderHook(() => useRunReceivedSkill()).result.current(skill as never, prompt);

beforeEach(() => {
  vi.clearAllMocks();
  h.start.mockResolvedValue({ status: 'started', process_id: 'proc-1' });
});

it('installs it in the project of the session, then runs it', async () => {
  const skill = attachment();
  await run(skill, 'find shoes');
  expect(h.start).toHaveBeenCalledWith(typeId, expect.objectContaining({ fresh: true, canSkip: false }));
  expect(skill.install).toHaveBeenCalledWith('project', 'proj-1');
  expect(h.enterVibe).toHaveBeenCalledWith({ processId: 'proc-1' });
  expect(h.process.prompt).toHaveBeenCalledWith('use the skill find-it in order to:\nfind shoes');
  expect(skill.install.mock.invocationCallOrder[0]).toBeLessThan(h.process.prompt.mock.invocationCallOrder[0]);
});

it('does not install it twice', async () => {
  const skill = attachment({ installed: true });
  await run(skill);
  expect(skill.install).not.toHaveBeenCalled();
  expect(h.process.prompt).toHaveBeenCalledWith('run the skill find-it');
});

it('leaves no empty session when it cannot be installed', async () => {
  await run(attachment({ install: vi.fn(async () => Promise.reject(new Error('a skill of that name is there'))) }));
  expect(h.process.delete).toHaveBeenCalledOnce();
  expect(h.enterVibe).not.toHaveBeenCalled();
  expect(h.error).toHaveBeenCalledOnce();
});

it('does nothing when no project was picked', async () => {
  h.start.mockResolvedValue(null);
  await run(attachment());
  expect(h.process.prompt).not.toHaveBeenCalled();
  expect(h.error).not.toHaveBeenCalled();
});
