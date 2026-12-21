import { plural } from '@lingui/core/macro';
import { Trans, useLingui } from '@lingui/react/macro';
import {
  addMdSyncSource,
  deleteMdSyncSource,
  type MdSyncProject,
  MdSyncState,
  type MdSyncStale,
  type MdSyncUnsynced,
  MdSyncUnsyncedKind,
  Project,
  syncMd,
} from '@sdk';
import { useMdSync } from '@sdk/react/hooks';
import { primaryBtn, Row, smallBtn } from '@src/components/footer/BrowserChip';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { describeApiError } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { AlertTriangle, ArrowLeft, ChevronRight, Loader2 } from 'lucide-react';
import { useState } from 'react';

/** How many unsynced sources, and how many of a package's files, show before "+ N more". */
const SHOWN = 3;

const spinner = <Loader2 className="h-3 w-3 shrink-0 animate-spin" />;

/** The markdown mark: a framed M and a down arrow. Drawn with `currentColor`. */
function MdIcon({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 4 24 16"
      style={{ width: 18, height: 12 }}
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <rect x="1.5" y="5" width="21" height="14" rx="2" />
      <path d="M5.5 15V9l2.5 3 2.5-3v6" />
      <path d="M16.5 9v6" />
      <path d="m14 12.5 2.5 2.5 2.5-2.5" />
    </svg>
  );
}

/** syncmd's asset type → the Flowpad type whose registry icon it shows. */
const TYPE_OF_KIND: Record<string, string> = { agent: 'subagent' };

/** The entry's type icon, with the warning as a small badge on its corner. */
function KindIcon({ kind }: { kind: string }) {
  const Icon = iconForType(TYPE_OF_KIND[kind] ?? kind);
  return (
    <span className="relative inline-flex">
      <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      <AlertTriangle className="absolute -end-[4px] -top-[3px] h-2 w-2 text-yellow-500" strokeWidth={3} />
    </span>
  );
}

/** What a stale group is called in the list: the file (or the skill) that is behind, and what it is behind. */
function staleLabel(stale: MdSyncStale) {
  const target = stale.targets[0] ?? '';
  const single = !target.includes('/');
  return {
    name: single ? target || stale.name : stale.name,
    note: single ? <Trans>behind {stale.source}</Trans> : <Trans>{target.split('/')[0]} copy behind</Trans>,
  };
}

const chevron = <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />;

/** A stale group as one line; it opens its card. */
function StaleRow({ stale, onOpen }: { stale: MdSyncStale; onOpen: () => void }) {
  const { name, note } = staleLabel(stale);
  return (
    <Row
      testId={`md-sync-stale-${stale.name}`}
      icon={<KindIcon kind={stale.kind} />}
      name={name}
      note={note}
      tone="muted"
      onSelect={onOpen}
      action={chevron}
    />
  );
}

/** The first `SHOWN` of `rows`, and the button that shows the rest. */
function Shortened({ rows, testId }: { rows: React.ReactNode[]; testId: string }) {
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, SHOWN);
  return (
    <>
      {shown}
      {rows.length > shown.length && (
        <button
          type="button"
          data-testid={testId}
          onClick={() => setAll(true)}
          className="flex w-full border-t px-3 py-1.5 text-xs text-primary hover:bg-accent"
        >
          <Trans>+ {rows.length - shown.length} more</Trans>
        </button>
      )}
    </>
  );
}

/** What there is to do in a project: nothing when its answer is not one to act on. */
function work({ status }: MdSyncProject) {
  const ok = status.state === MdSyncState.OK;
  const stale = ok ? status.stale : [];
  return { stale, unsynced: ok ? status.unsynced : [], files: stale.reduce((n, group) => n + group.targets.length, 0) };
}

/** An action's state: the key of the one running ('' when none), and its error in words. */
function useAct() {
  const { t } = useLingui();
  const [busy, setBusy] = useState('');
  const [said, setSaid] = useState('');
  const act = async (what: string, work: () => Promise<void>) => {
    setBusy(what);
    setSaid('');
    try {
      await work();
    } catch (err) {
      setSaid(describeApiError(err, t`Could not run syncmd.`).message);
    } finally {
      setBusy('');
    }
  };
  return { busy, said, act };
}

/** What a sync wrote. */
function Synced({ written }: { written: number }) {
  return (
    <span className="text-[11px] font-normal text-muted-foreground" data-testid="md-sync-done">
      <span className="text-green-600 dark:text-green-400">✓</span>{' '}
      {plural(written, { one: '# file updated', other: '# files updated' })}
    </span>
  );
}

/** One project of the list: its name and its own Sync, the files that are behind, the sources that are not synced. */
function ProjectGroup({ project, onOpen }: { project: MdSyncProject; onOpen: (entry: Opened) => void }) {
  const { t } = useLingui();
  const { busy, said, act } = useAct();
  const [written, setWritten] = useState<number | null>(null);
  const { name, root, status } = project;
  const { stale, unsynced, files: fileCount } = work(project);
  const filesWord = plural(fileCount, { one: '# file', other: '# files' });
  const sourcesWord = plural(unsynced.length, { one: '# source', other: '# sources' });
  const ProjectIcon = iconForType(Project.type);

  const sync = () =>
    act('sync', async () => {
      const answer = await syncMd(root);
      if (answer?.state === MdSyncState.OK) setWritten(answer.written ?? 0);
    });
  /** The name row's right side: what the sync wrote, the sync running, or the Sync button. */
  const headerAction = () => {
    if (written !== null) return <Synced written={written} />;
    if (busy === 'sync') return spinner;
    if (!stale.length) return null;
    return (
      <button
        type="button"
        data-testid="md-sync-run"
        disabled={!!busy}
        onClick={() => void sync()}
        className={cn('shrink-0', primaryBtn)}
      >
        <Trans>Sync {filesWord}</Trans>
      </button>
    );
  };
  const detail = said || (status.state === MdSyncState.ERROR ? status.detail : '');
  const files = stale.map((group) => (
    <StaleRow key={`${group.kind}:${group.name}`} stale={group} onOpen={() => onOpen({ project, stale: group })} />
  ));
  const sources = unsynced.map((u) => (
    <Row
      key={u.source}
      testId={`md-sync-source-${u.source}`}
      icon={<MdIcon className="shrink-0 text-muted-foreground" />}
      name={u.source}
      note={u.paths.length === 1 ? u.paths[0] : plural(u.paths.length, { one: '# file', other: '# files' })}
      tone="muted"
      onSelect={() => onOpen({ project, unsynced: u })}
      action={
        busy === u.source ? (
          spinner
        ) : (
          <span className="flex shrink-0 gap-1">
            <button
              type="button"
              className={smallBtn}
              disabled={!!busy}
              onClick={() =>
                void act(u.source, async () => {
                  await addMdSyncSource(root, u.source);
                  // The new source may have files to sync: the Sync button comes back.
                  setWritten(null);
                })
              }
              data-testid={`md-sync-add-${u.source}`}
            >
              <Trans>Add</Trans>
            </button>
            {/* Only files syncmd knows are deleted: a tool's own folder with no sync target is not. */}
            {u.kind === MdSyncUnsyncedKind.UNSYNCED_COPY && (
              <button
                type="button"
                className={smallBtn}
                disabled={!!busy}
                title={t`Delete this source's files from the project`}
                onClick={() => void act(u.source, () => deleteMdSyncSource(root, u.source))}
                data-testid={`md-sync-delete-${u.source}`}
              >
                <Trans>Delete</Trans>
              </button>
            )}
          </span>
        )
      }
    />
  ));

  return (
    <div data-testid={`md-sync-project-${name}`}>
      <div className="flex items-center gap-2 border-t bg-muted px-3 py-1.5 text-xs" title={root}>
        <span className="flex min-w-0 flex-1 items-center gap-1.5 whitespace-nowrap">
          <ProjectIcon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
          <span className="truncate font-semibold">{name}</span>
          {project.package && (
            <span className="truncate text-[11px] text-muted-foreground">
              · <Trans>package</Trans>
            </span>
          )}
        </span>
        {headerAction()}
      </div>
      {project.package ? <Shortened rows={files} testId="md-sync-more-files" /> : files}
      {unsynced.length > 0 && (
        <>
          <div className="border-t px-3 py-1.5 text-[11px] text-muted-foreground">
            <Trans>Not synced · {sourcesWord}</Trans>
          </div>
          <Shortened rows={sources} testId="md-sync-more" />
        </>
      )}
      {detail && <div className="border-t px-3 py-1.5 text-[11px] text-muted-foreground">{detail}</div>}
    </div>
  );
}

/** The entry whose card is open: a stale group, or a source that is not synced. */
type Opened = { project: MdSyncProject; stale?: MdSyncStale; unsynced?: MdSyncUnsynced };

/** One line of a card: a short label, then its value. */
function Fact({ label, children }: { label: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2 border-t px-3 py-1.5 text-xs">
      <span className="w-16 shrink-0 text-[11px] text-muted-foreground">{label}</span>
      <span className="truncate font-semibold">{children}</span>
    </div>
  );
}

/** A card's title row: back to the list, the entry's name and its state. */
function CardTitle({ name, note, onBack }: { name: string; note: React.ReactNode; onBack: () => void }) {
  const { t } = useLingui();
  return (
    <div className="flex items-center gap-2 px-3 py-2 text-xs font-semibold">
      <button type="button" data-testid="md-sync-back" aria-label={t`Back`} onClick={onBack} className="text-muted-foreground">
        <ArrowLeft className="h-3.5 w-3.5" />
      </button>
      <span className="truncate">{name}</span>
      <span className="truncate text-[11px] font-normal text-muted-foreground">· {note}</span>
    </div>
  );
}

/** A card's buttons, or what its action said. */
const cardFoot = 'flex items-center justify-end gap-1 border-t px-3 py-2';

/** A stale group's card: where it comes from, what is written, the change, and its own Sync. */
function StaleCard({ project, stale, onBack }: { project: MdSyncProject; stale: MdSyncStale; onBack: () => void }) {
  const { busy, said, act } = useAct();
  const [written, setWritten] = useState<number | null>(null);
  const { name } = staleLabel(stale);
  const sync = () =>
    act('sync', async () => {
      const answer = await syncMd(project.root, stale.name);
      if (answer?.state === MdSyncState.OK) setWritten(answer.written ?? 0);
    });
  return (
    <div data-testid={`md-sync-card-${stale.name}`}>
      <CardTitle name={name} note={written === null ? <Trans>behind {stale.source}</Trans> : <Trans>in sync</Trans>} onBack={onBack} />
      <Fact label={<Trans>From</Trans>}>
        {stale.source}
        {written === null && (
          <span className="font-normal text-muted-foreground">
            {' '}
            · <Trans>newer</Trans>
          </span>
        )}
      </Fact>
      <Fact label={<Trans>Writes</Trans>}>{stale.targets.join(', ')}</Fact>
      {written === null && <Fact label={<Trans>Project</Trans>}>{project.name}</Fact>}
      {written === null && stale.preview.length > 0 && (
        <div className="border-t px-3 py-1.5 font-mono text-[11px]" data-testid="md-sync-preview">
          {stale.preview.map((line, i) => (
            <div
              key={i}
              className={cn('truncate', line.startsWith('+') ? 'text-green-600 dark:text-green-400' : 'text-red-500')}
            >
              {line.slice(0, 1)} {line.slice(1)}
            </div>
          ))}
        </div>
      )}
      {said && <div className="border-t px-3 py-1.5 text-[11px] text-muted-foreground">{said}</div>}
      <div className={cardFoot}>
        {written !== null ? (
          <Synced written={written} />
        ) : busy ? (
          spinner
        ) : (
          <button type="button" data-testid="md-sync-run-one" onClick={() => void sync()} className={primaryBtn}>
            <Trans>Sync {name}</Trans>
          </button>
        )}
      </div>
    </div>
  );
}

/** A not-synced source's card: its files, and what Add and Delete would do. */
function SourceCard({ project, source, onBack }: { project: MdSyncProject; source: MdSyncUnsynced; onBack: () => void }) {
  const { t } = useLingui();
  const { busy, said, act } = useAct();
  const files = source.paths.join(', ');
  const main = project.status.stale.find((s) => s.kind === 'claude_md')?.source || 'CLAUDE.md';
  const deletable = source.kind === MdSyncUnsyncedKind.UNSYNCED_COPY;
  return (
    <div data-testid={`md-sync-card-${source.source}`}>
      <CardTitle name={source.source} note={<Trans>not synced</Trans>} onBack={onBack} />
      <Fact label={<Trans>Files</Trans>}>{files}</Fact>
      <Fact label={<Trans>Add</Trans>}>
        <Trans>kept equal to {main}</Trans>
      </Fact>
      {deletable && (
        <Fact label={<Trans>Delete</Trans>}>
          <Trans>removes {files}</Trans>
        </Fact>
      )}
      {said && <div className="border-t px-3 py-1.5 text-[11px] text-muted-foreground">{said}</div>}
      <div className={cardFoot}>
        {busy ? (
          spinner
        ) : (
          <>
            {deletable && (
              <button
                type="button"
                className={smallBtn}
                title={t`Delete this source's files from the project`}
                onClick={() => void act('delete', async () => (await deleteMdSyncSource(project.root, source.source), onBack()))}
                data-testid={`md-sync-card-delete-${source.source}`}
              >
                <Trans>Delete</Trans>
              </button>
            )}
            <button
              type="button"
              className={primaryBtn}
              onClick={() => void act('add', async () => (await addMdSyncSource(project.root, source.source), onBack()))}
              data-testid={`md-sync-card-add-${source.source}`}
            >
              <Trans>Add</Trans>
            </button>
          </>
        )}
      </div>
    </div>
  );
}

/**
 * Footer chip: harness markdown files (CLAUDE.md, AGENTS.md, skills) are out of sync in the project or
 * in a package it uses, as `syncmd` reports it. Shown ONLY when there is something to do: files a sync
 * would write, or sources that have files there and are not synced. A missing syncmd is a standard
 * warning instead (`useWarnings`). It renders the md-sync store and calls its actions.
 */
export function MdSyncChip() {
  const { t } = useLingui();
  const projects = useMdSync() ?? [];
  const [open, setOpen] = useState(false);
  // The projects listed when the popover opened: they stay while it is open, so the answer to a Sync is
  // read where it was asked.
  const [kept, setKept] = useState<string[]>([]);
  const [opened, setOpened] = useState<Opened | null>(null);

  const todo = projects.map(work);
  const listed = projects.filter((p, i) => todo[i].files || todo[i].unsynced.length || kept.includes(p.root));
  if (!open && !listed.length) return null;

  const filesWord = plural(
    todo.reduce((n, w) => n + w.files, 0),
    { one: '# file', other: '# files' },
  );
  const sourcesWord = plural(
    todo.reduce((n, w) => n + w.unsynced.length, 0),
    { one: '# source', other: '# sources' },
  );
  const label = t`${filesWord} out of sync · ${sourcesWord} not synced`;
  const listedWork = todo.filter((_, i) => listed.includes(projects[i]));
  const toSync = listedWork.reduce((n, w) => n + w.stale.length, 0);
  const notSynced = listedWork.reduce((n, w) => n + w.unsynced.length, 0);
  const active = [...new Set(listed.flatMap((p) => (p.status.state === MdSyncState.OK ? (p.status.active ?? []) : [])))];

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        setKept(next ? listed.map((p) => p.root) : []);
        setOpened(null);
      }}
    >
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="footer-md-sync-chip"
          aria-label={t`Markdown files out of sync`}
          title={label}
          className="relative flex shrink-0 items-center rounded-sm border border-transparent px-1.5 text-[10px] text-muted-foreground hover:bg-accent"
        >
          <span className="relative inline-flex">
            <MdIcon className="shrink-0" />
            <AlertTriangle className="absolute -end-[5px] -top-1 h-2 w-2 text-yellow-500" strokeWidth={2.5} />
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        className="max-h-[var(--radix-popover-content-available-height)] w-96 overflow-y-auto p-0"
        data-testid="md-sync-popover"
      >
        {opened?.stale ? (
          <StaleCard project={opened.project} stale={opened.stale} onBack={() => setOpened(null)} />
        ) : opened?.unsynced ? (
          <SourceCard project={opened.project} source={opened.unsynced} onBack={() => setOpened(null)} />
        ) : (
          <>
            <div className="px-3 py-2 text-xs font-semibold">
              <Trans>Markdown sync</Trans>
            </div>
            <div
              className="flex items-center gap-1.5 border-t px-3 py-1.5 text-[11px] text-muted-foreground"
              data-testid="md-sync-counts"
            >
              <span>{plural(toSync + notSynced, { one: '# source found', other: '# sources found' })}</span>
              <span>·</span>
              <span className="font-semibold text-foreground">
                <Trans>{toSync} to sync</Trans>
              </span>
              <span>·</span>
              <span>
                <Trans>{notSynced} not synced</Trans>
              </span>
            </div>
            {active.length > 0 && (
              <div
                className="flex items-center gap-1.5 border-t px-3 py-1.5 text-[11px] text-muted-foreground"
                data-testid="md-sync-active"
              >
                <Trans>Syncing</Trans>
                {active.map((name) => (
                  <span key={name} className="rounded border px-1.5 text-[10px] text-foreground">
                    {name}
                  </span>
                ))}
              </div>
            )}
            {listed.map((project) => (
              <ProjectGroup key={project.root} project={project} onOpen={setOpened} />
            ))}
          </>
        )}
      </PopoverContent>
    </Popover>
  );
}
