import { useMemo, useState, type ReactNode } from 'react';
import { useLingui } from '@lingui/react/macro';
import { UserPlus } from 'lucide-react';
import {
  FlowMessage,
  SourceItem,
  Task,
  TypeId,
  normalizeEmail,
  taskAssignee,
  taskReporter,
  type Conversation,
  type ConversationParticipant,
  contactFromParticipant,
} from '@sdk';
import { Role } from '@sdk/models/roles';
import { useAuth, useEntity } from '@sdk/react/hooks';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { isDelegatedTask } from '@src/components/task-bar/task-utils';
import { Button } from '@src/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { useMembers } from '@src/hooks/use-members';
import { useMyEmail } from '@src/hooks/use-my-email';
import { ContactName } from '@src/components/contacts/ContactName';
import { participantIsUser } from './participant-display';
import { TaskOwnerMenu, TaskStatusMenu, useTaskAccess } from './task-it';

/** A task chip on a message alone does not make a conversation that task's thread. */
export function threadTaskRef(conversation: Conversation, root?: FlowMessage | null, item?: SourceItem | null) {
  if (
    !conversation.isChannel ||
    !conversation.channel_source_id ||
    !root ||
    !item ||
    root.conversation_id !== conversation.id ||
    item.id !== root.source_item_id ||
    item.data_source_id !== conversation.channel_source_id
  )
    return null;
  return root.sharedContextEntities.find((ref) => ref.type === Task.type && ref.id === item.thread_key) ?? null;
}

export function TaskParticipantsLine({
  conversation,
  fallback,
  end,
}: {
  conversation: Conversation;
  fallback: ReactNode;
  /** What closes the line. */
  end?: ReactNode;
}) {
  const first = conversation.conversationMessageIds.find((p) => p.type === FlowMessage.type);
  const { data: root } = useEntity<FlowMessage>(first ? new TypeId(FlowMessage.type, first.id) : null);
  const itemId = root?.firstContextOfType(Task.type, 'shared') && root.source_item_id;
  const { data: item } = useEntity<SourceItem>(itemId ? new TypeId(SourceItem.type, itemId) : null);
  const { data: task } = useEntity<Task>(threadTaskRef(conversation, root, item));
  return task && !isDelegatedTask(task) ? <TaskLine key={task.id} task={task} end={end} /> : fallback;
}

/** Membership can return a row per role. One person gets one entry and one invite. */
export function taskParticipants(members: ConversationParticipant[]) {
  const ids = new Set<string>();
  const emails = new Set<string>();
  const includes = (p: ConversationParticipant) =>
    ids.has(p.user_id?.trim() ?? '') || emails.has(normalizeEmail(p.email) ?? '');
  const people: ConversationParticipant[] = [];
  for (const member of members) {
    if ((!member.user_id && !member.email) || includes(member)) continue;
    people.push(member);
    if (member.user_id) ids.add(member.user_id);
    const email = normalizeEmail(member.email);
    if (email) emails.add(email);
  }
  return { people, includes };
}

function TaskLine({ task, end }: { task: Task; end?: ReactNode }) {
  const { t } = useLingui();
  const me = useMyEmail();
  const { cloudUser } = useAuth();
  const taskPeople = useTaskPeople();
  const viewer = { me, cloudUserId: cloudUser?.id };
  const access = useTaskAccess(task, viewer);
  const { members, addMembers, refresh, error } = useMembers(access.canAdd ? task.typeId : null);
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<ConversationParticipant[]>([]);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  // `participantIsUser` matches a roster row by `id` or email.
  const person = (who: ReturnType<typeof taskAssignee>) => {
    const known = taskPeople.person(who);
    return known && { ...known, id: known.user_id };
  };
  const opener = person(taskReporter(task));
  const assignee = person(taskAssignee(task));
  const { people, includes } = useMemo(() => taskParticipants(access.canAdd ? members : []), [access.canAdd, members]);
  const hasTaskRole = (p: ConversationParticipant) => participantIsUser(p, opener) || participantIsUser(p, assignee);
  const others = people.filter((p) => !hasTaskRole(p));
  const candidate = picked[0];
  const recipient = candidate?.user_id || candidate?.email;
  const alreadyAdded =
    candidate && (includes(candidate) || hasTaskRole(candidate) || participantIsUser(candidate, cloudUser));
  const invite = async () => {
    if (!recipient || alreadyAdded || busy || !access.canAdd) return;
    setBusy(true);
    setFailure(null);
    try {
      await addMembers([{ idOrEmail: recipient, roles: [Role.READER, Role.RUNNER] }]);
      setOpen(false);
      setPicked([]);
    } catch (e) {
      setFailure(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div
      data-testid="task-participants-line"
      className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-b px-3 py-1.5 text-xs"
    >
      <span className="inline-flex items-center gap-1">
        <span className="text-muted-foreground">{t`Opened by`}</span>
        <ContactName contact={opener} title={opener?.email || undefined} className="font-medium">
          {opener?.name || t`Unknown`}
        </ContactName>
      </span>
      <span className="inline-flex items-center gap-1">
        <span className="text-muted-foreground">{t`Assigned to`}</span>
        <TaskOwnerMenu
          task={task}
          access={access}
          people={{ ...viewer, members: people }}
          onAssigned={() => void refresh()}
          label={assignee?.name || t`Unassigned`}
        />
      </span>
      <span className="inline-flex items-center gap-1">
        <span className="text-muted-foreground">{t`Participants`}</span>
        {others.map((p) => (
          <ContactName key={p.user_id || p.email} contact={contactFromParticipant(p)} title={p.email || undefined} />
        ))}
        <Popover
          open={open && access.canAdd}
          onOpenChange={(next) => {
            setOpen(next);
            setPicked([]);
            setFailure(null);
          }}
        >
          <PopoverTrigger asChild>
            <button
              className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 disabled:opacity-60"
              disabled={!access.canAdd}
              aria-label={t`Add participant`}
              data-testid="task-add-participant"
            >
              <UserPlus className="size-3" aria-hidden />
              {t`Add`}
            </button>
          </PopoverTrigger>
          <PopoverContent align="start" className="w-80 space-y-3 p-3">
            <p className="text-xs">{t`Share this task and its discussion without changing the assignee.`}</p>
            <ContactPicker
              value={picked}
              onChange={setPicked}
              max={1}
              includeGroups={false}
              excludeUserId={viewer.cloudUserId}
              placeholder={t`Search a contact or type an email`}
            />
            {failure && (
              <p className="text-xs text-destructive" role="alert">
                {failure}
              </p>
            )}
            {alreadyAdded && <p className="text-xs text-muted-foreground">{t`Already a participant`}</p>}
            <Button size="sm" disabled={!recipient || alreadyAdded || busy} onClick={() => void invite()}>
              {busy ? t`Adding…` : t`Add participant`}
            </Button>
          </PopoverContent>
        </Popover>
      </span>
      <span className="inline-flex items-center gap-1">
        <span className="text-muted-foreground">{t`Status`}</span>
        <TaskStatusMenu task={task} readOnly={!access.canEdit} />
      </span>
      {access.restriction && <span className="text-muted-foreground">{access.restriction}</span>}
      {error && <span role="alert">{t`Could not refresh participants.`}</span>}
      {end}
    </div>
  );
}
