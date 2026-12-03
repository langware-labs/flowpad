/**
 * The "make an agent" wizard on a help desk: the channel is the desk, so the wizard is its last two steps. Step 2 says
 * which of the desk's two agents this is and what it does; step 3 says where it reaches people, and launches it.
 * The support agent talks to the customer and the team agent works with the team; a desk has one of each.
 */
import { HelpDeskAgentPermissions, HelpDeskAgentSide } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { FileUp, Loader2 } from 'lucide-react';
import { readText } from '@src/components/credentials/FileValueInput';
import { Button } from '@src/components/ui/button';
import { Checkbox } from '@src/components/ui/checkbox';
import { Switch } from '@src/components/ui/switch';
import { Textarea } from '@src/components/ui/textarea';
import { cn } from '@src/lib/utils';

/** What the person chose for a desk agent, as Launch sends it. */
export type DeskAgentChoice = {
  side: HelpDeskAgentSide;
  instructions: string;
  permissions: HelpDeskAgentPermissions;
  email: boolean;
  teamEmail: string;
};

type ChoiceProps = { choice: DeskAgentChoice; change: (patch: Partial<DeskAgentChoice>) => void };

/** Step 2: which agent this is, and what it does. An empty box is the side's default (the backend's). */
export function DeskInstructionsStep({ choice, change, onNext }: ChoiceProps & { onNext: () => void }) {
  const { t } = useLingui();
  const customer = choice.side === HelpDeskAgentSide.CUSTOMER;
  const ideas = customer
    ? [
        t`Thank the customer at once, then follow the ticket.`,
        t`Ask the customer for what the team needs.`,
        t`Close the ticket when the customer confirms.`,
        t`Answer in the customer's language.`,
      ]
    : [
        t`Run /rca on every request.`,
        t`Ask the support agent when you need more from the customer.`,
        t`Post the RCA report for the team.`,
        t`Answer when a teammate tags @agent.`,
      ];
  const byDefault = customer
    ? t`Instructions, in your words. Leave empty for the default: it thanks the customer at once, sends the request and its files to the team, passes the team's questions and answers on, and closes the ticket when the customer confirms it works. If it only looks solved, it marks it solved. It never promises a fix.`
    : t`Instructions, in your words. Leave empty for the default: it never writes to the customer. It looks for the root cause of each request, asks the support agent for anything missing from the customer, reports the likely cause, evidence and suggested fix to the team, and passes the response to the support agent to send.`;
  const roles = [
    {
      side: HelpDeskAgentSide.CUSTOMER,
      title: t`Support agent (customer facing)`,
      hint: t`talks to the customer`,
    },
    {
      side: HelpDeskAgentSide.TEAM,
      title: t`Team agent (internal)`,
      hint: t`works with the team, never talks to the customer`,
    },
  ];

  return (
    <div className="flex flex-col gap-3 text-sm">
      <p className="font-medium">
        <Trans>Which agent is this?</Trans>
      </p>
      <div className="flex flex-col gap-1.5" role="radiogroup" data-testid="desk-agent-role">
        {roles.map((r) => (
          <label key={r.side} className="flex items-center gap-2">
            <input
              type="radio"
              name="desk-agent-role"
              checked={choice.side === r.side}
              disabled={choice.side !== r.side} // the side is the row's: the desk's other agent is set up from its own
              readOnly
              data-testid={`desk-agent-role-${r.side}`}
            />
            <span>{r.title}</span>
            <span className="text-muted-foreground">— {r.hint}</span>
          </label>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">
        <Trans>A desk has one of each. The support agent relays to the team agent.</Trans>
      </p>
      <p className="font-medium">
        <Trans>What should it do?</Trans>
      </p>
      <Textarea
        rows={6}
        value={choice.instructions}
        onChange={(e) => change({ instructions: e.target.value })}
        placeholder={byDefault}
        data-testid="desk-agent-instructions"
      />
      <label className="inline-flex cursor-pointer items-center gap-1.5 self-start rounded border px-3 py-1.5 text-xs focus-within:ring-2 focus-within:ring-ring hover:bg-muted">
        <FileUp className="size-3.5" />
        <Trans>Replace with a file</Trans>
        <input
          type="file"
          accept=".md,.txt,text/*"
          className="sr-only"
          data-testid="desk-agent-file"
          onChange={(e) => {
            const chosen = e.target.files?.[0];
            e.target.value = ''; // The same file, edited, can be picked again.
            if (chosen) void readText(chosen).then((instructions) => change({ instructions }));
          }}
        />
      </label>
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <Trans>Try:</Trans>
        {ideas.map((idea) => (
          <button
            key={idea}
            type="button"
            className={cn(
              'rounded-full border px-3 py-1 text-xs transition-colors',
              choice.instructions === idea
                ? 'border-primary/50 bg-primary/10 text-primary'
                : 'border-border bg-secondary text-foreground hover:bg-accent',
            )}
            onClick={() => change({ instructions: idea })}
          >
            {idea}
          </button>
        ))}
      </div>
      <div className="flex items-center gap-2">
        <Button data-testid="desk-agent-next" onClick={onNext}>
          <Trans>Next</Trans>
        </Button>
      </div>
    </div>
  );
}

/** Step 3: where it reaches people (its desk conversation always; email when chosen), then Launch. */
export function DeskLaunchStep({
  choice,
  change,
  deskName,
  teamEmails,
  launching,
  onBack,
  onLaunch,
}: ChoiceProps & {
  deskName: string;
  /** The account emails of the desk's team: the only addresses the hub takes for the report. */
  teamEmails: string[];
  launching: boolean;
  onBack: () => void;
  onLaunch: () => void;
}) {
  const { t } = useLingui();
  const customer = choice.side === HelpDeskAgentSide.CUSTOMER;
  const auto = choice.permissions === HelpDeskAgentPermissions.AUTO;
  const needsAddress = !customer && choice.email && !choice.teamEmail.trim();

  return (
    <div className="flex flex-col gap-3 text-sm">
      {customer && (
        <p className="text-muted-foreground">
          <Trans>
            Replies on its own while nobody on the team has picked the ticket up; once a person does, it goes quiet.
          </Trans>
        </p>
      )}
      <p className="font-medium">
        {customer ? <Trans>Where does it reach customers?</Trans> : <Trans>Where does it talk to the team?</Trans>}
      </p>
      <label className="flex items-center gap-2">
        <Checkbox checked disabled />
        <span>{customer ? <Trans>Help desk conversation</Trans> : <Trans>Internal conversation</Trans>}</span>
        <span className="text-muted-foreground">
          {customer ? (
            <Trans>— the ticket on {deskName}; always on</Trans>
          ) : (
            <Trans>— the ticket's team side; always on</Trans>
          )}
        </span>
      </label>
      <label className="flex cursor-pointer items-center gap-2">
        <Checkbox
          checked={choice.email}
          onCheckedChange={(on) => change({ email: on === true })}
          data-testid="desk-agent-email"
        />
        <span>
          <Trans>Email</Trans>
        </span>
        <span className="text-muted-foreground">
          {customer ? (
            <Trans>— replies by email to customers who wrote by email</Trans>
          ) : (
            <Trans>— emails the report to someone on the desk's team, at their account email</Trans>
          )}
        </span>
      </label>
      {!customer && choice.email && (
        <select
          className="ml-6 h-9 max-w-sm rounded-md border border-border bg-background px-2 text-sm"
          value={choice.teamEmail}
          onChange={(e) => change({ teamEmail: e.target.value })}
          aria-label={t`Team member`}
          data-testid="desk-agent-team-email"
        >
          <option value="">{t`Choose a team member`}</option>
          {teamEmails.map((email) => (
            <option key={email} value={email}>
              {email}
            </option>
          ))}
        </select>
      )}
      {customer ? (
        <p className="text-xs text-muted-foreground" data-testid="desk-agent-limits">
          <Trans>It can only pass requests to the team, end its ticket and read the files sent with it.</Trans>
        </p>
      ) : (
        <>
          <label className="flex items-center gap-2">
            <Switch
              checked={auto}
              onCheckedChange={(on) =>
                change({ permissions: on ? HelpDeskAgentPermissions.AUTO : HelpDeskAgentPermissions.SKIP })
              }
              data-testid="desk-agent-auto-mode"
            />
            <Trans>Auto mode</Trans>
          </label>
          <p className="text-xs text-muted-foreground">
            {auto ? (
              <Trans>Some risky actions are blocked. This does not fully protect the computer.</Trans>
            ) : (
              <Trans>Off: every action runs without asking (dangerously skip permissions).</Trans>
            )}
          </p>
        </>
      )}
      <div className="flex items-center gap-2">
        <Button variant="secondary" onClick={onBack}>
          ← <Trans>Back</Trans>
        </Button>
        <Button disabled={launching || needsAddress} onClick={onLaunch} data-testid="desk-agent-launch">
          {launching && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
          <Trans>Launch agent</Trans>
        </Button>
      </div>
    </div>
  );
}
