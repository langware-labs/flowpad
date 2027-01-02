/**
 * The pieces a configured source is shown with — on its row in the list and on its own page alike, so the two can
 * never say different things: the status line, the actions (the setup stages, the menu with Pull), and the setup
 * details (what is unfinished, where its messages go). What does not work is its error's chip (`docs/errors.md`).
 */
import { type DataSource, type DataDriver } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { i18n } from '@lingui/core';
import { cn } from '@src/lib/utils';
import { ErrorChip } from '@src/components/errors/ErrorChip';
import { useSourceError } from '@src/components/errors/use-error-at';
import { WikiButton } from '@src/components/wiki-tip';
import { SetupStagesButton } from '@src/components/setup-wizard/SetupStagesButton';
import { healthStyle } from './health-style';
import { statusStyle } from './status-style';
import { type SourceLook } from './source-look';
import { ChannelRouteControl } from './ChannelRouteControl';
import { SourceMenu } from './SourceMenu';
import { attentionReason, attentionText } from './source-attention';
import { useSourcePull } from './source-pull';
import { useSourceToggle } from './use-source-toggle';

/** The look of a source right now. The lifecycle answers first: health on a source that is not running describes
 *  the last time it ran — for one that never has, "never synced", i.e. nothing. */
export function sourceLook(source: DataSource): SourceLook {
  return source.isActive ? healthStyle(source.health) : statusStyle(source.status);
}

/** A source that does not work: its error's chip. Any other: the dot is the state at a glance, the words say it. */
export function SourceStatusLine({ source, className }: { source: DataSource; className?: string }) {
  const problem = useSourceError(source);
  const look = sourceLook(source);
  return (
    <span
      className={cn('flex min-w-0 items-center gap-1.5 text-xs font-medium', !problem && look.text, className)}
      data-testid={`source-status-${source.id}`}
    >
      {problem ? (
        <ErrorChip shown={problem} />
      ) : (
        <>
          <span className={cn('size-2 shrink-0 rounded-full', look.dot)} />
          <span className="truncate">{i18n._(look.label)}</span>
        </>
      )}
    </span>
  );
}

interface ActionsProps {
  source: DataSource;
  spec?: DataDriver | null;
  onEdit: (source: DataSource) => void;
  onReplay: (source: DataSource) => void;
  onDelete: (source: DataSource) => void;
}

/** Its setup stages once it is set up, and the menu: Pull and the rest live there. What it needs first is in its
 *  error's card. */
export function SourceActions({ source, spec, onEdit, onReplay, onDelete }: ActionsProps) {
  const { pull, pulling } = useSourcePull(source);
  const { toggle: toggleEnabled } = useSourceToggle(source);
  return (
    <div className="flex items-center justify-end gap-1">
      {!source.needsSetup && <SetupStagesButton source={source} spec={spec} />}
      <SourceMenu
        source={source}
        spec={spec}
        onPull={() => void pull()}
        pulling={pulling}
        onToggleEnabled={() => void toggleEnabled()}
        onEdit={onEdit}
        onReplay={onReplay}
        onDelete={onDelete}
      />
    </div>
  );
}

/** What is unfinished (with its wiki page), and where the source's messages go. */
export function SourceSetupDetails({ source, spec }: { source: DataSource; spec?: DataDriver | null }) {
  const { t } = useLingui();
  // The setup page comes from the source's own manifest, so a new source brings its own help.
  const wiki = spec?.setup_wiki || undefined;
  const reason = attentionReason(source);
  return (
    <>
      {reason?.kind === 'setup' && (
        <div className="flex items-start gap-1.5 rounded bg-amber-500/10 px-2 py-1.5 text-[11px] leading-snug text-amber-700 dark:text-amber-400">
          <p className="flex-1">{attentionText(reason)}</p>
          {/* A wiki page, not a tooltip: "invite the bot" is a multi-step task performed in ANOTHER application,
              and a hover card cannot be read while doing it. */}
          {wiki && <WikiButton wikiword={wiki} label={t`How to finish setup`} />}
        </div>
      )}

      <ChannelRouteControl source={source} />
    </>
  );
}
