/**
 * Setting up one of a desk's optional agents, from its Support agent / Team agent row: what it does (with a few ideas
 * to start from), then whether its answers wait for the team, then Launch. The channel is the desk and the side comes
 * from the row -- the person never picks either. Launch makes the agent, gives it the desk (its source says the side
 * and that it replies to untaken and tagged tickets) and runs it, each on its own deployment on this computer.
 */
import { createHelpDeskAgent, HelpDeskAgentPermissions, HelpDeskAgentSide } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { FileUp, Loader2 } from 'lucide-react';
import { useState } from 'react';
import { readText } from '@src/components/credentials/FileValueInput';
import { Button } from '@src/components/ui/button';
import { Dialog } from '@src/components/ui/dialog';
import { SteppedDialogContent } from '@src/components/ui/stepped-dialog';
import { Switch } from '@src/components/ui/switch';
import { Textarea } from '@src/components/ui/textarea';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

/** The dialog's two steps. */
enum SetupStep {
  WHAT = 'what',
  LAUNCH = 'launch',
}

export function HelpDeskAgentDialog({
  deskId,
  deskName,
  side,
  onOpenChange,
  onSettled,
}: {
  deskId: string;
  deskName: string;
  side: HelpDeskAgentSide;
  onOpenChange: (open: boolean) => void;
  /** After every Launch, also a failed one: a launch can fail after the agent was made, so the desk is read again. */
  onSettled: () => void;
}) {
  const { t } = useLingui();
  const [step, setStep] = useState<SetupStep>(SetupStep.WHAT);
  const [instructions, setInstructions] = useState('');
  const [launching, setLaunching] = useState(false);
  const [auto, setAuto] = useState(false);
  const customer = side === HelpDeskAgentSide.CUSTOMER;
  const title = customer ? t`Support agent (customer facing)` : t`Team agent (internal)`;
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

  // What an empty box means, in words; the instructions themselves are the backend's (`DEFAULT_INSTRUCTIONS`).
  const byDefault = customer
    ? t`Instructions, in your words. Leave empty for the default: it thanks the customer at once, sends the request and its files to the team, passes the team's questions and answers on, and closes the ticket when the customer confirms it works. If it only looks solved, it marks it solved. It never promises a fix.`
    : t`Instructions, in your words. Leave empty for the default: it never writes to the customer. It looks for the root cause of each request, asks the support agent for anything missing from the customer, reports the likely cause, evidence and suggested fix to the team, and passes the response to the support agent to send.`;

  const launch = async () => {
    setLaunching(true);
    try {
      await createHelpDeskAgent(
        {
          desk_project_id: deskId,
          side,
          instructions,
          permissions: auto ? HelpDeskAgentPermissions.AUTO : HelpDeskAgentPermissions.SKIP,
        },
        deskName,
      );
      onOpenChange(false);
    } catch (e: unknown) {
      notify.error({ title: t`Could not launch the agent`, message: errorMessage(e, ''), forceToast: true });
    } finally {
      setLaunching(false);
      onSettled();
    }
  };

  const crumbs =
    step === SetupStep.WHAT
      ? [{ label: title }, { label: t`What it does` }]
      : [{ label: title }, { label: t`What it does`, onClick: () => setStep(SetupStep.WHAT) }, { label: t`Launch` }];

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <SteppedDialogContent
        crumbs={crumbs}
        data-testid="help-desk-agent-dialog"
        footer={
          step === SetupStep.WHAT ? (
            <Button onClick={() => setStep(SetupStep.LAUNCH)} data-testid="help-desk-agent-next">
              <Trans>Next</Trans>
            </Button>
          ) : (
            <>
              <Button variant="outline" onClick={() => setStep(SetupStep.WHAT)}>
                <Trans>← Back</Trans>
              </Button>
              <Button disabled={launching} onClick={() => void launch()} data-testid="help-desk-agent-launch">
                {launching && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
                <Trans>Launch agent</Trans>
              </Button>
            </>
          )
        }
      >
        {step === SetupStep.WHAT ? (
          <div className="flex flex-col gap-3 text-sm">
            <p className="text-muted-foreground">
              <Trans>Channel: Help desk · {deskName}</Trans>
            </p>
            <p className="text-muted-foreground">
              {customer ? (
                <Trans>On the customer side: makes sure the team has everything it needs from the customer.</Trans>
              ) : (
                <Trans>On the team side: writes a first root-cause analysis for a team member to review.</Trans>
              )}
            </p>
            <Textarea
              rows={8}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder={byDefault}
              data-testid="help-desk-agent-instructions"
            />
            <label className="inline-flex cursor-pointer items-center gap-1.5 self-start rounded border px-3 py-1.5 text-xs focus-within:ring-2 focus-within:ring-ring hover:bg-muted">
              <FileUp className="size-3.5" />
              <Trans>Replace with a file</Trans>
              <input
                type="file"
                accept=".md,.txt,text/*"
                className="sr-only"
                data-testid="help-desk-agent-file"
                onChange={(e) => {
                  const chosen = e.target.files?.[0];
                  e.target.value = ''; // The same file, edited, can be picked again.
                  if (chosen) void readText(chosen).then(setInstructions);
                }}
              />
            </label>
            <div className="flex flex-wrap items-center gap-2" data-testid="help-desk-agent-ideas">
              <span className="text-xs text-muted-foreground">
                <Trans>Try:</Trans>
              </span>
              {ideas.map((idea) => (
                <Button key={idea} size="sm" variant="secondary" onClick={() => setInstructions(idea)}>
                  {idea}
                </Button>
              ))}
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            <p className="text-sm text-muted-foreground">
              {customer ? (
                <Trans>
                  It answers customers while nobody on the team has picked the ticket up. It runs on this computer, so
                  it answers only while this computer is on.
                </Trans>
              ) : (
                <Trans>It writes to the team only, never to the customer. It runs on this computer.</Trans>
              )}
            </p>
            {customer ? (
              <p className="text-xs text-muted-foreground" data-testid="help-desk-agent-limits">
                <Trans>It can only pass requests to the team, end its ticket and read the files sent with it.</Trans>
              </p>
            ) : (
              <>
                <label className="flex items-center gap-2 text-sm">
                  <Switch checked={auto} onCheckedChange={setAuto} data-testid="help-desk-agent-auto-mode" />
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
          </div>
        )}
      </SteppedDialogContent>
    </Dialog>
  );
}
