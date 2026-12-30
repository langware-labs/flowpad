import { Trans, useLingui } from '@lingui/react/macro';
import { ConversationParticipant, dataContext, hasRemoteParticipant, startInRoom, startWithPerson, Task, type IChatRoom } from '@sdk';
import { SourceChip } from '@src/components/conversation/channel-attribution';
import type { AssetDescriptor, ConversationSendPayload } from '@sdk';
import { useIsMobile } from '@src/hooks/use-mobile';
import { useAuth } from '@sdk/react/hooks';
import { useContext as useDataContext } from '@src/hooks/useContext';
import { useProjects } from '@src/hooks/use-projects';
import { useSendToConversation, type SendTarget } from '@src/hooks/use-send-to-conversation';
import { useAutoTitle } from '@src/hooks/use-auto-title';
import { AutofillInput } from '@src/components/ui/autofill-input';
import { Button } from '@src/components/ui/button';
import { AddressBookButton } from '@src/components/contact-picker/AddressBookButton';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { participantByEmail } from '@src/components/contact-picker/use-contacts';
import { ChannelButton } from './ChannelButton';
import { useStartChannels, type StartChannel } from './start-channels';
import { FileAttachmentPicker, useFileStateAttach } from '@src/components/conversation/FileAttachmentPicker';
import { AttachMenu, AssetRefChips } from '@src/components/conversation/AttachMenu';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from '@src/components/ui/command';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { ProjectIcon } from '@src/components/project/ProjectIcon';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { SendProgressNotice } from '@src/components/conversation/SendProgressNotice';
import { errorMessage } from '@src/lib/error-message';
import { Check, ChevronDown, Loader2, MessageSquarePlus, Pencil, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Textarea } from '@src/components/ui/textarea';
import { Checkbox } from '@src/components/ui/checkbox';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';

/**
 * A special destination in place of the participant picker -- e.g. "IT · <agent> deployments". The dialog is
 * otherwise the standard one; Create hands the draft to `send`, which answers the conversation it landed in.
 */
export interface ConversationDestination {
  /** The one participant chip, e.g. "IT · Game Builder deployments (5 machines)". */
  label: string;
  /** A muted note beside it, e.g. "1 is IT Disabled". */
  note?: string | null;
  /** The title to offer instead of the participant-derived one. */
  title: string;
  /** The title field's label (e.g. "Operation"), when it is not a plain title. */
  titleLabel?: string;
  /** Names the field can take, picked from a list under it (e.g. the agent's IT operations). */
  titleSuggestions?: { name: string; meta: string }[];
  /** A line under the field about the title as it stands (e.g. "Continues the operation …"). */
  titleHint?: (title: string) => string | null;
  /** The Create button's text. */
  sendLabel?: string;
  send: (draft: { title: string; text: string; files: File[] }) => Promise<string | null>;
}

interface NewConversationDialogProps {
  open: boolean;
  onClose: () => void;
  destination?: ConversationDestination | null;
  /** Participants the draft starts with (e.g. the agent whose "New conversation" button opened it). */
  initialParticipants?: ConversationParticipant[];
}

export function NewConversationDialog({
  open,
  onClose,
  destination = null,
  initialParticipants,
}: NewConversationDialogProps) {
  const { t } = useLingui();
  const mobile = useIsMobile();
  // A room of the picked channel: the room IS the conversation, so it stands in for the participants.
  const [room, setRoom] = useState<IChatRoom | null>(null);
  const [projectId, setProjectId] = useState<string>('');
  // What the conversation is held on: Flowpad (null), or one of the user's own channel accounts. It decides who
  // To lists, and what the first message goes out through.
  const [channel, setChannel] = useState<StartChannel | null>(null);
  const channels = useStartChannels(open && !destination && dataContext.caps.localFiles);
  const { navigation } = useDockNavigation();
  const ctx = useDataContext();
  const { projects = [] } = useProjects();
  const { cloudUser, localUser } = useAuth();
  const { send, busy: sending, error: sendError, resetDraft } = useSendToConversation();
  const [submitting, setSubmitting] = useState(false);
  const [destError, setDestError] = useState<string | null>(null);
  const busy = sending || submitting;
  const [taskError, setTaskError] = useState<string | null>(null);

  const [projectOpen, setProjectOpen] = useState(false);
  const selectedProject = projects.find((p) => p.id === projectId);
  const [participants, setParticipants] = useState<ConversationParticipant[]>([]);
  const error = destination || channel ? destError : (sendError ?? taskError);
  const [initialMessage, setInitialMessage] = useState('');
  const [title, setTitle] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const { addFiles, handlePaste } = useFileStateAttach(setFiles, { enabled: !busy, setText: setInitialMessage });
  const [assetRefs, setAssetRefs] = useState<AssetDescriptor[]>([]);
  // A one-shot prompt the receiver approves and runs once on their machine (null = none attached).
  const [callPrompt, setCallPrompt] = useState<string | null>(null);
  const [senderName, setSenderName] = useState('');
  const [editingName, setEditingName] = useState(false);
  // "Create task": the conversation becomes the task's conversation, the task goes to `owner`.
  const [createTask, setCreateTask] = useState(false);
  const [ownerEmail, setOwnerEmail] = useState('');

  // Reset the draft ONLY on the closed→open transition. Depending on the
  // ``projects`` array here wiped the form mid-typing: every project-row
  // update (the auto-indexer bumps it repeatedly on a fresh instance) yields a
  // new array identity, re-ran the reset, and dropped the participant the
  // user had just added — so Create stayed disabled with nothing to show why.
  const wasOpenRef = useRef(false);
  useEffect(() => {
    if (open && !wasOpenRef.current) {
      setParticipants(initialParticipants ?? []);
      setRoom(null);
      setChannel(null);
      setInitialMessage('');
      setTitle('');
      setFiles([]);
      setAssetRefs([]);
      setCallPrompt(null);
      setEditingName(false);
      setCreateTask(false);
      setTaskError(null);
      setOwnerEmail('');
      setDestError(null);
      setProjectId(ctx.project?.id ?? projects[0]?.id ?? '');
      resetDraft();
    }
    wasOpenRef.current = open;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- transition-gated; see above
  }, [open]);

  // The default project can arrive after the dialog opened; adopt it once,
  // without touching anything the user typed.
  useEffect(() => {
    if (!open || projectId) return;
    const fallback = ctx.project?.id ?? projects[0]?.id ?? '';
    if (fallback) setProjectId(fallback);
  }, [open, projectId, ctx.project?.id, projects]);

  useEffect(() => {
    const name = cloudUser?.name || cloudUser?.email || localUser?.name || '';
    if (name) setSenderName(name);
  }, [cloudUser?.email, cloudUser?.name, localUser?.name]);

  const isRemote = hasRemoteParticipant(participants);
  // Who can own the task: the participants with an email (a team or an agent has none).
  const ownerOptions = participants.filter((p): p is ConversationParticipant & { email: string } => !!p.email);
  const owner = ownerOptions.find((p) => p.email === ownerEmail) ?? ownerOptions[0] ?? null;
  const willCreateTask = createTask && owner !== null;
  const projectName = projects.find((p) => p.id === projectId)?.displayName ?? null;
  const participantTitle = useAutoTitle(open, participants, projectName);
  const autofillTitle = destination?.title ?? participantTitle;

  // Another channel lists other people. Somebody picked by their email stays, where the new channel takes one.
  const pickChannel = (next: StartChannel | null) => {
    if (next?.source.id === channel?.source.id) return;
    const moved = (p: ConversationParticipant): ConversationParticipant[] => {
      const email = p.email || (channel?.byEmail ? String(p.address) : null);
      const kept = email ? participantByEmail(email, p.name, next) : null;
      return kept ? [kept] : [];
    };
    setParticipants(participants.flatMap(moved));
    setRoom(null);
    setDestError(null);
    setChannel(next);
  };

  // A first message on a channel is text only: whatever is attached waits for the conversation.
  const attached = files.length > 0 || assetRefs.length > 0 || callPrompt !== null;
  // Why the message cannot go out on the channel as it stands: one reason, shown under To.
  const channelBlock = !channel
    ? null
    : participants.length > 1 && !room
      ? t`A ${channel.label} conversation starts with one person.`
      : attached
        ? t`Send attachments once the ${channel.label} conversation is open.`
        : null;

  const canCreate = destination || channel
    ? !busy && !channelBlock && initialMessage.trim().length > 0 && (!!destination || !!room || participants.length === 1)
    : !busy && (isRemote || !!projectId) && participants.length > 0;

  // One click, one conversation: the task create + assign runs before `send` marks the dialog busy, and a
  // slow hub left Create clickable for seconds — every extra click made another task ("… (2)").
  const handleCreate = async () => {
    if (!canCreate) return;
    setSubmitting(true);
    try {
      await createOnce();
    } finally {
      setSubmitting(false);
    }
  };
  // The first message on a channel: into the picked room, else to the one person picked.
  const startOn = async (on: StartChannel, text: string) => {
    if (room) return (await startInRoom(room, text, projectId || null)).id;
    const person = { channel: on.channel, address: String(participants[0].address) };
    const subject = on.byEmail ? title.trim() : '';
    return (await startWithPerson(person, text, projectId || null, { sourceId: on.source.id, subject })).id;
  };
  const createOnce = async () => {
    const effectiveTitle = title.trim() || autofillTitle;
    const text = initialMessage.trim();
    const sendElsewhere = destination
      ? () => destination.send({ title: effectiveTitle, text, files })
      : channel && (() => startOn(channel, text));
    if (sendElsewhere) {
      setDestError(null);
      try {
        const conversationId = await sendElsewhere();
        if (conversationId) {
          navigation.openDockOnThisPage(DockPointer.forConversation(conversationId));
          onClose();
        }
      } catch (e) {
        setDestError(errorMessage(e, t`Could not send.`));
      }
      return;
    }
    const target: SendTarget = {
      kind: 'new',
      params: {
        project_id: projectId || null,
        members: participants,
        title: effectiveTitle,
      },
    };
    // "Create task": the task goes to its owner first, so the opening message can carry it (the
    // chip is how the receiver's side finds it); then this conversation becomes its conversation.
    let task: Task | null = null;
    if (willCreateTask && owner) {
      setTaskError(null);
      try {
        task = await Task.createWithFreeTitle(
          { title: effectiveTitle, description: text || undefined },
          selectedProject?.typeId ? [selectedProject.typeId] : [],
        );
        await task.assign(owner, { notify: false });
      } catch (e) {
        setTaskError(errorMessage(e, t`Could not create the task.`));
        return;
      }
    }
    const draft: ConversationSendPayload = {
      text,
      files: files.length > 0 ? files : undefined,
      assetReferences: assetRefs.length > 0 ? assetRefs.map((a) => a.typeid) : undefined,
      callPrompt: callPrompt?.trim() || undefined,
    };
    const payload = task ? task.carriedBy(draft) : draft;
    const conversationId = await send(target, payload);
    if (!conversationId) return;
    navigation.openDockOnThisPage(DockPointer.forConversation(conversationId));
    if (task) {
      try {
        await task.linkConversation(conversationId);
      } catch (e) {
        // Sent, and the message carries the task; only this machine's link to it is missing.
        setTaskError(errorMessage(e, t`Conversation created, but the task could not be linked to it.`));
        return;
      }
    }
    onClose();
  };

  // With no channel of their own there is nothing to choose.
  const channelButton = channels.length > 0 && (
    <ChannelButton value={channel} channels={channels} onChange={pickChannel} disabled={busy} />
  );

  return (
    <Dialog open={open} onOpenChange={onClose}>
      <DialogContent
        className={
          mobile
            ? 'h-[var(--vvh)] grid-rows-[auto_minmax(0,1fr)_auto] gap-3 px-5 pt-[calc(1rem+var(--sat))] max-md:max-h-[var(--vvh)]'
            : 'sm:max-w-md'
        }
        data-testid="new-conversation-dialog"
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <MessageSquarePlus className="h-5 w-5 text-primary" />
            <Trans>New conversation</Trans>
          </DialogTitle>
        </DialogHeader>

        <div className={cn('flex flex-col gap-4 text-sm', mobile && 'min-w-0 overflow-y-auto p-1 [&_input]:min-h-11 [&_button[aria-haspopup]]:min-h-11')}>
          {isRemote && (
            <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <span className="font-medium">
                <Trans>From:</Trans>
              </span>
              {editingName ? (
                <input
                  className="border-b border-input bg-transparent text-xs text-foreground focus:outline-none"
                  value={senderName}
                  onChange={(e) => setSenderName(e.target.value)}
                  onBlur={() => {
                    setEditingName(false);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') e.currentTarget.blur();
                    if (e.key === 'Escape') {
                      setSenderName(cloudUser?.name || cloudUser?.email || localUser?.name || '');
                      setEditingName(false);
                    }
                  }}
                  autoFocus
                />
              ) : (
                <>
                  <span>{senderName || '...'}</span>
                  <button
                    type="button"
                    onClick={() => setEditingName(true)}
                    className="text-muted-foreground/50 transition-colors hover:text-muted-foreground"
                    title={t`Edit sender name`}
                    disabled={busy}
                  >
                    <Pencil className="h-3 w-3" />
                  </button>
                </>
              )}
            </div>
          )}

          {/* To — who it is with, on the channel picked beside it. */}
          <div className="flex flex-col gap-1.5">
            <label className="text-[11px] uppercase tracking-widest text-muted-foreground">
              <Trans>To</Trans>
            </label>
            {destination || room ? (
              <div className="flex items-center gap-2">
                <div
                  className="flex flex-1 flex-wrap items-center gap-1 rounded-md border border-input px-2 py-1.5"
                  data-testid="participant-input"
                >
                  {room ? (
                    <>
                      <SourceChip attribution={channel?.attribution ?? null} room={room.name || room.address} />
                      <button
                        type="button"
                        className="text-muted-foreground hover:text-foreground"
                        onClick={() => setRoom(null)}
                        aria-label={t`Remove`}
                        data-testid="conversation-room-remove"
                      >
                        <X className="size-3" />
                      </button>
                      <span className="text-xs text-muted-foreground">
                        <Trans>A room is the conversation: nobody else to add</Trans>
                      </span>
                    </>
                  ) : (
                    <span
                      className="inline-flex items-center gap-1 rounded-full border border-primary/30 bg-primary/10 px-2 py-0.5 text-[11px] leading-4 text-foreground"
                      data-testid="conversation-destination"
                    >
                      {destination?.label}
                    </span>
                  )}
                  {destination?.note && <span className="text-xs text-muted-foreground">{destination.note}</span>}
                </div>
                {channelButton}
              </div>
            ) : (
              <ContactPicker
                value={participants}
                onChange={setParticipants}
                excludeUserId={cloudUser?.id ?? ctx.user?.id}
                enabled={open}
                // A channel's conversation starts with one person.
                max={channel ? 1 : undefined}
                includeGroups={!channel}
                includeTeams={!channel}
                includeDeployments={!channel}
                on={channel}
                placeholder={channel ? t`Search ${channel.label} contacts` : mobile ? t`Name or email` : undefined}
                testId="participant-input"
                trailing={
                  <>
                    {channelButton}
                    <AddressBookButton
                      value={participants}
                      onChange={setParticipants}
                      excludeUserId={cloudUser?.id ?? ctx.user?.id}
                      enabled={open}
                      disabled={busy}
                      projectId={projectId || null}
                      onPickRoom={setRoom}
                      on={channel}
                      max={channel ? 1 : undefined}
                    />
                  </>
                }
              />
            )}
            {channelBlock && (
              <p className="text-xs text-muted-foreground" data-testid="channel-pick-reason">
                {channelBlock}
              </p>
            )}
          </div>

          {/* Title — pre-filled from participants + date. Click to select and
              replace. After any keystroke the autofill is suppressed until the
              dialog reopens. On a channel only an email has one: its subject, which
              the receiver reads, so nothing is pre-filled. */}
          {(!channel || channel.byEmail) && (
            <div className="flex flex-col gap-1.5">
              <label className="text-[11px] uppercase tracking-widest text-muted-foreground">
                {destination?.titleLabel ?? (channel || mobile ? <Trans>Subject</Trans> : <Trans>Title</Trans>)}
              </label>
              <AutofillInput
                autofill={channel ? '' : autofillTitle}
                value={title}
                onChange={setTitle}
                data-testid="conversation-title-input"
              />
              {destination?.titleSuggestions && destination.titleSuggestions.length > 0 && (
                <div
                  className="rounded-md border bg-popover p-1 text-popover-foreground shadow-md"
                  data-testid="conversation-title-suggestions"
                >
                  {destination.titleSuggestions.map((s) => (
                    <button
                      key={s.name}
                      type="button"
                      className={cn(
                        'flex w-full items-center justify-between rounded-sm px-2 py-1.5 text-xs hover:bg-accent',
                        (title.trim() || autofillTitle).toLowerCase() === s.name.toLowerCase() &&
                          'bg-accent text-accent-foreground',
                      )}
                      onClick={() => setTitle(s.name)}
                    >
                      <span className="font-medium text-foreground">{s.name}</span>
                      <span className="text-muted-foreground">{s.meta}</span>
                    </button>
                  ))}
                </div>
              )}
              {destination?.titleHint && (
                <p className="text-xs text-muted-foreground" data-testid="conversation-title-hint">
                  {destination.titleHint(title.trim() || autofillTitle)}
                </p>
              )}
            </div>
          )}

          {/* Project — required for project-local conversations, optional for
              cross-user bundle conversations (stamped on the local Conversation
              and shipped as remote_project_id for the receiver's mapping). */}
          {!destination && (
            <div className="flex flex-col gap-1.5">
              <label className="text-[11px] uppercase tracking-widest text-muted-foreground">
                {isRemote ? <Trans>Project (optional)</Trans> : <Trans>Project</Trans>}
              </label>
              <Popover open={projectOpen} onOpenChange={setProjectOpen}>
                <PopoverTrigger asChild>
                  <Button
                    variant="outline"
                    role="combobox"
                    aria-expanded={projectOpen}
                    className="justify-between font-normal"
                    data-testid="new-conversation-project"
                  >
                    <ProjectIcon projectId={projectId} className="me-2" />
                    <span className={cn('flex-1 truncate text-start', !selectedProject && 'text-muted-foreground')}>
                      {selectedProject?.displayName ?? (isRemote ? t`No project` : t`Select a project`)}
                    </span>
                    <ChevronDown className="h-4 w-4 opacity-50" />
                  </Button>
                </PopoverTrigger>
                <PopoverContent className="w-[--radix-popover-trigger-width] p-0" align="start">
                  <Command>
                    <CommandInput placeholder={t`Search projects…`} />
                    <CommandList>
                      <CommandEmpty>
                        <Trans>No projects found.</Trans>
                      </CommandEmpty>
                      {projects.map((p) => (
                        <CommandItem
                          key={p.id}
                          value={`${p.displayName} ${p.id}`}
                          onSelect={() => {
                            setProjectId(p.id ?? '');
                            setProjectOpen(false);
                          }}
                          className="cursor-pointer"
                        >
                          <ProjectIcon projectId={p.id} className="me-2" />
                          <span className="truncate">{p.displayName}</span>
                          <Check className={cn('ms-auto h-4 w-4', p.id === projectId ? 'opacity-100' : 'opacity-0')} />
                        </CommandItem>
                      ))}
                    </CommandList>
                  </Command>
                </PopoverContent>
              </Popover>
            </div>
          )}

          {/* Initial message — required: a conversation always starts with one. */}
          <div className="flex flex-col gap-1.5">
            <label className="text-[11px] uppercase tracking-widest text-muted-foreground">
              {mobile ? t`Message` : t`Initial message`}
            </label>
            <textarea
              className="min-h-[80px] rounded-md border border-input bg-transparent px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              value={initialMessage}
              onChange={(e) => setInitialMessage(e.target.value)}
              onPaste={handlePaste}
              placeholder={isRemote ? t`Say hi…` : t`Type your first message…`}
              data-testid="initial-message-input"
            />
          </div>

          {/* Attachments — dropzone for file drag/drop + small menu for File/Asset. A message body only
              the desktop packs, so the hub page offers none; on a channel, only what is already attached shows. */}
          {(dataContext.caps.localFiles || destination) && (!channel || attached) && (
            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between">
                <label className="text-[11px] uppercase tracking-widest text-muted-foreground">
                  <Trans>Attachments</Trans>
                </label>
                {!destination && !channel && (
                  <div className="flex items-center gap-2">
                    <label
                      className={cn('inline-flex items-center gap-1.5 text-xs text-foreground', !owner && 'opacity-50')}
                      data-testid="create-task-checkbox"
                    >
                      <Checkbox
                        className="h-3.5 w-3.5"
                        checked={willCreateTask}
                        onCheckedChange={(v) => setCreateTask(v === true)}
                        disabled={busy || !owner}
                      />
                      <Trans>Create task</Trans>
                    </label>
                    <AttachMenu
                      assetRefs={assetRefs}
                      onAssetRefsChange={setAssetRefs}
                      onFilesPicked={addFiles}
                      disabled={busy}
                      hideAssetList
                      // A prompt runs on another participant's machine — only a remote conversation has one.
                      onPromptPicked={isRemote && callPrompt === null ? () => setCallPrompt('') : undefined}
                    />
                  </div>
                )}
              </div>
              {!destination && willCreateTask && owner && ownerOptions.length > 1 && (
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Trans>Owner:</Trans>
                  <Select value={owner.email} onValueChange={setOwnerEmail} disabled={busy}>
                    <SelectTrigger className="h-7 w-auto gap-2 text-xs" data-testid="task-owner-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {ownerOptions.map((p) => (
                        <SelectItem key={p.email} value={p.email} className="text-xs">
                          {p.name || p.email}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              )}
              {/* Asset chips render below the label row, not inside it: inside a
                flex row the chip list sizes to its content (min-width:auto),
                so a long asset label pushes the row past the dialog edge
                instead of truncating. */}
              <AssetRefChips assetRefs={assetRefs} onChange={setAssetRefs} disabled={busy} />
              {callPrompt !== null && !destination && (
                <div className="relative" data-testid="new-conversation-prompt">
                  <Textarea
                    autoFocus
                    className="pe-8 font-mono text-xs md:text-xs"
                    value={callPrompt}
                    onChange={(e) => setCallPrompt(e.target.value)}
                    disabled={busy}
                    placeholder={t`Prompt — they approve it, it runs once on their machine…`}
                    data-testid="new-conversation-prompt-input"
                  />
                  <button
                    type="button"
                    className="absolute end-2 top-2 text-muted-foreground hover:text-foreground"
                    onClick={() => setCallPrompt(null)}
                    disabled={busy}
                    title={t`Remove prompt`}
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}
              <FileAttachmentPicker files={files} onChange={setFiles} disabled={busy} />
            </div>
          )}

          {error && (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          )}
        </div>

        <div className="flex items-center gap-2 pt-2">
          <SendProgressNotice busy={busy} hasAttachments={files.length > 0 || assetRefs.length > 0} />
          <div className={mobile ? 'flex min-w-0 flex-1 gap-2 [&_button]:min-h-11' : 'ms-auto flex gap-2'}>
            <Button variant="outline" onClick={onClose} disabled={busy}>
              <Trans>Cancel</Trans>
            </Button>
            <Button
              onClick={() => void handleCreate()}
              disabled={!canCreate}
              className={cn('gap-1.5', mobile && 'flex-1')}
              data-testid="new-conversation-submit"
            >
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
              {busy
                ? destination || room
                  ? t`Sending…`
                  : t`Creating…`
                : (destination?.sendLabel ?? (mobile && initialMessage.trim() ? t`Send message` : t`Create`))}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
