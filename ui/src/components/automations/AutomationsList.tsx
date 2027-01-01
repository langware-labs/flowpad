/**
 * My automations — the simple-first view.
 *
 * One sentence per automation, its last result and what happens next, grouped
 * by whose it is: this project, mine everywhere, other projects, and — folded
 * into one line — Flowpad's own. Statuses are tabs with counts (an ended rule is
 * Done, not a switched-on row); an attention strip names failures before anyone has to look.
 */
import { useIsMobile } from '@src/hooks/use-mobile';
import { Trans, useLingui } from '@lingui/react/macro';
import type { AutomationSummary } from '@sdk';
import { AlertTriangle, ChevronDown, ChevronRight, CloudOff, Plus } from 'lucide-react';
import { useMemo, useState } from 'react';
import { Button } from '@src/components/ui/button';
import { ProjectIconChip } from '@src/components/project/ProjectIconChip';
import { ScopeFilterBar } from '@src/components/scope-filter/ScopeFilterBar';
import { useDefaultScopeFilter } from '@src/hooks/use-default-scope-filter';
import { projectIdInScope } from '@sdk/utils/scope-filter';
import {
  useAutomations,
  useRunOnce,
  useSetAutomationEnabled,
  useSetPackageEnabled,
} from '@src/hooks/automations/useAutomations';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { AutomationRow } from './AutomationRow';
import { PackageRow } from './PackageRow';
import { KindGallery } from './KindGallery';
import type { CreatingKind } from './automations-pointer';
import { IfThenGraphic } from './IfThenGraphic';
import { Pills } from './Pills';

type Status = NonNullable<AutomationSummary['status']>;
const STATUS_ORDER: Status[] = ['active', 'off', 'done', 'expired', 'cancelled'];
/** Where the rule stands (backend `lifecycle.status`); an older backend sends none, so the switch says it. */
export const statusOf = (a: AutomationSummary): Status => a.status ?? (a.enabled ? 'active' : 'off');

export function AutomationsList() {
  const mobile = useIsMobile();
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [scope, setScope, projectId] = useDefaultScopeFilter();
  const { data: all = [], isLoading, error, cloudWarning } = useAutomations();
  const runOnce = useRunOnce();
  const setEnabled = useSetAutomationEnabled();
  const setPackage = useSetPackageEnabled();
  const [status, setStatus] = useState<Status | null>(null);
  const [showBuiltin, setShowBuiltin] = useState(false);
  const [choosing, setChoosing] = useState(false);
  // Flowpad's own rules follow no scope; yours follow the scope bar ("mine" = user scope).
  const automations = useMemo(
    () =>
      all.filter(
        (a) => a.group === 'builtin' || projectIdInScope(a.group === 'project' ? a.project_id : null, scope, projectId),
      ),
    [all, scope, projectId],
  );

  const counts = useMemo(() => {
    const c: Partial<Record<Status, number>> = {};
    for (const a of automations) if (a.group !== 'builtin' && !a.classifier) c[statusOf(a)] = (c[statusOf(a)] ?? 0) + 1;
    return c;
  }, [automations]);

  // The message classifier is one fixed line at the top: not a built-in to unfold, not one of yours to count.
  const classifier = all.find((a) => a.classifier);
  const visible = automations.filter((a) => !a.classifier && (!status || statusOf(a) === status));
  const groups = {
    project: visible.filter((a) => a.group === 'project' && a.project_id === projectId),
    mine: visible.filter((a) => a.group === 'mine'),
    otherProjects: visible.filter((a) => a.group === 'project' && a.project_id !== projectId),
    builtin: visible.filter((a) => a.group === 'builtin'),
  };
  const yours = automations.filter((a) => a.group !== 'builtin' && !a.classifier);
  const failing = yours.filter((a) => a.last_run?.status === 'failed');
  // The one failing automation, and what its run said (a data source's own words, a script's last error line).
  const lone = failing.length === 1 ? failing[0] : undefined;
  const loneName = lone?.name;
  const loneWhy = lone?.last_run?.error;
  const builtinFailing = groups.builtin.filter((a) => a.last_run?.status === 'failed');

  const open = (a: AutomationSummary) => navigation.openDock(DockPointer.forAutomations({ trigger: a.id }));
  const create = (k: CreatingKind, recipe?: string) =>
    navigation.openDock(DockPointer.forAutomations({ creating: k, recipe: recipe ?? null }));

  const onRunOnce = (a: AutomationSummary) =>
    runOnce.mutate(
      { triggerId: a.id, source: a.source },
      {
        onSuccess: () => notify.success({ title: t`Running ${a.name}`, message: t`It shows up in Runs as a test.` }),
        onError: (e) =>
          notify.error({
            title: t`Could not run ${a.name}`,
            message: errorMessage(e, t`Run failed`),
            forceToast: true,
          }),
      },
    );
  const onToggle = (a: AutomationSummary, enabled: boolean) =>
    setEnabled.mutate(
      { triggerId: a.id, enabled },
      {
        onError: (e) =>
          notify.error({
            title: t`Could not change ${a.name}`,
            message: errorMessage(e, t`Update failed`),
            forceToast: true,
          }),
      },
    );

  const rows = (list: AutomationSummary[], showProject = false) =>
    list.map((a) => (
      <AutomationRow
        key={a.id}
        automation={a}
        onOpen={() => open(a)}
        onToggle={(on) => onToggle(a, on)}
        onRunOnce={() => onRunOnce(a)}
        project={showProject ? a.project_id && <ProjectIconChip projectId={a.project_id} /> : undefined}
        busy={
          (runOnce.isPending && runOnce.variables?.triggerId === a.id) ||
          (setEnabled.isPending && setEnabled.variables?.triggerId === a.id)
        }
      />
    ));

  // A package — the rules an agent (or wizard) holds — is ONE line with one switch; the rest are their own lines.
  const byParent = (list: AutomationSummary[], showProject = false) => {
    const parents = new Map<string, AutomationSummary[]>();
    for (const a of list) if (a.parent_type_id) parents.set(a.parent_type_id, [...(parents.get(a.parent_type_id) ?? []), a]);
    return (
      <>
        {[...parents].map(([parent, members]) => (
          <PackageRow
            key={parent}
            parentTypeId={parent}
            members={members}
            busy={setPackage.isPending && setPackage.variables?.parentTypeId === parent}
            onRunOnce={onRunOnce}
            onToggle={(on) =>
              setPackage.mutate(
                { parentTypeId: parent, on },
                {
                  onError: (e) =>
                    notify.error({
                      title: t`Could not change ${members[0].parent_name || parent}`,
                      message: errorMessage(e, t`Update failed`),
                      forceToast: true,
                    }),
                },
              )
            }
          />
        ))}
        {rows(list.filter((a) => !a.parent_type_id), showProject)}
      </>
    );
  };

  const group = (key: string, title: string, list: AutomationSummary[], showProject = false) =>
    list.length ? (
      <section key={key} data-testid={`automations-group-${key}`}>
        <h3 className="px-4 pb-1 pt-4 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
          {title}
        </h3>
        {byParent(list, showProject)}
      </section>
    ) : null;

  const words: Record<Status, string> = {
    active: t`Active`,
    off: t`Off`,
    done: t`Done`,
    expired: t`Expired`,
    cancelled: t`Cancelled`,
  };

  const empty = !isLoading && yours.length === 0;

  // Flowpad's own, folded into one line — shown whether or not you have any yet.
  const builtinSection =
    groups.builtin.length > 0 ? (
      <section data-testid="automations-group-builtin" className="border-t border-border">
        <button
          type="button"
          onClick={() => setShowBuiltin((s) => !s)}
          data-testid="automations-builtin-toggle"
          className="flex w-full items-center gap-2 px-4 py-2.5 text-left text-xs text-muted-foreground hover:bg-accent/40"
          aria-expanded={showBuiltin}
        >
          {showBuiltin ? (
            <ChevronDown className="size-3.5" aria-hidden />
          ) : (
            <ChevronRight className="size-3.5" aria-hidden />
          )}
          <span className="font-medium text-foreground">
            <Trans>Built into Flowpad</Trans>
          </span>
          <span>{groups.builtin.length}</span>
          <span
            className={cn(
              'ml-auto',
              builtinFailing.length && 'rounded border border-red-500/60 bg-red-500/10 px-1.5 text-foreground',
            )}
          >
            {builtinFailing.length ? <Trans>{builtinFailing[0].name} failed</Trans> : <Trans>All healthy</Trans>}
          </span>
        </button>
        {showBuiltin && rows(groups.builtin)}
      </section>
    ) : null;

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="automations-list">
      <header className={cn('flex flex-wrap items-center justify-between gap-3 px-6 pb-3 pt-6', mobile && 'px-4 pt-3')}>
        {!empty && !mobile && <IfThenGraphic />}
        <ScopeFilterBar scope={scope} currentProjectId={projectId} onScopeChange={setScope} />
        {!empty && (
          <Button className="gap-1.5" onClick={() => setChoosing((c) => !c)} data-testid="automation-new">
            <Plus className="size-4" aria-hidden />
            <Trans>New automation</Trans>
          </Button>
        )}
      </header>

      <div className={cn('min-h-0 flex-1 overflow-auto px-6 pb-8', mobile && 'px-4')}>
        {mobile && (
          <div className="mb-3 flex flex-wrap justify-between gap-x-2 text-sm font-medium text-brand-text">
            <button className="min-h-11" onClick={() => navigation.openDock(DockPointer.forAutomations({ place: 'runs' }))}>
              {t`Recent runs`}
            </button>
            <button className="min-h-11" onClick={() => navigation.openDock(DockPointer.forAutomations({ place: 'bus' }))}>
              {t`Event bus`}
            </button>
            <button className="min-h-11" onClick={() => navigation.openDock(DockPointer.forGraphWorkflow())}>
              {t`Graph workflows`}
            </button>
          </div>
        )}
        {choosing && !empty && (
          <div className="mb-4 rounded-lg border border-border p-4">
            <KindGallery compact onPick={(k, r) => create(k, r)} />
          </div>
        )}

        {cloudWarning && (
          <p
            data-testid="automations-cloud-warning"
            className="mb-3 flex items-center gap-2 text-xs text-muted-foreground"
            title={cloudWarning.error_code}
          >
            <CloudOff className="size-3.5 shrink-0" aria-hidden />
            <Trans>Cloud automations not shown: {cloudWarning.message}</Trans>
          </p>
        )}

        {failing.length > 0 && (
          <button
            type="button"
            data-testid="automations-attention"
            onClick={() => navigation.openDock(DockPointer.forAutomations({ place: 'runs', status: 'failed' }))}
            className="mb-4 flex w-full items-center gap-2 rounded-md border border-red-500/60 bg-red-500/10 px-3 py-2 text-left text-sm text-foreground hover:bg-red-500/15"
          >
            <AlertTriangle className="size-4 shrink-0" aria-hidden />
            <span className="min-w-0 flex-1">
              {loneWhy ? (
                <Trans>
                  {loneName} failed: {loneWhy}
                </Trans>
              ) : lone ? (
                <Trans>{loneName} failed last time it ran.</Trans>
              ) : (
                <Trans>{failing.length} automations failed last time they ran.</Trans>
              )}
            </span>
            <span className="shrink-0 font-medium underline-offset-2 hover:underline">
              <Trans>See what went wrong</Trans>
            </span>
          </button>
        )}

        {error ? (
          <div className="rounded-md border border-red-500/60 bg-red-500/10 px-3 py-2 text-sm">
            {errorMessage(error, t`Could not load automations`)}
          </div>
        ) : empty ? (
          <div className="mx-auto max-w-3xl">
            <IfThenGraphic />
            <KindGallery onPick={(k, r) => create(k, r)} />
            {(classifier || builtinSection) && (
              <div className="overflow-hidden rounded-lg border border-border [&>div:first-child]:border-t-0">
                {classifier && rows([classifier])}
                {builtinSection}
              </div>
            )}
          </div>
        ) : (
          <>
            <div className="pb-2">
              <Pills
                testId="automations-status"
                label={t`Filter by status`}
                value={status ?? 'all'}
                onChange={(v) => setStatus(v === 'all' ? null : v)}
                options={[
                  ...STATUS_ORDER.map((k) => ({
                    value: k,
                    label: (
                      <span className={cn(!counts[k] && 'opacity-50')}>
                        {words[k]} <span className="text-muted-foreground">{counts[k] ?? 0}</span>
                      </span>
                    ),
                  })),
                  {
                    value: 'all' as const,
                    label: (
                      <>
                        {t`All`} <span className="text-muted-foreground">{yours.length}</span>
                      </>
                    ),
                  },
                ]}
              />
            </div>
            <div className="overflow-hidden rounded-lg border border-border [&>div:first-child]:border-t-0 [&>section:first-child>h3]:pt-3">
              {classifier && rows([classifier])}
              {group('project', t`This project`, groups.project)}
              {group('mine', t`Mine, everywhere`, groups.mine)}
              {group('other', t`Other projects`, groups.otherProjects, true)}
              {builtinSection}
            </div>
            {visible.length === 0 && (
              <p className="px-4 py-6 text-sm text-muted-foreground">
                <Trans>Nothing here.</Trans>
              </p>
            )}
          </>
        )}
      </div>
    </div>
  );
}
