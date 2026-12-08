import { Trans, useLingui } from '@lingui/react/macro';
import type { AgentPerson } from '@sdk';
import { cn } from '@src/lib/utils';

/**
 * One person's row: who, their machine's state, and their cap. A private deployment is ONE row for everyone, so a
 * person is named by their `person_key`; what they said to the agent is theirs alone — the owner has no way in.
 */
function PersonRow({ person }: { person: AgentPerson }) {
  const { t } = useLingui();
  const id = person.person_key;
  const machine = person.state.toLowerCase();
  const running = machine === 'ready' || machine === 'running';
  const state = running
    ? { text: t`Running`, tone: 'bg-green-500' }
    : machine === 'paused'
      ? { text: t`Paused · wakes on next message`, tone: 'bg-amber-500' }
      : machine === 'not_started'
        ? { text: t`Not started · starts on first message`, tone: 'bg-muted-foreground' }
        : { text: person.state, tone: 'bg-muted-foreground' };
  return (
    <li
      className="grid grid-cols-[1.6fr_1.4fr_auto] items-center gap-3 px-3 py-2 text-sm"
      data-testid={`agent-person-${id}`}
    >
      <span className="min-w-0 truncate">{person.who}</span>
      <span
        className="flex items-center gap-1.5 text-xs text-muted-foreground"
        data-testid={`agent-person-state-${id}`}
      >
        <span className={cn('size-2 rounded-full', state.tone)} />
        {state.text}
      </span>
      <span className="text-end text-xs text-muted-foreground" data-testid={`agent-person-cap-${id}`}>
        {person.cap_usd_per_day != null ? t`$${person.cap_usd_per_day}/day` : t`owner default`}
      </span>
    </li>
  );
}

/**
 * A private deployment's people, on the agent's Deployments tab: one row per person who has talked to the agent,
 * each with their own machine. Read from `agent/<id>/channels` (`people`), which only the provider may read.
 */
export function AgentPeopleList({ people }: { people: AgentPerson[] }) {
  return (
    <div className="flex flex-col gap-1.5" data-testid="agent-people">
      <h3 className="text-xs font-semibold text-muted-foreground">
        <Trans>Private · one machine per person</Trans>
      </h3>
      {people.length === 0 ? (
        <span className="text-xs text-muted-foreground" data-testid="agent-people-empty">
          <Trans>Nobody has talked to it yet — each person gets their own machine on their first message.</Trans>
        </span>
      ) : (
        <ul className="flex flex-col divide-y rounded-md border">
          {people.map((person) => (
            <PersonRow key={person.person_key} person={person} />
          ))}
        </ul>
      )}
    </div>
  );
}
