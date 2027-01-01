/**
 * A private deployment's people: one row per person, named by their person key. The deployment is ONE row for
 * everyone, so its id tells two people apart no more; and a person's threads are theirs alone, so a row reads
 * nothing and opens nothing.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { AgentPerson } from '@sdk';
import { AgentPeopleList } from '@src/components/assets/editor/agent-profile/AgentPeopleList';

const SHARED = 'deployment-0f8d0356-504f-466c-a0e9-ee2ac90e4a4b';

function person(key: string, extra: Partial<AgentPerson> = {}): AgentPerson {
  return {
    deployment_typeid: SHARED,
    template_deployment_id: SHARED.replace('deployment-', ''),
    project_id: 'p1',
    person_key: key,
    who: key,
    state: 'ready',
    cap_usd_per_day: null,
    allocation_typeid: null,
    ...extra,
  };
}

afterEach(cleanup);

describe('agent people list', () => {
  it('shows one row per person although they all share one deployment', () => {
    render(
      <AgentPeopleList
        people={[
          person('user:bob', { who: 'bob@example.com' }),
          person('user:carol', { who: 'carol@example.com', state: 'paused' }),
        ]}
      />,
    );
    expect(screen.getByTestId('agent-person-user:bob')).toHaveTextContent('bob@example.com');
    expect(screen.getByTestId('agent-person-user:carol')).toHaveTextContent('carol@example.com');
    expect(screen.getByTestId('agent-person-state-user:bob')).toHaveTextContent('Running');
    expect(screen.getByTestId('agent-person-state-user:carol')).toHaveTextContent('Paused');
  });

  it("a row is not a way into the person's threads: nothing to click, no message count", () => {
    render(<AgentPeopleList people={[person('user:bob')]} />);
    const row = screen.getByTestId('agent-person-user:bob');
    expect(row.querySelector('button, a')).toBeNull();
    expect(screen.queryByTestId('agent-person-messages-user:bob')).toBeNull();
  });

  it('says so when nobody has talked to the agent yet', () => {
    render(<AgentPeopleList people={[]} />);
    expect(screen.getByTestId('agent-people-empty')).toBeInTheDocument();
  });
});
