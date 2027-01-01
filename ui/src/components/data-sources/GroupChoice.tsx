import { useEffect, useState } from 'react';
import { Trans } from '@lingui/react/macro';
import type { DriverProfile } from '@sdk';
import { cn } from '@src/lib/utils';
import { sourceGlyphs } from './source-icon';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { type ConnectWay, wayKey } from './use-source-specs';

/**
 * A driver group's setup phase: one choice to a person ("WhatsApp"), several ways to it — a card per way.
 *
 * Each card is its driver's live `profile()` (`Source.profile()` on the backend): a way that is run for you
 * (Flowpad's own number) shows who answers and on what number, fetched now, never hardcoded here; a way
 * that is not available on this machine says why and cannot be picked.
 */
export function GroupChoice({
  group,
  ways,
  selected,
  onPick,
}: {
  /** What the cards connect, asked above them; omitted where the dialog's title already asks — then in one row. */
  group?: string;
  ways: ConnectWay[];
  /** The picked way's key (`wayKey`). */
  selected: string;
  /** The way picked, with what its card learned from the driver (`profile()`) — the form starts from it. */
  onPick: (way: ConnectWay, profile: DriverProfile | null) => void;
}) {
  return (
    <div className="space-y-2" data-testid="group-choice">
      {group && (
        <p className="text-sm font-medium">
          <Trans>How do you want to connect {group}?</Trans>
        </p>
      )}
      <div className={cn('grid gap-2', !group && 'sm:auto-cols-fr sm:grid-flow-col')}>
        {ways.map((way) => (
          <WayCard
            key={wayKey(way)}
            way={way}
            selected={selected === wayKey(way)}
            onPick={(profile) => onPick(way, profile)}
          />
        ))}
      </div>
    </div>
  );
}

function WayCard({
  way,
  selected,
  onPick,
}: {
  way: ConnectWay;
  selected: boolean;
  /** Picked, with the profile this card already fetched — what the driver says a new source should be called. */
  onPick: (profile: DriverProfile | null) => void;
}) {
  const { driver, offer } = way;
  const key = wayKey(way);
  const [profile, setProfile] = useState<DriverProfile | null>(null);

  useEffect(() => {
    let alive = true;
    void driver
      .profile()
      .then((p) => alive && setProfile(p ?? {}))
      .catch(() => alive && setProfile({}));
    return () => {
      alive = false;
    };
  }, [driver]);

  // The card is the group's glyph marked with whose way this is: Flow's is WhatsApp badged with Flowpad's logo, your
  // own bot's is plain WhatsApp (`sourceGlyphs`, the rule the source row uses too). Never the profile's avatar --
  // Flow's is an emoji, and an emoji in <img> is a broken image.
  const { Base, Badge } = sourceGlyphs(driver, null);
  const unavailable = profile?.available === false;
  return (
    <button
      type="button"
      data-testid={`group-member-${key}`}
      disabled={unavailable}
      onClick={() => onPick(profile)}
      className={cn(
        'flex w-full items-start gap-3 rounded border p-3 text-start transition-colors',
        'hover:bg-accent disabled:cursor-not-allowed disabled:opacity-60',
        selected && 'border-primary bg-accent ring-1 ring-primary',
      )}
    >
      <IconWithBadge
        Base={Base}
        Badge={Badge}
        className="mt-0.5 size-7 shrink-0"
        data-testid={`group-member-icon-${key}`}
      />
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium">{offer?.title || driver.title || driver.name}</span>
        <span className="block text-xs text-muted-foreground">
          {offer?.description || profile?.description || driver.description}
        </span>
        {profile?.number && (
          <span className="mt-0.5 block text-xs text-muted-foreground" data-testid={`group-member-number-${key}`}>
            {profile.name ? `${profile.name} · ` : ''}
            {profile.number}
          </span>
        )}
        {unavailable && profile?.detail && <span className="mt-0.5 block text-xs">{profile.detail}</span>}
      </span>
    </button>
  );
}
