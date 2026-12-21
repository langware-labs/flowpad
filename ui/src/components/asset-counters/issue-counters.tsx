import { Deployment, Issue, Project, QueryRequest, TypeId, isIssueActive, type IDockPointer } from '@sdk';
import { entityDock } from '@src/lib/hub-page-url';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { Trans } from '@lingui/react/macro';
import { useMemo, useState } from 'react';
import { formatRelative } from '@src/components/git/relative-time';
import { Button } from '@src/components/ui/button';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { tryParseDock } from '@src/navigation/try-parse-dock';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useCloudAuthed } from '@src/hooks/use-cloud-authed';
import { usePrivacyMode } from '@src/hooks/use-privacy-mode';
import { CountBubble, StatChip } from './StatChips';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { issueState } from '@src/components/items/item-state';
import type { AssetCounterGroup } from './types';

/** Every issue the caller can see; the open ones are picked here so the count and the table agree. */
const ALL_ISSUES = new QueryRequest({ type: Issue.type, scope: [], query: null, name: 'assetCounters:issues' });
const EMPTY_ISSUES: Issue[] = [];

type IssueLike = Pick<Issue, 'severity' | 'status'>;

export interface IssueCounts {
  open: number;
  errors: number;
  warnings: number;
}

export function openIssues<T extends IssueLike>(issues: T[]): T[] {
  return issues.filter((i) => isIssueActive(i.status));
}

export function countIssues(issues: IssueLike[]): IssueCounts {
  const open = openIssues(issues);
  const errors = open.filter((i) => i.severity === 'error').length;
  return { open: open.length, errors, warnings: open.length - errors };
}

/** The Issues chip shows only while something is open — no issues, no chip. */
export function showIssuesChip(counts: IssueCounts): boolean {
  return counts.open > 0;
}

/** The open issues about `typeid` (its subject or one it stops), errors first. */
export function issuesConcerning<T extends IssueLike & Pick<Issue, 'subject_typeid' | 'affected'>>(
  issues: T[],
  typeid: string,
): T[] {
  return openIssues(issues)
    .filter((i) => i.subject_typeid === typeid || i.affected.includes(typeid))
    .sort((a, b) => (a.severity === b.severity ? 0 : a.severity === 'error' ? -1 : 1));
}

/** Where a fix button goes: its dock URL parsed, or null when it is not one. */
export function fixPointer(issue: Pick<Issue, 'fix'>): IDockPointer | null {
  const raw = issue.fix?.pointer;
  if (!raw) return null;
  if (raw.startsWith('/')) return tryParseDock(raw);
  // The hub names WHAT to fix by its typeid (a budget, a deployment): open that entity's own editor.
  try {
    const typeId = new TypeId(raw);
    // A deployment lives in the world view, not as an asset of its own.
    if (typeId.type === Deployment.type) return Deployment.dockPointerFor(typeId.id);
    // A project is a page of its own (where its credentials are set), not a markdown asset ("Missing asset").
    if (typeId.type === Project.type) return DockPointer.forProject(typeId.id);
    return DockPointer.forAssetEditorByTypeId(typeId.type, typeId);
  } catch {
    return null;
  }
}

/**
 * Where a fix button goes once the deployment it names is known: that deployment's page in its project's
 * Deployments tab. The world view is a desk-only page -- on the hub page it bounces to Home -- so it is used
 * only for a deployment that belongs to no project.
 */
export function fixPointerFor(
  issue: Pick<Issue, 'fix'>,
  deployment: Pick<Deployment, 'projectPagePointer'> | null,
): IDockPointer | null {
  return deployment?.projectPagePointer ?? fixPointer(issue);
}

/** `fixPointerFor` with the deployment loaded through the SDK when the fix names one. */
export async function resolveFixPointer(issue: Pick<Issue, 'fix'>): Promise<IDockPointer | null> {
  const raw = issue.fix?.pointer;
  let deployment: Deployment | null = null;
  if (raw && !raw.startsWith('/')) {
    try {
      const typeId = new TypeId(raw);
      if (typeId.type === Deployment.type) {
        deployment =
          Deployment.getByIdFromCache<Deployment>(typeId.id) ??
          (await Deployment.getById<Deployment>(typeId.id).catch(() => null));
      }
    } catch {
      deployment = null;
    }
  }
  return fixPointerFor(issue, deployment);
}

export const SEVERITY_DOT: Record<Issue['severity'], string> = { error: 'bg-red-500', warning: 'bg-amber-400' };

export function SeverityDot({ severity }: { severity: Issue['severity'] }) {
  return <span className={cn('inline-block h-1.5 w-1.5 shrink-0 rounded-full', SEVERITY_DOT[severity])} />;
}

/** An issue's fix: a link to where it is fixed, or — when the hub can do it (`fix.action`) — the fix itself. */
export function IssueFixButton({ issue, className }: { issue: Issue; className?: string }) {
  const { navigation } = useDockNavigation();
  const [state, setState] = useState<'idle' | 'busy' | 'failed'>('idle');
  const pointer = fixPointer(issue);
  if (!issue.fix || !pointer) return null;
  const runs = Boolean(issue.fix.action) && isIssueActive(issue.status);
  return (
    <span className={cn('inline-flex items-center gap-2', className)}>
      {state === 'failed' && (
        <span className="text-xs text-destructive" data-testid={`issue-fix-failed-${issue.id}`}>
          <Trans>It did not work. Try again.</Trans>
        </span>
      )}
      <Button
        size="sm"
        variant={runs ? 'default' : 'outline'}
        className="h-7"
        disabled={state === 'busy'}
        onClick={(e) => {
          e.stopPropagation();
          if (!runs) {
            void resolveFixPointer(issue).then((target) => navigation.openDockOnThisPage(target ?? pointer));
            return;
          }
          setState('busy');
          issue.runFix().then(
            () => setState('idle'),
            () => setState('failed'),
          );
        }}
        data-testid={`issue-fix-${issue.id}`}
      >
        {issue.fix.label}
      </Button>
    </span>
  );
}

export function useIssues(): { issues: Issue[]; isLoading: boolean } {
  const authed = useCloudAuthed();
  const { isLocal } = usePrivacyMode();
  const enabled = authed && !isLocal;
  const { data = EMPTY_ISSUES, isLoading } = useEntitiesQuery<Issue>(ALL_ISSUES, { enabled });
  return { issues: enabled ? data : EMPTY_ISSUES, isLoading: enabled ? isLoading : false };
}

export const hubIssueCounterGroup: AssetCounterGroup<Issue> = {
  id: 'hub-issues',
  type: Issue.type,
  useCounters: () => {
    const { issues, isLoading } = useIssues();
    const open = useMemo(() => openIssues(issues), [issues]);
    return useMemo(
      () => [
        {
          key: 'all',
          status: { key: 'all', label: <Trans>All</Trans> },
          label: <Trans>Issues</Trans>,
          description: <Trans>Everything open that needs fixing</Trans>,
          items: open,
          isLoading,
        },
        {
          key: 'errors',
          status: { key: 'errors', label: <Trans>Errors</Trans> },
          label: <Trans>Errors</Trans>,
          description: <Trans>Open issues that stop something from working</Trans>,
          items: open.filter((i) => i.severity === 'error'),
          isLoading,
        },
        {
          key: 'warnings',
          status: { key: 'warnings', label: <Trans>Warnings</Trans> },
          label: <Trans>Warnings</Trans>,
          description: <Trans>Open issues that will stop something soon</Trans>,
          items: open.filter((i) => i.severity === 'warning'),
          isLoading,
        },
      ],
      [open, isLoading],
    );
  },
  itemKey: (i) => i.id,
  searchText: (i) => [i.title, i.detail, i.kind, i.subject_typeid].filter(Boolean).join(' '),
  // The issue's own page (IssueView), on whichever page this app serves; its fix is a button there.
  itemPointer: (i) => entityDock(Issue.type, i.id),
  card: (i) => ({
    title: i.title,
    icon: iconForType('issue'),
    state: issueState(i.status, i.severity),
    description: i.detail,
    chips: i.count && i.count > 1 ? [<Trans key="n">{i.count}×</Trans>] : undefined,
    at: { date: i.opened_at ? new Date(i.opened_at * 1000) : i.created_date, verb: 'opened' },
    footer: <IssueFixButton issue={i} />,
  }),
  columns: [
    {
      key: 'severity',
      header: '',
      cell: (i) => <SeverityDot severity={i.severity} />,
      className: 'w-6',
    },
    {
      key: 'title',
      header: <Trans>Issue</Trans>,
      cell: (i) => <span className="block truncate font-medium text-foreground">{i.title}</span>,
      className: 'w-[30%] max-w-0',
    },
    {
      key: 'detail',
      header: <Trans>Detail</Trans>,
      cell: (i) => (
        <span className="block truncate text-muted-foreground" title={i.detail}>
          {i.detail}
        </span>
      ),
      className: 'w-[45%] max-w-0',
    },
    {
      key: 'since',
      header: <Trans>Since</Trans>,
      cell: (i) => (
        <span className="whitespace-nowrap text-muted-foreground">
          {i.opened_at ? formatRelative(new Date(i.opened_at * 1000).toISOString()) : '—'}
        </span>
      ),
    },
    {
      key: 'fix',
      header: '',
      cell: (i) => <IssueFixButton issue={i} />,
    },
  ],
};

/**
 * The home's Issues chip: `Issues ● n errors ● n warnings`, opening the issues table. Rendered only
 * while something is open — Home shows no banners and no empty chip.
 */
export function IssuesSummaryChip() {
  const { navigation } = useDockNavigation();
  const { issues } = useIssues();
  const counts = useMemo(() => countIssues(issues), [issues]);
  if (!showIssuesChip(counts)) return null;
  return (
    <StatChip
      label={<Trans>Issues</Trans>}
      onClick={() => navigation.openAssetList(hubIssueCounterGroup.id, 'all')}
      data-testid={`summary-chip-${hubIssueCounterGroup.id}`}
    >
      {counts.errors > 0 && <CountBubble value={counts.errors} tone="error" testId="issues-chip-errors" />}
      {counts.warnings > 0 && <CountBubble value={counts.warnings} tone="warning" testId="issues-chip-warnings" />}
    </StatChip>
  );
}

/** A subject page's open issues, in place: a red (error) or amber (warning) banner with its fix. */
export function IssueBanners({ typeid, className }: { typeid: string; className?: string }) {
  const { issues } = useIssues();
  const mine = useMemo(() => issuesConcerning(issues, typeid), [issues, typeid]);
  if (!mine.length) return null;
  return (
    <div className={cn('flex flex-col', className)}>
      {mine.map((issue) => (
        <div
          key={issue.id}
          role="alert"
          className={cn(
            'flex flex-wrap items-center gap-3 border-b px-6 py-2.5 text-sm',
            issue.severity === 'error'
              ? 'border-red-500/30 bg-red-500/10 text-red-800 dark:text-red-300'
              : 'border-amber-500/30 bg-amber-500/10 text-amber-900 dark:text-amber-300',
          )}
          data-testid={`issue-banner-${issue.id}`}
          data-severity={issue.severity}
        >
          <SeverityDot severity={issue.severity} />
          <span className="font-medium">{issue.title}</span>
          {issue.detail && <span className="min-w-0 flex-1 truncate opacity-80">{issue.detail}</span>}
          <IssueFixButton issue={issue} className="ms-auto" />
        </div>
      ))}
    </div>
  );
}
