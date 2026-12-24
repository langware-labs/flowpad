import { type ActionInfo, dataManager, Tag } from '@sdk';
import { afterEach, describe, expect, it, vi } from 'vitest';

const TAG_ID = '11111111-1111-4111-8111-111111111111';
const PROJECT_ID = '22222222-2222-4222-8222-222222222222';
const BLOCK = { statements: [{ text: 'A machine has one id.' }] };

afterEach(() => vi.restoreAllMocks());

describe('Tag statements', () => {
  it('reads, puts and drops through the tag entity, sending back the revision it read', async () => {
    const call = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ revision: 'sha256:1' } as never);
    const tag = new Tag({ id: TAG_ID, name: 'machines' });

    const read = await tag.statements(PROJECT_ID);
    await tag.putStatements(PROJECT_ID, BLOCK, read.revision);
    await tag.dropStatements(PROJECT_ID, read.revision);

    const sent = call.mock.calls.map(([action]) => action as ActionInfo);
    expect(sent.map((a) => [a.method, a.name, a.targetEntity?.id])).toEqual([
      ['GET', 'statements', TAG_ID],
      ['POST', 'put-statements', TAG_ID],
      ['POST', 'drop-statements', TAG_ID],
    ]);
    expect(sent[0].queryParameters).toEqual({ project_id: PROJECT_ID });
    expect(sent[1].bodyParameters).toEqual({
      project_id: PROJECT_ID,
      block: BLOCK,
      kind: 'statements',
      expected_revision: 'sha256:1',
    });
    expect(sent[2].bodyParameters).toEqual({ project_id: PROJECT_ID, expected_revision: 'sha256:1' });
  });
});
