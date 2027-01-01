import { useEffect, useRef, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { type DataSource, type SetupNeed, type SetupNodeResult, type SetupTreeResult } from '@sdk';
import { Loader2 } from 'lucide-react';
import { errorMessage } from '@src/lib/error-message';
import { useProviderSignIn } from '@src/components/oauth/use-provider-sign-in';
import { Button } from '@src/components/ui/button';
import { Dialog } from '@src/components/ui/dialog';
import { SteppedDialogContent } from '@src/components/ui/stepped-dialog';
import { useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { AskForm } from '@src/components/ask/AskForm';
import { useSourceSetupRun } from '@src/components/project-setup/use-setup-run';
import { SetupTreeView } from '@src/components/project-setup/SetupTreeView';
import { useSourceSetupStore } from './source-setup-store';

/**
 * Set up ONE data source — the Setup button of a source that says "Setup required", for every driver.
 *
 * The run is the source's own node of its project's setup tree (`POST data_source/<id>/setup`): what its
 * driver needs (a connection to grant, credential values to type), then the driver's setup stages, or
 * Verify when it declares none. Nothing here knows a driver — the tree is derived from what the driver
 * declares. It starts on open (a run already going is joined), draws each question in place, and closes itself
 * once the run it followed ends with everything set up: the server is already reading the source, and what it
 * brings shows on the page behind.
 */
export function SourceSetupDialog({ source, onClose }: { source: DataSource; onClose: () => void }) {
  const { t } = useLingui();
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <SteppedDialogContent
        data-testid="source-setup-dialog"
        crumbs={[{ label: source.name || source.provider }, { label: t`Setup` }]}
      >
        <SourceSetupPanel source={source} onDone={onClose} />
      </SteppedDialogContent>
    </Dialog>
  );
}

/** The one mount of the dialog (`App`): whatever source `openSourceSetup()` was last called with. */
export function SourceSetupDialogRoot() {
  const { payload, setOpen } = useSourceSetupStore();
  // Closing clears the payload, so a mounted dialog is an open one.
  return payload && <SourceSetupDialog source={payload.source} onClose={() => setOpen(false)} />;
}

/** The first pending sign-in. Older setup trees omit the scope group from the node id. */
export function pendingConnection(
  tree: SetupTreeResult | null,
  needs: SetupNeed[] = [],
): { nodeId: string; provider: string; title: string; why: string; group: string } | null {
  const walk = (node: SetupNodeResult | null): SetupNodeResult | null => {
    if (!node) return null;
    for (const child of node.children) {
      const found = walk(child);
      if (found) return found;
    }
    return node.id.startsWith('connection:') && node.state !== 'done' && node.state !== 'skipped' ? node : null;
  };
  const node = walk(tree?.root ?? null);
  if (!node) return null;
  const [, provider, group] = node.id.split(':');
  // The source names the sign-in it waits on (`setup_needs`); the node's label is only the fallback.
  const need = needs.find((n) => n.name === provider && (!group || n.group === group));
  const title = need?.title || node.label.replace(/ sign-in$/, '') || provider;
  return { nodeId: node.id, provider, title, why: need?.why ?? '', group: group ?? need?.group ?? '' };
}

/**
 * Set up one source in place: a question it is waiting on (a sign-in, or a value) drawn first, then its tree.
 * `lead`: say what the person is looking at — the add dialog's "X is added. It needs one thing from you…".
 */
export function SourceSetupPanel({
  source,
  onDone,
  lead = false,
}: {
  source: DataSource;
  /** The run this screen watched ended with everything set up. */
  onDone: () => void;
  lead?: boolean;
}) {
  const { t } = useLingui();
  const setup = useSourceSetupRun(source, (ended) => {
    if (ended?.state === 'done') onDone();
  });
  const { start, running, tree } = setup;
  // Why the run could not even start (a source no project holds) — the server's own sentence.
  const [refused, setRefused] = useState('');
  const begun = useRef(false);

  const begin = () => {
    setRefused('');
    void start().catch((e: unknown) => setRefused(errorMessage(e, t`Setup could not start.`)));
  };

  useEffect(() => {
    if (begun.current) return;
    begun.current = true;
    begin();
    // Once per open: `begin` is rebuilt every render and must not restart the run.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const stopped = !running && !setup.starting && tree !== null && tree.state !== 'done';
  const checking = checkingSelf(tree);
  // While a question is open the tree can only be the last run's (its nodes read set up while this run still
  // asks) — the question is what the person looks at. While the source's own check runs, the running line says
  // it all — the tree would only repeat it.
  const showTree = !(running && checking) && !setup.questionId;
  // A sign-in the run stopped on: the person signs in HERE, in their browser; the run only checked it.
  const signIn = !running && !setup.starting ? pendingConnection(tree, source.setup_needs) : null;
  const name = source.name || source.provider;
  // The grant landed (code flow, device flow, or a grant the hub already held): set up again — the
  // connection now checks out and the walk goes on to the source's own Verify.
  const { specFor } = useSourceSpecs();
  // A provider may have several sign-ins (Google's calendar is not its Drive): the driver names the one it reads
  // through, and what the flow ends with is checked against that one.
  const group = specFor(source.provider)?.signIn().group;
  const {
    connecting,
    signIn: connect,
    cancel,
  } = useProviderSignIn(signIn?.provider ?? '', {
    onGranted: begin,
    onError: (e) => setRefused(errorMessage(e, t`Could not start the ${signIn?.title ?? ''} sign-in.`)),
    listen: !!signIn,
    source: source.id,
    // A refused sign-in names its own group (`setup_needs`); else the one the driver reads through.
    group: signIn?.group || (typeof group === 'string' ? group : ''),
  });
  // Several accounts are signed in and the source is tied to none: the person says which, then setup goes on.
  const account =
    !running && !setup.starting && !signIn
      ? (source.setup_needs ?? []).find((n) => n.state === 'choose_account' && n.accounts?.length)
      : undefined;
  const chooseAccount = async (address: string) => {
    try {
      await source.setConnectionAccount(address);
      begin();
    } catch (e) {
      setRefused(errorMessage(e, t`Could not choose the account.`));
    }
  };

  return (
    <div className="flex min-h-full flex-col gap-4" data-testid="source-setup-panel">
      {lead && (
        <p className="text-sm text-foreground" data-testid="source-setup-lead">
          {signIn ? (
            <Trans>
              {name} is added. It needs <span className="font-medium">one thing from you</span> before it can start.
            </Trans>
          ) : (
            <Trans>{name} is added. Setting it up…</Trans>
          )}
        </p>
      )}
      {signIn && (
        <div className="rounded border p-3" data-testid="source-setup-sign-in">
          <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-1">
              <h1 className="text-base font-medium">
                <Trans>Sign in to {signIn.title}</Trans>
              </h1>
              <p className="text-sm text-muted-foreground">
                {signIn.why ? (
                  <Trans>{signIn.why} You stay signed in.</Trans>
                ) : (
                  <Trans>
                    So {name} can use your {signIn.title} account. You stay signed in.
                  </Trans>
                )}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <Button onClick={() => void connect()} disabled={connecting} data-testid="source-setup-connect">
                <Trans>Connect {signIn.title}</Trans>
              </Button>
              {connecting && (
                <>
                  <Button variant="outline" onClick={cancel} data-testid="source-setup-cancel">
                    <Trans>Cancel</Trans>
                  </Button>
                  <span className="flex items-center gap-2 text-sm text-muted-foreground">
                    <Loader2 className="size-4 animate-spin" />
                    <Trans>Waiting for you to approve on {signIn.title}…</Trans>
                  </span>
                </>
              )}
            </div>
          </div>
        </div>
      )}
      {account && (
        <div className="flex flex-col gap-3 rounded border p-3" data-testid="source-setup-account">
          <div className="flex flex-col gap-1">
            <h1 className="text-base font-medium">
              <Trans>Which {account.title} account?</Trans>
            </h1>
            <p className="text-sm text-muted-foreground">
              <Trans>Several are signed in. {name} reads one of them.</Trans>
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {(account.accounts ?? []).map((address) => (
              <Button
                key={address}
                variant="outline"
                onClick={() => void chooseAccount(address)}
                data-testid={`source-setup-account-${address}`}
              >
                {address}
              </Button>
            ))}
          </div>
        </div>
      )}
      {refused && (
        <p
          className="rounded border-l-2 border-red-500 bg-red-500/15 px-3 py-2 text-sm text-foreground"
          data-testid="source-setup-refused"
        >
          {refused}
        </p>
      )}
      {setup.questionId && (
        <div className="rounded border p-3" data-testid="source-setup-question">
          <AskForm
            questionId={setup.questionId}
            showOp={false}
            onSettled={setup.settleQuestion}
            verifyWith={(step, values) => source.step(step, { probe: true, values })}
          />
        </div>
      )}
      {showTree && <SetupTreeView tree={tree} waiting={signIn?.nodeId ?? ''} />}
      {!signIn && (
        // Always there and held at the bottom, so nothing moves when a run starts or ends.
        <div className="mt-auto flex items-center gap-3">
          {!setup.questionId && (
            <Button data-testid="source-setup-retry" onClick={begin} disabled={!stopped && !refused}>
              <Trans>Set up again</Trans>
            </Button>
          )}
          {(running || setup.starting) && (
            // Clipped: the turning icon's corners reach past the row, which made the dialog body scrollable on and off.
            <div
              className="flex items-center gap-2 overflow-hidden text-sm text-muted-foreground"
              data-testid="source-setup-running"
            >
              <Loader2 className="size-4 animate-spin" />
              {checking ? <Trans>Checking the sign-in…</Trans> : <Trans>Setting things up</Trans>}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** The source's own check is what runs now: everything it needs is set up, and its node is running. */
export function checkingSelf(tree: SetupTreeResult | null): boolean {
  const root = tree?.root;
  return (
    !!root &&
    root.state === 'running' &&
    root.children.every((child) => child.state === 'done' || child.state === 'skipped')
  );
}
