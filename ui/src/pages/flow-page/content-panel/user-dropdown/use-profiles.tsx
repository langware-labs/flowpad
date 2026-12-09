import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { initialsFromLabel } from '@src/components/conversation/participant-display';
import { profiles, type FlowpadProfile } from '@sdk/services/profiles';
import { Check, Loader2, Pencil, Plus } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

/** How often the dialog asks whether the browser sign-in of a new profile has finished. */
const SIGN_IN_POLL_MS = 1500;

type Adding =
  | { step: 'starting' }
  | { step: 'waiting'; instance: string }
  | { step: 'duplicate'; email: string | null }
  | { step: 'failed'; message: string };

/** Leave this profile's page for another profile's: a different backend, so a full load. */
async function openProfile(instance: string): Promise<void> {
  window.location.assign((await profiles.enter(instance)).url);
}

function ProfileRow({ profile, onRenamed }: { profile: FlowpadProfile; onRenamed: () => void }) {
  const { t } = useLingui();
  const label = profile.name ?? profile.email ?? profile.instance;
  const [draft, setDraft] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);

  const save = async () => {
    if (draft === null) return;
    await profiles.rename(profile.instance, draft === profile.email ? '' : draft);
    setDraft(null);
    onRenamed();
  };

  return (
    <div
      className="group flex items-center gap-2 rounded-sm px-2 py-1.5 text-sm hover:bg-accent"
      data-testid="profile-row"
      data-instance={profile.instance}
    >
      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted text-[10px]">
        {opening ? <Loader2 className="h-3 w-3 animate-spin" /> : initialsFromLabel(label)}
      </span>
      {draft === null ? (
        <>
          <button
            type="button"
            className="min-w-0 flex-1 truncate text-start"
            disabled={opening}
            onClick={() => {
              setOpening(true);
              openProfile(profile.instance).catch(() => setOpening(false));
            }}
            data-testid="profile-open"
          >
            {label}
          </button>
          <button
            type="button"
            className="rounded p-0.5 opacity-0 hover:bg-background group-hover:opacity-100"
            title={t`Rename`}
            onClick={() => setDraft(label)}
            data-testid="profile-rename"
          >
            <Pencil className="h-3.5 w-3.5 text-muted-foreground" />
          </button>
        </>
      ) : (
        <>
          <input
            autoFocus
            className="h-7 min-w-0 flex-1 rounded-md border border-primary bg-background px-2 text-sm outline-none"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            // The menu's own typeahead and arrow keys must not take the keystrokes.
            onKeyDown={(e) => {
              e.stopPropagation();
              if (e.key === 'Enter') void save();
              if (e.key === 'Escape') setDraft(null);
            }}
            data-testid="profile-rename-input"
          />
          <button
            type="button"
            className="rounded p-0.5 hover:bg-background"
            title={t`Save`}
            onClick={() => void save()}
            data-testid="profile-rename-save"
          >
            <Check className="h-4 w-4 text-primary" />
          </button>
        </>
      )}
    </div>
  );
}

/**
 * Profiles in the account menu: "+ Add profile" on the account line, the other profiles under it,
 * and the dialog an add waits in. `button` and `list` are null wherever profiles do not exist.
 */
export function useProfiles(menuOpen: boolean): { button: ReactNode; list: ReactNode; dialog: ReactNode } {
  const [enabled, setEnabled] = useState(false);
  const [others, setOthers] = useState<FlowpadProfile[]>([]);
  const [adding, setAdding] = useState<Adding | null>(null);
  const waitingFor = adding?.step === 'waiting' ? adding.instance : null;
  const cancelled = useRef(false);

  const refresh = useCallback(async () => {
    const answer = await profiles.list();
    setEnabled(answer.enabled);
    setOthers(answer.profiles.filter((p) => !p.current));
  }, []);

  useEffect(() => {
    if (menuOpen) void refresh();
  }, [menuOpen, refresh]);

  useEffect(() => {
    if (!waitingFor) return;
    let asking = false; // one question at a time: an answer may take longer than the interval
    const check = async () => {
      if (asking) return;
      asking = true;
      const state = await profiles.signIn(waitingFor).catch(() => null);
      asking = false;
      if (!state || state.status === 'waiting') return;
      clearInterval(timer);
      if (state.status === 'duplicate') setAdding({ step: 'duplicate', email: state.email });
      else await openProfile(state.instance);
    };
    const timer = setInterval(() => void check(), SIGN_IN_POLL_MS);
    return () => clearInterval(timer);
  }, [waitingFor]);

  const add = async () => {
    cancelled.current = false;
    setAdding({ step: 'starting' });
    try {
      const { instance } = await profiles.add();
      if (cancelled.current) await profiles.remove(instance).catch(() => undefined);
      else setAdding({ step: 'waiting', instance });
    } catch (error) {
      if (!cancelled.current) setAdding({ step: 'failed', message: error instanceof Error ? error.message : '' });
    }
  };

  const cancel = () => {
    cancelled.current = true;
    if (waitingFor) void profiles.remove(waitingFor).catch(() => undefined);
    setAdding(null);
  };

  const button = enabled ? (
    <button
      type="button"
      className="ms-auto inline-flex shrink-0 items-center gap-1 rounded-md border bg-background px-2 py-1 text-xs font-medium hover:bg-accent"
      onClick={() => void add()}
      data-testid="add-profile"
    >
      <Plus className="h-3.5 w-3.5" />
      <Trans>Add profile</Trans>
    </button>
  ) : null;

  const list =
    others.length > 0 ? (
      <div className="px-2 pb-2" data-testid="profile-list">
        {others.map((profile) => (
          <ProfileRow key={profile.instance} profile={profile} onRenamed={() => void refresh()} />
        ))}
      </div>
    ) : null;

  const waiting = adding?.step === 'starting' || adding?.step === 'waiting';
  const dialog = (
    <Dialog open={adding !== null} onOpenChange={(open) => !open && cancel()}>
      <DialogContent className="max-w-sm" data-testid="add-profile-dialog" data-step={adding?.step}>
        <DialogHeader>
          <DialogTitle>
            {waiting && <Trans>Waiting for sign-in</Trans>}
            {adding?.step === 'duplicate' && <Trans>Already a profile</Trans>}
            {adding?.step === 'failed' && <Trans>Could not add a profile</Trans>}
          </DialogTitle>
          <DialogDescription>
            {waiting && <Trans>Sign in with a different account in your browser. This profile opens when you are done.</Trans>}
            {adding?.step === 'duplicate' &&
              (adding.email ? (
                <Trans>{adding.email} already has a profile here. Sign in with a different account.</Trans>
              ) : (
                <Trans>That account already has a profile here. Sign in with a different account.</Trans>
              ))}
            {adding?.step === 'failed' && adding.message}
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-2">
          {adding && !waiting && (
            <Button size="sm" onClick={() => void add()} data-testid="add-profile-retry">
              <Trans>Try again</Trans>
            </Button>
          )}
          <Button size="sm" variant="outline" onClick={cancel} data-testid="add-profile-cancel">
            <Trans>Cancel</Trans>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );

  return { button, list, dialog };
}
