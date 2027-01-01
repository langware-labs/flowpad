import { type ReactNode, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { CircleCheck, CircleDashed, Plus, Search } from 'lucide-react';
import { ExpressionNode, PageId, QueryFilter, QueryRequest, Task, taskAssignee } from '@sdk';
import { useEntitiesQuery, useProject } from '@sdk/react/hooks';
import { TaskStatusChip } from '@src/components/conversation/task-it';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { TaskStatus } from '@src/components/task-bar/task-utils';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { Textarea } from '@src/components/ui/textarea';
import { myCompletedTasks, type VibeTaskRow } from '@src/hooks/use-my-vibe-tasks';
import { useProjects } from '@src/hooks/use-projects';
import { errorMessage } from '@src/lib/error-message';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';

const completed = new QueryRequest({
  type: Task.type,
  name: 'myCompletedTasks',
  query: new QueryFilter({
    match: new ExpressionNode({ op: '$EQ', operands: ['status', TaskStatus.DONE] }),
    order_by: [{ updated_date: 'desc' }, { id: 'desc' }],
    limit: 40,
  }),
});

interface Props {
  pointer?: string | null;
  needs: VibeTaskRow[];
  tracked: VibeTaskRow[];
  /** My desk tickets with no task here, drawn; they wait on others like `tracked`. */
  tickets: ReactNode;
  /** `tracked` and `tickets` together. */
  openCount: number;
  people: ReturnType<typeof useTaskPeople>;
  loading: boolean;
  failed: boolean;
  onCreate: () => void;
}

export function MobileTasks({ pointer, needs, tracked, tickets, openCount, people, loading, failed, onCreate }: Props) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const page = currentDock?.page ?? PageId.DESK;
  const desk = page === PageId.DESK;
  const tab = pointer || 'needs-me';
  const showDone = tab === 'done';
  const history = useEntitiesQuery<Task>(completed, { enabled: showDone });
  const list = (target: string) => navigation.openPage(page, ViewType.MY_TASKS, target === 'needs-me' ? undefined : target);
  const open = (task: Task) => {
    if (desk) navigation.openDock(DockPointer.forTasks(task.id));
    else if (task.conversationId) navigation.openDockOnThisPage(DockPointer.forConversation(task.conversationId));
    else navigation.openPage(page, ViewType.HUB_ENTITY, `task/${task.id}`);
  };

  // 'open' is the existing deep link to work waiting on someone else. 'all' is the phone's combined list.
  const options: [string, string][] = [
    ['all', `${t`Open`} · ${needs.length + openCount}`],
    ['needs-me', `${t`Needs you`} · ${needs.length}`],
    ['done', t`Done`],
  ];
  const group = (label: string, tasks: Task[], more?: ReactNode) => (tasks.length > 0 || more) && (
    <>
      <h2 className="mobile-subtitle pt-4 font-semibold">{label}</h2>
      {tasks.map((task) => {
        const Icon = task.status === TaskStatus.DONE ? CircleCheck : CircleDashed;
        return (
          <button key={task.id} onClick={() => open(task)} className="mobile-row w-full text-start" data-testid={`my-tasks-row-${task.id}`}>
            <Icon className="size-5 shrink-0 text-muted-foreground" />
            <span className="min-w-0 flex-1">
              <span className="block break-words font-semibold" dir="auto">{task.title || t`Untitled task`}</span>
              <span className="mobile-subtitle block truncate">{[task.project_name, people.name(taskAssignee(task)) || t`Nobody`].filter(Boolean).join(' · ')}</span>
            </span>
            <TaskStatusChip status={task.status} />
          </button>
        );
      })}
      {more}
    </>
  );
  const done = showDone ? myCompletedTasks(history.data ?? [], people.me) : [];
  const mine = (tab === 'all' || tab === 'needs-me') ? needs.map((r) => r.task) : [];
  const others = tab === 'all' || tab === 'open';
  const theirs = others ? tracked.map((r) => r.task) : [];
  const empty = !done.length && !mine.length && !(others && openCount);
  const busy = showDone ? history.isLoading : loading;
  const error = showDone ? history.isError : failed;
  return (
    <div className="mobile-page" data-testid="my-tasks-view">
      <header className="mobile-header">
        <h1 className="mobile-title flex-1"><Trans>Tasks</Trans></h1>
        {desk && (
          <>
            <button className="mobile-action" aria-label={t`Search`} onClick={() => navigation.openSearch(undefined, { record_type: Task.type })}><Search /></button>
            <button className="mobile-action rounded-full bg-primary text-primary-foreground" onClick={onCreate} aria-label={t`New task`} data-testid="new-task"><Plus /></button>
          </>
        )}
      </header>
      <div className="mobile-list">
        <SegmentedControl options={options} value={tab === 'open' ? 'all' : tab} onChange={list} testId="my-tasks-tab" ariaLabel={t`Tasks`} className="mobile-segments" />
        {tab === 'open' && <Button variant="link" onClick={() => list('all')}><Trans>Show all open tasks</Trans></Button>}
        {error && <p className="mt-4 text-sm text-destructive" role="alert"><Trans>Could not load tasks. Refresh to try again.</Trans></p>}
        {busy && <p className="mobile-subtitle mt-4"><Trans>Loading…</Trans></p>}
        {empty && !busy && !error && <p className="mobile-subtitle mt-6 text-center" data-testid="my-tasks-empty">
          {showDone ? t`No completed tasks` : tab === 'needs-me' ? t`Nothing waits on you.` : t`No open tasks`}
        </p>}
        {group(t`Waiting for you`, mine.filter((task) => task.status !== TaskStatus.IN_PROGRESS))}
        {group(t`In progress`, mine.filter((task) => task.status === TaskStatus.IN_PROGRESS))}
        {group(t`Waiting on others`, theirs, others && tickets)}
        {group(t`Recently completed`, done)}
        {showDone && history.hasMore && (
          <Button variant="outline" className="mt-3 w-full" disabled={history.isLoadingMore} onClick={() => void history.loadMore?.()}>
            <Trans>Load more</Trans>
          </Button>
        )}
      </div>
    </div>
  );
}

/** Keep a new task personal. Like Task it, assignment to someone else is an explicit share from the saved task. */
export function NewTaskDialog({ onClose }: { onClose: () => void }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { project } = useProject();
  const { projects } = useProjects();
  const { me, name } = useTaskPeople();
  const [selected, setSelected] = useState<string>();
  const [title, setTitle] = useState('');
  const [details, setDetails] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const scope = selected === undefined || selected === project?.id ? project : projects?.find((p) => p.id === selected);
  const create = async () => {
    if (!title.trim() || saving) return;
    setSaving(true);
    setError('');
    try {
      const task = await Task.createWithFreeTitle({
        title: title.trim(),
        // An empty string asks the asset store for the task template. An empty body stays blank.
        description: details.trim() || '\n',
        assignee: me?.email || undefined,
        assignee_id: me?.user_id,
        reporter: me?.email || undefined,
        reporter_id: me?.user_id,
      }, scope ? [scope.typeId] : []);
      navigation.openDock(DockPointer.forTasks(task.id).withOption('created', '1'));
    } catch (err) {
      setError(errorMessage(err, t`Could not create task`));
      setSaving(false);
    }
  };
  return (
    <Dialog open onOpenChange={(next) => !next && !saving && onClose()}>
      <DialogContent className="px-4 [&_input]:min-h-11 [&_button]:min-h-11" data-testid="new-task-dialog">
        <DialogHeader><DialogTitle><Trans>New task</Trans></DialogTitle></DialogHeader>
        <fieldset className="min-w-0 space-y-4 text-sm" disabled={saving}>
          <label className="block"><Trans>Title</Trans>
            <Input className="mt-1" autoFocus value={title} onChange={(e) => setTitle(e.target.value)} data-testid="new-task-title" />
          </label>
          <label className="block"><Trans>Project</Trans>
            <select className="mt-1 block h-11 w-full rounded-lg border bg-background px-2" value={scope?.id ?? ''} onChange={(e) => setSelected(e.target.value)}>
              <option value="">{t`No project`}</option>
              {project && !projects?.some((p) => p.id === project.id) && <option value={project.id}>{project.getDisplayName() || project.name}</option>}
              {projects?.map((p) => <option key={p.id} value={p.id}>{p.getDisplayName() || p.name}</option>)}
            </select>
          </label>
          <p><Trans>Owner</Trans> · {name(me) || t`You`}</p>
          <label className="block"><Trans>Details</Trans>
            <Textarea className="mt-1" value={details} onChange={(e) => setDetails(e.target.value)} rows={4} />
          </label>
          {error && <p role="alert" className="text-destructive">{error}</p>}
        </fieldset>
        <DialogFooter>
          <Button variant="ghost" disabled={saving} onClick={onClose}><Trans>Cancel</Trans></Button>
          <Button onClick={() => void create()} disabled={saving || !title.trim()} data-testid="new-task-create">
            {saving ? t`Creating…` : t`Create task`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
