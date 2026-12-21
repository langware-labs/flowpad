import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Check, Download, FolderOpen, Loader2, Lock, MessageSquarePlus, Send, X } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import {
  Conversation,
  PrefKey,
  checkShareAttachments,
  type GitignoredReference,
  hasRemoteParticipant,
  hasSomethingToSend,
  mintInviteLink,
  credentialsService,
  FSRef,
  normalizeEmail,
  TypeId,
  type Project,
  type ConversationParticipant,
  type ConversationSendPayload,
  type SealedSealResult,
  type UnshippableReference,
  withoutReferences,
} from '@sdk';
import { useInstancePreferences } from '@sdk/react/hooks';
import { useShareOwnerProject } from '@src/hooks/use-share-owner-project';
import { useLinkProjectToCloud } from '@src/hooks/use-link-project-to-cloud';
import { useShareProjectMembership } from '@src/hooks/use-share-project-membership';
import { ConnectGithubButton } from '@src/components/git/ConnectGithubButton';
import { WikiButton } from '@src/components/wiki-tip/WikiButton';
import { SecretVaultPicker } from '@src/components/credentials/SecretVaultPicker';
import { usePreShare } from '@src/hooks/use-pre-share';
import { useEntity } from '@src/hooks/entity-hooks';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { useAuth } from '@sdk/react/hooks';
import { useContext as useDataContext } from '@src/hooks/useContext';
import { useSendToConversation, type SendTarget } from '@src/hooks/use-send-to-conversation';
import { useConversationsForContacts } from '@src/hooks/use-conversations-for-contacts';
import { useAutoTitle } from '@src/hooks/use-auto-title';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import { guardCloudAction } from '@src/services/privacy-guard';
import { useLocalUser } from '@src/components/conversation/useLocalUser';
import { SendProgressNotice } from '@src/components/conversation/SendProgressNotice';
import type { ShareSource, SharePrepPayload } from '@src/hooks/share-sources';
import { type CarriedEntity, DownloadMessageDialog } from '@src/components/share-to-conversation/DownloadMessageForm';
import { GitignoredNotice } from '@src/components/share-to-conversation/GitignoredNotice';
import { runGitShareFix, useGitSharePreflight } from '@src/hooks/use-git-share-preflight';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { AddressBookButton } from '@src/components/contact-picker/AddressBookButton';
import { FileAttachmentPicker, useFileStateAttach } from '@src/components/conversation/FileAttachmentPicker';
import { deriveConversationTitle } from '@src/components/conversation/conversation-title';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Button } from '@src/components/ui/button';
import { Checkbox } from '@src/components/ui/checkbox';
import { Tabs, TabsList, TabsTrigger } from '@src/components/ui/tabs';
import { Input } from '@src/components/ui/input';
import { CopyButton } from '@src/components/ui/copy-button';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { formatTimeAgo } from '@src/utils/format-time-ago';

interface ShareToConversationDialogProps {
  open: boolean;
  onClose: () => void;
  /** What is being shared. Performs its own prep (entity refs / Task / Spec
   *  mint) on submit; never creates a conversation. */
  source: ShareSource;
  /** Scope existing-conversation results to a single project. Defaults to the active project. */
  projectId?: string | null;
  /** Pre-fill the "Note" textarea (e.g. a feed entry's suggested message text).
   *  Read once when the dialog opens; the user can edit or clear it. */
  defaultNote?: string;
  /** Seed the contact picker so an existing conversation is pre-selected
   *  (e.g. the feed's suggested support conversation). Read once on open. */
  initialParticipants?: ConversationParticipant[];
  /** Start a credential share with its secret values selected. */
  initialShareValues?: boolean;
  /** The initial delivery route when values are selected. */
  initialValuesRoute?: 'secured' | 'manager';
  /** Fires with the conversation id once a share succeeds (before the user
   *  closes the success screen) — lets callers dismiss the source surface. */
  onShared?: (conversationId: string) => void;
  /** Replace the default send (sendReply / createAndSendConversation) with a
   *  custom commit — e.g. message forward, which POSTs the forward action
   *  instead of add_message. Receives the chosen target + the prepared
   *  payload; must return the conversation id (or null on failure). The
   *  dialog still owns prep, busy/error state, and the success screen. */
  commit?: (target: SendTarget, payload: ConversationSendPayload) => Promise<string | null>;
  /** Hide the Title input — the source already supplies a `defaultTitle` and
   *  the user has no reason to edit it (e.g. forwarding a diagnosis). The
   *  effective title still derives from the source default. */
  hideTitle?: boolean;
  /** Hide the Note textarea — the attached entity carries the meaning, so a
   *  personal note is noise (e.g. forwarding a diagnosis). A `defaultNote`, if
   *  given, is still sent as the message caption. */
  hideNote?: boolean;
  /** Override the Title input placeholder (e.g. collaboration framing instead
   *  of the default "What do you need help with?"). */
  titlePlaceholder?: string;
  /** Override the submit button label (e.g. "Send invite" for Collaborate).
   *  Defaults to "Share". */
  submitLabel?: string;
  /** Override the dialog heading (e.g. "Collaborate on this session").
   *  Defaults to "Share". */
  heading?: string;
}

const MAX_CONVERSATIONS = 5;

/** The role Fix gives a non-member: one that can read the project's files, so the share goes by git. */
const FIX_ROLE = 'reader';

/** Sentinel for the "start a new conversation" row (never a real UUID). */
const NEW_CONVERSATION = '__new__';

/** Shared styling for a selectable conversation row; `dashed` marks the "new" row. */
const rowClasses = (isSelected: boolean, dashed = false) =>
  cn(
    'flex w-full items-center gap-2 rounded-md border px-2 py-1.5 text-start text-xs text-foreground disabled:pointer-events-none disabled:opacity-50',
    dashed && 'border-dashed',
    isSelected ? 'border-primary bg-primary/10 ring-1 ring-primary/40' : 'border-input bg-background hover:bg-muted/50',
  );

/**
 * The single contact-first share screen. Pick recipients (typeahead +
 * address-book multi-select) → see the conversations you already have with all
 * of them → click one to share into it, or start a new one. First contact = one
 * conversation + one invite; later shares thread into the existing conversation
 * with no new invite (the duplicate-conversation/email fix).
 */
/**
 * The backend's machine code for a refused share.
 *
 * Graph actions put theirs at `data.data.code` (`ProjectPublishBlocked.data()`),
 * NOT at `data.error_code` where `describeApiError` looks. Only one code is
 * branched on — everything else is shown in the backend's own words.
 */
function shareFailureCode(error: unknown): string {
  const e = error as { response?: { data?: { data?: { code?: unknown } } } } | null;
  const code = e?.response?.data?.data?.code;
  return typeof code === 'string' ? code : '';
}

export function ShareToConversationDialog({
  open,
  onClose,
  source,
  projectId,
  defaultNote,
  initialParticipants,
  initialShareValues = false,
  initialValuesRoute = 'secured',
  onShared,
  commit,
  hideTitle,
  hideNote,
  titlePlaceholder,
  submitLabel,
  heading,
}: ShareToConversationDialogProps) {
  const { t } = useLingui();
  // A thing share (the source says so): always a new conversation titled
  // "<Name> has shared <thing>", copy vs git decided by project membership, and
  // a link at the end. A custom commit (a forward) keeps its own behavior.
  const thingShare = !!source.shareAsThing && !commit;
  const { navigation } = useDockNavigation();
  const ctx = useDataContext();
  const { cloudUser } = useAuth();
  const { localUser } = useLocalUser();
  const ensureCloudLogin = useCloudLoginGate();
  const { send, busy: sendBusy, error, resetDraft } = useSendToConversation();
  // Busy state for custom commits — useSendToConversation only tracks its own.
  const [commitBusy, setCommitBusy] = useState(false);
  // What a download carries: exactly what Share would send (`source.prepare`), minus the recipients.
  const [downloadRefs, setDownloadRefs] = useState<CarriedEntity[] | null>(null);
  const { linkProject, linking } = useLinkProjectToCloud();
  const busy = sendBusy || commitBusy || linking;
  const { preferences } = useInstancePreferences();
  const owner = useShareOwnerProject(source.ownerRef, open);
  const [linkedProject, setLinkedProject] = useState<Project | null>(null);
  const owningProject = linkedProject ?? owner.project;
  const [step, setStep] = useState<'loading' | 'preshare' | 'secret-vault' | 'changes' | 'link' | 'compose'>('loading');
  // The type's own pre-share step (a credential needs its project's secret manager) — shown first.
  const preShare = usePreShare(source.preShareRef, open);
  const [preShareDone, setPreShareDone] = useState(false);
  const [preShareBusy, setPreShareBusy] = useState(false);
  // A credential's values: off = only its description travels; on = by secured transfer or a secret manager.
  const [shareValues, setShareValues] = useState(false);
  const [valuesRoute, setValuesRoute] = useState<'secured' | 'manager'>('secured');
  const secureValues = shareValues && valuesRoute === 'secured';
  const [sealOutcome, setSealOutcome] = useState<SealedSealResult | null>(null);
  const [dontAsk, setDontAsk] = useState(false);
  const [noteExpanded, setNoteExpanded] = useState(false);
  const [excludedRefs, setExcludedRefs] = useState<Set<string>>(new Set());
  const [skipMembership, setSkipMembership] = useState(false);
  const [roleChoices, setRoleChoices] = useState<Record<string, string[]>>({});
  const shareInFlight = useRef(false);
  const openGeneration = useRef(0);
  useEffect(
    () => () => {
      openGeneration.current += 1;
    },
    [open],
  );
  const openRef = useRef(open);
  openRef.current = open;
  const sourceRemoved =
    !!source.previewAssets?.length && source.previewAssets.every((a) => excludedRefs.has(a.ref.toString()));

  const [participants, setParticipants] = useState<ConversationParticipant[]>([]);
  const membershipRecipients = useMemo(
    () => participants.map((p) => p.email || p.user_id || '').filter(Boolean),
    [participants],
  );
  const membership = useShareProjectMembership(
    owningProject,
    membershipRecipients,
    open && owningProject?.remote === true && !source.accessGrantRef && !sourceRemoved,
  );
  const roleProjectRef = useRef(owningProject?.id);
  useEffect(() => {
    const projectChanged = roleProjectRef.current !== owningProject?.id;
    roleProjectRef.current = owningProject?.id;
    setRoleChoices((current) =>
      projectChanged
        ? {}
        : Object.fromEntries(Object.entries(current).filter(([recipient]) => membershipRecipients.includes(recipient))),
    );
    setSkipMembership(false);
  }, [membershipRecipients, owningProject?.id]);
  // No role until the sender presses Fix on a non-member (which picks Member).
  const selectedRoles = Object.fromEntries(membership.nonMembers.map((r) => [r, roleChoices[r] ?? []]));
  const [titleInput, setTitleInput] = useState('');
  const [note, setNote] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const { handlePaste } = useFileStateAttach(setFiles, {
    enabled: !busy && !!source.supportsFiles,
    setText: setNote,
  });
  const [attachTranscript, setAttachTranscript] = useState(true);
  // "Create bookmark" opt-in (default off): the receiver mints a favorite
  // pointing at the shared asset when it installs. Only offered for bookmarkable
  // sources (assets/artifacts).
  const [createBookmark, setCreateBookmark] = useState(false);
  // Conversation-scoped "Git sharing" opt-in: when on (and the asset is
  // eligible), the share rides the asset's Git origin instead of copied bytes.
  // Initialized from the selected conversation (new → off) and committed on
  // submit so later replies inherit it. Only meaningful for git-capable sources.
  // Which conversation row is selected (a conversation id, or NEW_CONVERSATION).
  // Click selects; double-click or the Share button commits.
  const [selected, setSelected] = useState<string>(NEW_CONVERSATION);
  const [sharedConversationId, setSharedConversationId] = useState<string | null>(null);
  // The invite link to the new conversation, shown once on the success screen.
  // The hub keeps only a hash of it, so it can't be shown again later.
  const [shareLink, setShareLink] = useState<string | null>(null);
  const [shareLinkError, setShareLinkError] = useState<string | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  // Attachments that would arrive EMPTY (a session whose transcript is gone). Found before anything is
  // created or anyone is invited; the notice offers to send without them. `canSendWithout` is false when
  // nothing else would be sent, so the offer is not made for a message with nothing in it.
  const [unshippable, setUnshippable] = useState<{
    existingId: string | null;
    gaps: UnshippableReference[];
    canSendWithout: boolean;
  } | null>(null);
  // Attachments whose copy would carry files git excludes (often private). Shown before anything is
  // created; "Send anyway" sends them.
  const [gitignored, setGitignored] = useState<{ existingId: string | null; items: GitignoredReference[] } | null>(
    null,
  );
  // A non-null id is the single source of truth for "share succeeded".
  const shared = sharedConversationId !== null;

  const effectiveProjectId = projectId ?? ctx.project?.id ?? null;
  const matches = useConversationsForContacts(participants, effectiveProjectId, open);
  const conversations = useMemo(() => matches.conversations.slice(0, MAX_CONVERSATIONS), [matches.conversations]);
  // Default selection follows the list: the latest existing conversation
  // (sorted updated_date desc by the hook), or "start new" when there are none.
  // Keyed on the latest id (not the array ref) so a background refetch that
  // returns the same list doesn't clobber the user's current selection.
  const latestConvId = conversations[0]?.id ?? null;
  useEffect(() => {
    setSelected(thingShare ? NEW_CONVERSATION : (latestConvId ?? NEW_CONVERSATION));
  }, [latestConvId, thingShare]);
  const newConvTitle = useAutoTitle(open, participants);

  // Seed values are read once at open (via refs) so a caller passing a fresh
  // array/string each render can't re-run the reset effect and clobber edits.
  const defaultNoteRef = useRef(defaultNote);
  defaultNoteRef.current = defaultNote;
  const initialParticipantsRef = useRef(initialParticipants);
  initialParticipantsRef.current = initialParticipants;

  // Single share gate: in Local (private) mode the cloud is off-limits, so the
  // share dialog never opens — all 7 share surfaces funnel through here. The
  // guard raises the one standardized "Sharing disabled in Local mode" notice.
  useEffect(() => {
    if (!open) return;
    if (!guardCloudAction('share')) {
      onClose();
    }
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    setParticipants(initialParticipantsRef.current ?? []);
    setTitleInput('');
    setNote(defaultNoteRef.current ?? '');
    setFiles([]);
    setNoteExpanded(!!defaultNoteRef.current?.trim());
    setExcludedRefs(new Set());
    setRoleChoices({});
    setSkipMembership(false);
    setLinkedProject(null);
    setDontAsk(false);
    setPreShareDone(false);
    setShareValues(initialShareValues);
    setValuesRoute(initialValuesRoute);
    setStep('loading');
    setAttachTranscript(true);
    setCreateBookmark(false);
    setSharedConversationId(null);
    setShareLink(null);
    setShareLinkError(null);
    setLocalError(null);
    setUnshippable(null);
    setGitignored(null);
    resetDraft();
  }, [open, resetDraft]);

  // After the changes step (if any): ask to link an unlinked project, else compose.
  const linkOrCompose = useCallback(
    () =>
      setStep(
        owningProject && !owningProject.remote && preferences.get(PrefKey.SHARE_CLOUD_LINK) === 'ask'
          ? 'link'
          : 'compose',
      ),
    [owningProject, preferences],
  );
  const continueSharing = () => {
    if (dontAsk) preferences.set(PrefKey.SHARE_CLOUD_LINK, 'skip');
    setStep('compose');
  };
  const linkOwner = async () => {
    if (!owningProject) return;
    setLocalError(null);
    const generation = openGeneration.current;
    try {
      const canonical = await linkProject(owningProject);
      if (!openRef.current || generation !== openGeneration.current) return;
      setLinkedProject(canonical);
      continueSharing();
    } catch (err) {
      if (openRef.current && generation === openGeneration.current)
        setLocalError(errorMessage(err, t`Could not link this project.`));
    }
  };

  const isRemote = hasRemoteParticipant(participants);
  const recipientEmails = useMemo(
    () => participants.map((p) => normalizeEmail(p.email) || '').filter((e) => !!e && e.includes('@')),
    [participants],
  );
  // The title is always editable. When the user hasn't typed one, fall back to
  // the source default / auto-generated title (shown as the input's placeholder).
  // `requiresTitle` sources have no fallback — the user must type one.
  const senderName = localUser?.name || cloudUser?.name || cloudUser?.email || t`Someone`;
  const sharedThing = source.label;
  const defaultTitle = source.requiresTitle
    ? ''
    : thingShare
      ? t`${senderName} has shared ${sharedThing}`
      : (source.defaultTitle ?? newConvTitle);
  const effectiveTitle = (titleInput.trim() || defaultTitle).trim();
  const titleOk = !source.requiresTitle || titleInput.trim().length > 0;
  const canStartNew = participants.length > 0 && (isRemote || !!effectiveProjectId) && titleOk;
  const hasContacts = participants.length > 0;
  const isNewSelected = selected === NEW_CONVERSATION;

  // Git sharing: eligibility is asset-only (backend preflight); the toggle's
  // initial value follows the selected conversation's remembered default.
  const gitCapable = source.gitPreflightRef != null && !sourceRemoved;
  const preflight = useGitSharePreflight(source.gitPreflightRef, open && gitCapable);
  // A share that must also grant access (a Project). The entity is loaded in
  // full because `APIEntity.share` POSTs `this.toJSON()` — a husk instance
  // would send a husk body.
  const grantRef = sourceRemoved ? undefined : source.accessGrantRef;
  const { data: grantEntity } = useEntity<Project>(grantRef ?? null);
  const [needsGitHub, setNeedsGitHub] = useState(false);
  const retryAfterConnect = useRef<(() => void) | null>(null);
  // Every share carries the git pointer AND a copy when the asset is committed
  // and pushed; each receiver opens it by git if it can, else from the copy.
  // Uncommitted or unpushed changes are asked about first, before anything else.
  const carriesGit = gitCapable && preflight.available;
  useEffect(() => {
    if (!open || step !== 'loading' || owner.loading || !preferences.isLoaded) return;
    if (!preShare.answered) return;
    if (preShare.answer?.needed && !preShareDone) {
      setStep('preshare');
      return;
    }
    if (gitCapable && !preflight.answered) return;
    if (gitCapable && preflight.fix) setStep('changes');
    else linkOrCompose();
  }, [
    open,
    step,
    owner.loading,
    preferences.isLoaded,
    preShare.answered,
    preShare.answer,
    preShareDone,
    gitCapable,
    preflight.answered,
    preflight.fix,
    linkOrCompose,
  ]);
  const preShareFinished = useCallback(() => {
    setPreShareDone(true);
    // The credential/manifest changed: the project's Git state did too — ask again before composing.
    preflight.refetch();
    setStep('loading');
  }, [preflight]);
  const publishToVault = useCallback(
    async (vault: string) => {
      const answer = preShare.answer;
      if (!answer?.project_id || !answer.name) return;
      setPreShareBusy(true);
      try {
        await credentialsService.publish(answer.name, answer.project_id, vault);
        preShareFinished();
      } catch (err) {
        setLocalError(errorMessage(err, t`Could not publish to vault ${vault}.`));
      } finally {
        setPreShareBusy(false);
      }
    },
    [preShare.answer, preShareFinished, t],
  );
  const continuePreShare = useCallback(() => {
    const answer = preShare.answer;
    if (!shareValues || valuesRoute === 'secured') return preShareFinished();
    if (answer?.vaults?.length) return void publishToVault(answer.vaults[0]);
    setStep('secret-vault');
  }, [preShare.answer, shareValues, valuesRoute, preShareFinished, publishToVault]);
  const [fixBusy, setFixBusy] = useState(false);
  const revealChangedPath = useCallback(() => {
    const path = preflight.path;
    if (!path) return;
    void new FSRef(path, new TypeId('compute_node', '@local'))
      .open({ select: true })
      .catch((error) => notify.error({ title: t`Could not open in Finder`, message: errorMessage(error, path) }));
  }, [preflight.path, t]);
  const commitChanges = useCallback(async () => {
    const ref = source.gitPreflightRef;
    if (!ref || !preflight.fix) return;
    setFixBusy(true);
    setLocalError(null);
    try {
      const res = await runGitShareFix(ref, preflight.fix);
      if (!res.ok) {
        setLocalError(
          res.kind === 'conflict'
            ? t`Someone else changed this file on the remote. Resolve the conflict in Git, then share again.`
            : res.message || t`Git could not commit or push this file.`,
        );
        return;
      }
      linkOrCompose();
    } catch (e) {
      setLocalError(errorMessage(e, t`Git could not commit or push this file.`));
    } finally {
      setFixBusy(false);
    }
  }, [source.gitPreflightRef, preflight.fix, t, linkOrCompose]);
  const canShareSelected =
    !(sourceRemoved && !note.trim() && !files.length) &&
    (skipMembership || (membership.status !== 'loading' && membership.status !== 'error')) &&
    (isNewSelected ? canStartNew : conversations.some((c) => c.id === selected));

  // The grant landed: finish the share that asked for it.
  const onGithubConnected = () => {
    setNeedsGitHub(false);
    setLocalError(null);
    const retry = retryAfterConnect.current;
    retryAfterConnect.current = null;
    retry?.();
  };

  const doShare = async (
    existingId: string | null,
    dropRefs?: ReadonlySet<string>,
    opts: { includeGitignored?: boolean } = {},
  ) => {
    if (busy || shareInFlight.current) return;
    shareInFlight.current = true;
    setCommitBusy(true);
    try {
      setLocalError(null);
      setUnshippable(null);
      setGitignored(null);
      // Fail closed: Git is on but the asset isn't (yet) eligible. Never fall back
      // to a silent copy — the sender must turn Git off to share it as a copy.
      if (isRemote) {
        const gate = await ensureCloudLogin();
        if (!gate.ok) {
          setLocalError(gate.error);
          return;
        }
      }
      let payload: ConversationSendPayload;
      try {
        const prepared: SharePrepPayload = sourceRemoved
          ? { assetReferences: [], sharedContextEntities: [], files }
          : await source.prepare({
              recipientEmails,
              senderName: localUser?.name ?? null,
              senderId: localUser?.id ?? null,
              title: effectiveTitle,
              projectId: effectiveProjectId,
              attachTranscript,
              files,
            });
        // `createBookmark` can only be true when the checkbox rendered, which
        // requires `source.bookmarkable` — no need to re-check it here. Git mode
        // (on + eligible) sets the body transfer policy; it's independent of the
        // Create Bookmark opt-in.
        let mergedShareConfig = prepared.shareConfig ?? source.shareConfig;
        if (carriesGit) mergedShareConfig = { ...(mergedShareConfig ?? {}), transferMode: 'both' as const };
        if (createBookmark) mergedShareConfig = { ...(mergedShareConfig ?? {}), createBookmark: true };
        if (opts.includeGitignored) mergedShareConfig = { ...(mergedShareConfig ?? {}), includeGitignored: true };
        payload = {
          text: note.trim(),
          files: prepared.files,
          assetReferences: prepared.assetReferences,
          sharedContextEntities: prepared.sharedContextEntities,
          shareConfig: mergedShareConfig,
        };
        payload = withoutReferences(payload, excludedRefs);
        if (sourceRemoved && !hasSomethingToSend(payload)) {
          setLocalError(t`There is nothing left to send — add a message first.`);
          return;
        }
        if (dropRefs) {
          // "Send without it": the references that would arrive empty come off the message AND off the
          // shared context, so the conversation is never left pointing at something that was not sent.
          payload = withoutReferences(payload, dropRefs);
          if (!hasSomethingToSend(payload)) {
            setLocalError(t`There is nothing left to send — add a message first.`);
            return;
          }
        } else {
          // Ask BEFORE anything is created: sharing into a new conversation creates it and invites the
          // recipient first, so a refusal after that would leave them holding an empty conversation.
          // Fail open — if the check itself cannot run, the send's own refusal is still the backstop.
          let gaps: UnshippableReference[] = [];
          let excluded: GitignoredReference[] = [];
          try {
            const check = await checkShareAttachments(payload.assetReferences ?? [], {
              transferMode: carriesGit ? 'both' : 'copy',
            });
            gaps = check.unshippable;
            excluded = check.gitignored;
          } catch (checkErr) {
            console.warn('[share] could not check the attachments', checkErr);
          }
          if (gaps.length > 0) {
            const without = withoutReferences(payload, new Set(gaps.map((g) => g.type_id)));
            setUnshippable({ existingId, gaps, canSendWithout: hasSomethingToSend(without) });
            return;
          }
          if (excluded.length > 0 && !opts.includeGitignored) {
            setGitignored({ existingId, items: excluded });
            return;
          }
        }
        // Grant BEFORE sending. The message is only the channel: without a role on
        // the project the hub never pushes the row, and the recipient gets a note
        // about files they cannot install. Failing here aborts the send rather than
        // promising something that will not arrive.
        if (grantRef) {
          if (!grantEntity) {
            setLocalError(t`Still loading this project — try again in a moment.`);
            return;
          }
          if (!recipientEmails.length) {
            setLocalError(t`Add someone with an email address to share this project with.`);
            return;
          }
          try {
            await grantEntity.share(recipientEmails);
            setNeedsGitHub(false);
          } catch (e) {
            // The one refusal with a one-click fix; everything else the backend
            // explains better than a guess here.
            if (shareFailureCode(e) === 'github_not_connected') {
              retryAfterConnect.current = () => void doShare(existingId);
              setNeedsGitHub(true);
              return;
            }
            setLocalError(errorMessage(e, t`This project could not be shared.`));
            return;
          }
        }
        if (!skipMembership && (membership.status === 'error' || membership.status === 'loading')) {
          setLocalError(membership.error ?? t`Checking project membership…`);
          return;
        }
        if (!skipMembership) await membership.invite(selectedRoles);
        const target: SendTarget = existingId
          ? { kind: 'existing', conversationId: existingId }
          : {
              kind: 'new',
              params: {
                // The shared thing's own project travels with the conversation, so the
                // receiver knows where it came from; failing that, a remote share drops
                // the active project (it would be arbitrary).
                project_id: owningProject?.id ?? (isRemote ? null : effectiveProjectId),
                members: participants,
                title: effectiveTitle,
                shared_context_entities: payload.sharedContextEntities,
              },
            };
        let convId: string | null;
        if (commit) {
          convId = await commit(target, payload);
        } else {
          convId = await send(target, payload);
        }
        if (convId && secureValues && preShare.answer?.typeid) {
          // Secured transfer: sealed on this computer for the conversation's other members, posted as an opaque
          // envelope. A member with no device key gets the description only (their chip says so).
          try {
            setSealOutcome(await credentialsService.sealedSeal(preShare.answer.typeid, convId));
          } catch (sealErr) {
            setLocalError(
              errorMessage(sealErr, t`The credential was shared, but its values could not be sent securely.`),
            );
          }
        }
        if (convId && shareValues && valuesRoute === 'manager' && preShare.answer?.typeid) {
          // Secret manager: the vault carries the values; record the share so each receiver's Fetch reports back
          // (delivered, then the credential's test on their machine). A failure only loses that status.
          await credentialsService.sealedTrack(preShare.answer.typeid, convId).catch(() => undefined);
        }
        if (convId) {
          setSharedConversationId(convId);
          onShared?.(convId);
          if (thingShare && isRemote) {
            try {
              const link = await mintInviteLink(new TypeId('conversation', convId));
              setShareLink(link.url);
            } catch (linkErr) {
              setShareLinkError(errorMessage(linkErr, t`The share was sent, but a link could not be created.`));
            }
          }
        }
      } catch (err: unknown) {
        setLocalError(err instanceof Error ? err.message : 'Failed to share');
      }
    } finally {
      shareInFlight.current = false;
      setCommitBusy(false);
    }
  };

  // Download = this share as a file: the same prep Share runs, so every kind of share (a session's
  // transcript, an asset, an artifact) carries what it would have sent. Files picked here cannot ride
  // an export yet — only entities.
  const openDownload = async () => {
    setLocalError(null);
    try {
      const prepared: SharePrepPayload = sourceRemoved
        ? { assetReferences: [], sharedContextEntities: [] }
        : await source.prepare({
            recipientEmails: [],
            senderName: localUser?.name ?? null,
            senderId: localUser?.id ?? null,
            title: effectiveTitle,
            projectId: effectiveProjectId,
            attachTranscript,
            files,
          });
      const refs = [...new Set(prepared.assetReferences)].filter((ref) => !excludedRefs.has(ref));
      setDownloadRefs(refs.map((typeid, i) => ({ typeid, label: i === 0 ? source.label : typeid })));
    } catch (e) {
      setLocalError(errorMessage(e, t`This could not be prepared for download.`));
    }
  };

  const shownError = localError ?? error;

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o && !busy) onClose();
      }}
    >
      <DialogContent className="sm:max-w-md" data-testid="share-to-conversation-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Send className="h-5 w-5 text-primary rtl:-scale-x-100" />
            {heading ?? <Trans>Share</Trans>}
            {!shared && step === 'compose' && owningProject && !owningProject.remote && (
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-6 w-6 text-amber-500"
                disabled={busy}
                onClick={() => void linkOwner()}
                title={t`Not linked to cloud — recipients get a copy. Click to link & track.`}
                aria-label={t`Link project to cloud`}
                data-testid="share-untracked"
              >
                <AlertTriangle className="h-4 w-4" />
              </Button>
            )}
          </DialogTitle>
        </DialogHeader>
        {downloadRefs && <DownloadMessageDialog open onClose={() => setDownloadRefs(null)} initial={downloadRefs} />}

        {!shared && step === 'loading' ? (
          <div className="flex justify-center p-6">
            <Loader2 className="h-5 w-5 animate-spin" />
          </div>
        ) : !shared && step === 'preshare' ? (
          <div className="flex flex-col gap-5 text-sm" data-testid="share-preshare-step">
            <div>
              <h2 className="text-lg font-semibold">{preShare.answer?.title || source.label}</h2>
              <p className="text-muted-foreground">{preShare.answer?.detail}</p>
            </div>
            {preShare.answer?.kind === 'credential_values' && (
              <div className="flex flex-col gap-3" data-testid="share-preshare-values">
                <label className="flex items-start gap-2">
                  <Checkbox
                    className="mt-0.5"
                    checked={shareValues}
                    onCheckedChange={(v) => setShareValues(v === true)}
                    data-testid="share-values-checkbox"
                  />
                  <span>
                    <span className="font-medium">
                      <Trans>Share values</Trans>
                    </span>
                    <span className="block text-muted-foreground">
                      <Trans>
                        Also share the secret values, through a{' '}
                        <WikiButton wikiword="Secret managers" linkText={t`secret manager`} /> or by{' '}
                        <WikiButton wikiword="Secured transfer" linkText={t`secured transfer`} />.
                      </Trans>
                    </span>
                  </span>
                </label>
                {shareValues && (
                  <div className="flex flex-col gap-2 ps-6">
                    <Tabs value={valuesRoute} onValueChange={(v) => setValuesRoute(v as 'secured' | 'manager')}>
                      <TabsList>
                        <TabsTrigger value="secured" className="gap-1.5" data-testid="share-values-secured">
                          <Lock className="h-3.5 w-3.5" />
                          <Trans>Secured transfer</Trans>
                        </TabsTrigger>
                        <TabsTrigger value="manager" data-testid="share-values-manager">
                          <Trans>Secret manager</Trans>
                        </TabsTrigger>
                      </TabsList>
                    </Tabs>
                    <p className="text-xs text-muted-foreground" data-testid="share-values-route-note">
                      {valuesRoute === 'secured' ? (
                        <Trans>Sealed on this computer for each recipient's Flowpad — only they can open them.</Trans>
                      ) : preShare.answer?.vaults?.length ? (
                        <Trans>Published to the project's secret manager; recipients fetch them from there.</Trans>
                      ) : (
                        <Trans>This project has no secret manager yet — Share secrets continues to set one up.</Trans>
                      )}
                    </p>
                  </div>
                )}
              </div>
            )}
            {shownError && <p className="text-xs text-destructive">{shownError}</p>}
            <div className="flex flex-wrap items-center justify-end gap-3">
              <Button variant="outline" onClick={onClose} data-testid="share-preshare-cancel">
                <Trans>Cancel</Trans>
              </Button>
              <Button onClick={continuePreShare} disabled={preShareBusy} data-testid="share-preshare-continue">
                {shareValues ? <Trans>Share secrets</Trans> : <Trans>Continue</Trans>}
              </Button>
            </div>
          </div>
        ) : !shared && step === 'secret-vault' && preShare.answer?.project_id ? (
          <SecretVaultPicker
            projectId={preShare.answer.project_id}
            credential={preShare.answer.name}
            onCancel={() => setStep('preshare')}
            onDone={preShareFinished}
          />
        ) : !shared && step === 'changes' ? (
          <div className="flex flex-col gap-5 text-sm" data-testid="share-changes-step">
            <p>
              <Trans>
                <span className="font-medium">{source.label}</span> has changes. Commit before share?
              </Trans>
              {preflight.path && (
                <span
                  className="mt-1 flex items-center gap-1.5 text-[11px] text-muted-foreground"
                  data-testid="share-changes-path"
                >
                  <span className="min-w-0 truncate font-mono" dir="ltr" title={preflight.path}>
                    {preflight.path}
                  </span>
                  <CopyButton
                    value={preflight.path}
                    title={t`Copy path`}
                    className="shrink-0 hover:text-foreground"
                    testId="share-changes-path-copy"
                  />
                  <button
                    type="button"
                    className="shrink-0 hover:text-foreground"
                    title={t`Reveal in Finder/Explorer`}
                    aria-label={t`Reveal in Finder/Explorer`}
                    onClick={revealChangedPath}
                    data-testid="share-changes-path-reveal"
                  >
                    <FolderOpen className="h-3 w-3" />
                  </button>
                </span>
              )}
            </p>
            {shownError && <p className="text-xs text-destructive">{shownError}</p>}
            <div className="flex items-center justify-end gap-3">
              <button
                type="button"
                className="text-xs text-muted-foreground underline hover:text-foreground"
                disabled={fixBusy}
                onClick={linkOrCompose}
                data-testid="share-changes-skip"
              >
                <Trans>Share as is</Trans>
              </button>
              <Button
                className="px-6"
                onClick={() => void commitChanges()}
                disabled={fixBusy}
                data-testid="share-changes-commit"
              >
                {fixBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trans>Commit & share</Trans>}
              </Button>
            </div>
          </div>
        ) : !shared && step === 'link' ? (
          <div className="flex flex-col gap-5 text-sm" data-testid="share-cloud-link-step">
            <h2 className="text-lg font-semibold">
              <Trans>Track your shared assets</Trans>
            </h2>
            <div>
              <p>
                <Trans>Link project to cloud to securely and privately manage your shared assets.</Trans>
              </p>
              <WikiButton wikiword="Cloud sharing" linkText={t`Learn more`} className="mt-2" />
            </div>
            {shownError && <p className="text-xs text-destructive">{shownError}</p>}
            <div className="flex items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={dontAsk}
                  onChange={(e) => setDontAsk(e.target.checked)}
                  disabled={busy}
                />
                <Trans>Don’t show again</Trans>
              </label>
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  className="text-xs text-muted-foreground underline hover:text-foreground"
                  disabled={busy}
                  onClick={continueSharing}
                  data-testid="share-skip-link"
                >
                  <Trans>Skip</Trans>
                </button>
                <Button
                  className="bg-green-600 px-6 hover:bg-green-700"
                  onClick={() => void linkOwner()}
                  disabled={busy}
                  data-testid="share-link-project"
                >
                  {linking ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trans>Link</Trans>}
                </Button>
              </div>
            </div>
          </div>
        ) : shared ? (
          <div className="flex flex-col items-center gap-4 py-6 text-sm" data-testid="share-status">
            <div className="flex h-12 w-12 items-center justify-center rounded-full bg-green-500/15 text-green-600 dark:text-green-400">
              <Check className="h-6 w-6" />
            </div>
            <p className="font-medium text-foreground">
              <Trans>Shared</Trans>
            </p>
            {sealOutcome && (
              <p className="text-xs text-muted-foreground" data-testid="share-sealed-outcome">
                {sealOutcome.sealed_for.length ? (
                  <Trans>Values sealed for {sealOutcome.sealed_for.length} recipient(s).</Trans>
                ) : null}{' '}
                {sealOutcome.later?.length ? (
                  <Trans>{sealOutcome.later.length} will get them when they open the message in Flowpad.</Trans>
                ) : null}
              </p>
            )}
            {shareLink && (
              <div className="flex w-full flex-col gap-1.5" data-testid="share-link">
                <label className="text-[11px] uppercase tracking-widest text-muted-foreground">
                  <Trans>Link</Trans>
                </label>
                <div className="flex gap-2">
                  <Input readOnly value={shareLink} onFocus={(e) => e.target.select()} data-testid="share-link-url" />
                  <CopyButton
                    value={shareLink}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-md border px-3 text-sm"
                    iconClassName="h-4 w-4"
                    label={t`Copy`}
                    copiedLabel={t`Copied`}
                    testId="share-link-copy"
                  />
                </div>
                <p className="text-xs text-muted-foreground">
                  <Trans>Send this link to anyone you want to give access. It is shown only once.</Trans>
                </p>
              </div>
            )}
            {shareLinkError && <p className="text-xs text-destructive">{shareLinkError}</p>}
            <div className="flex gap-2">
              <Button variant="outline" onClick={onClose}>
                <Trans>Close</Trans>
              </Button>
              <Button
                onClick={() => {
                  if (sharedConversationId) {
                    navigation.openDock(DockPointer.forConversation(sharedConversationId));
                  }
                  onClose();
                }}
                disabled={!sharedConversationId}
                data-testid="share-open-message"
              >
                <Trans>Open message</Trans>
              </Button>
            </div>
          </div>
        ) : (
          // min-w-0: DialogContent is a grid; without it this item's min-width:auto
          // lets a long nowrap row title (the `truncate` spans) inflate the column
          // track past max-w-md, spilling every row outside the dialog.
          <div className="flex min-w-0 flex-col gap-4 text-sm">
            <div className="flex flex-col gap-1.5">
              <label className="text-[11px] uppercase tracking-widest text-muted-foreground">
                <Trans>To</Trans>
              </label>
              <div className="flex items-end gap-2">
                <div className="flex-1">
                  <ContactPicker
                    value={participants}
                    onChange={setParticipants}
                    excludeUserId={cloudUser?.id ?? ctx.user?.id}
                    enabled={open}
                    includeTeams
                    includeDeployments
                    testId="share-contact-picker"
                  />
                </div>
                <AddressBookButton
                  value={participants}
                  onChange={setParticipants}
                  excludeUserId={cloudUser?.id ?? ctx.user?.id}
                  enabled={open}
                  disabled={busy}
                />
              </div>
            </div>

            {membership.status === 'loading' && (
              <p className="text-xs text-muted-foreground">
                <Trans>Checking project membership…</Trans>
              </p>
            )}
            {membership.status === 'error' && (
              <div className="text-xs text-destructive">
                {membership.error}{' '}
                <button type="button" onClick={() => void membership.refresh()} className="underline">
                  <Trans>Retry</Trans>
                </button>
                <label className="mt-2 flex items-center gap-2 text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={skipMembership}
                    onChange={(event) => setSkipMembership(event.target.checked)}
                  />
                  <Trans>Share without project membership</Trans>
                </label>
              </div>
            )}
            {membership.status === 'ready' &&
              membership.nonMembers.map((recipient) =>
                roleChoices[recipient] === undefined ? (
                  <p
                    key={recipient}
                    className="-mt-2 flex flex-wrap items-center gap-x-2 text-xs text-amber-500"
                    data-testid="share-non-member"
                  >
                    <span>
                      <Trans>
                        <span className="font-medium">{recipient}</span> is not a member
                      </Trans>
                    </span>
                    <span className="text-muted-foreground">·</span>
                    <button
                      type="button"
                      className="font-medium underline hover:text-foreground"
                      disabled={busy || !membership.roles.includes(FIX_ROLE)}
                      onClick={() => setRoleChoices((current) => ({ ...current, [recipient]: [FIX_ROLE] }))}
                      data-testid="share-non-member-fix"
                    >
                      <Trans>Fix</Trans>
                    </button>
                    <span className="text-muted-foreground">·</span>
                    <WikiButton wikiword="Project roles" linkText={t`Learn more`} />
                  </p>
                ) : (
                  <div key={recipient} className="flex flex-col gap-1.5">
                    <label className="flex items-center gap-2 text-xs" htmlFor={`role-${recipient}`}>
                      <Trans>Project role</Trans>
                      <WikiButton wikiword="Project roles" />
                      {membership.nonMembers.length > 1 && (
                        <span className="truncate text-muted-foreground">{recipient}</span>
                      )}
                    </label>
                    <select
                      id={`role-${recipient}`}
                      className="rounded-md border border-input bg-background px-2 py-1.5 text-sm"
                      disabled={busy}
                      multiple
                      value={selectedRoles[recipient]}
                      onChange={(e) =>
                        setRoleChoices((current) => ({
                          ...current,
                          [recipient]: Array.from(e.target.selectedOptions, (option) => option.value),
                        }))
                      }
                      data-testid="share-project-role"
                    >
                      {membership.roles.map((role) => (
                        <option key={role} value={role}>
                          {role.charAt(0).toUpperCase() + role.slice(1)}
                        </option>
                      ))}
                    </select>
                  </div>
                ),
              )}

            {!hideTitle && (
              <div className="flex flex-col gap-1.5">
                <label className="text-[11px] uppercase tracking-widest text-muted-foreground">
                  <Trans>Title</Trans>
                </label>
                <Input
                  value={titleInput}
                  onChange={(e) => setTitleInput(e.target.value)}
                  placeholder={
                    titlePlaceholder ??
                    (source.requiresTitle ? t`What do you need help with?` : defaultTitle || t`Conversation title`)
                  }
                  disabled={busy}
                  data-testid="share-title-input"
                />
              </div>
            )}

            {!hideNote && !noteExpanded && (
              <button
                type="button"
                className="self-start text-xs text-muted-foreground hover:text-foreground"
                onClick={() => setNoteExpanded(true)}
                data-testid="share-add-note"
              >
                <Trans>Add note</Trans>
              </button>
            )}
            {!hideNote && noteExpanded && (
              <div className="flex flex-col gap-1.5">
                <label className="text-[11px] uppercase tracking-widest text-muted-foreground">
                  <Trans>Note (optional)</Trans>
                </label>
                <textarea
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  onPaste={handlePaste}
                  placeholder={t`Add a personal note…`}
                  rows={2}
                  disabled={busy}
                  className="w-full resize-none rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
                  data-testid="share-note-input"
                />
              </div>
            )}

            <div className="flex flex-wrap gap-2" data-testid="share-asset-chips">
              {source.previewAssets ? (
                source.previewAssets
                  .filter((a) => !excludedRefs.has(a.ref.toString()))
                  .map((asset) => (
                    <span
                      key={asset.ref.toString()}
                      className="inline-flex max-w-full items-center gap-1.5 rounded-md border bg-muted/40 px-2 py-1 text-xs"
                    >
                      <span className="truncate">{asset.label}</span>
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={t`Remove ${asset.label}`}
                        onClick={() => setExcludedRefs((current) => new Set([...current, asset.ref.toString()]))}
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))
              ) : (
                <span className="truncate rounded-md border bg-muted/40 px-2 py-1 text-xs">{source.label}</span>
              )}
            </div>
            {secureValues && (
              <p className="flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="share-secured-line">
                <Lock className="h-3.5 w-3.5 text-green-600" />
                <Trans>Secured transfer — only the recipients can open the values.</Trans>
              </p>
            )}
            {gitCapable && participants.length > 0 && (
              <p
                className="text-xs text-muted-foreground"
                data-testid="share-transfer-mode"
                data-mode={carriesGit ? 'both' : 'copy'}
              >
                {carriesGit ? (
                  <Trans>Recipients with access to the repo open it from Git; everyone else gets a copy.</Trans>
                ) : (
                  <Trans>Recipients get a copy.</Trans>
                )}
              </p>
            )}
            <details className="text-xs" data-testid="share-options">
              <summary className="cursor-pointer text-muted-foreground">
                <Trans>Sharing options</Trans>
              </summary>
              <div className="mt-3 flex flex-col gap-3">
                {!shared && step === 'compose' && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="me-6 ms-auto h-7 gap-1.5 text-xs"
                    onClick={() => void openDownload()}
                    disabled={busy || sourceRemoved}
                    data-testid="share-download"
                    title={t`Download as a file instead of sending`}
                  >
                    <Download className="h-3.5 w-3.5" />
                    <Trans>Download</Trans>
                  </Button>
                )}
                {source.supportsFiles && (
                  <div className="flex flex-col gap-1.5">
                    {source.isProcess && (
                      <label className="flex items-center gap-2 text-xs text-muted-foreground">
                        <input
                          type="checkbox"
                          checked={attachTranscript}
                          onChange={(e) => setAttachTranscript(e.target.checked)}
                          disabled={busy}
                        />
                        <Trans>Attach session transcript</Trans>
                      </label>
                    )}
                    <FileAttachmentPicker files={files} onChange={setFiles} disabled={busy} />
                  </div>
                )}

                {source.bookmarkable && (
                  <label className="flex items-center gap-2 text-xs text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={createBookmark}
                      onChange={(e) => setCreateBookmark(e.target.checked)}
                      disabled={busy}
                      data-testid="share-create-bookmark"
                    />
                    <Trans>Create bookmark on the recipient's desktop</Trans>
                  </label>
                )}

                {needsGitHub && (
                  <div
                    className="flex flex-wrap items-center gap-2 rounded-md border border-border px-3 py-2 text-xs"
                    data-testid="share-connect-github"
                  >
                    <span className="text-muted-foreground">
                      <Trans>Connect GitHub to share a project whose files live in a GitHub repository.</Trans>
                    </span>
                    <ConnectGithubButton
                      size="sm"
                      variant="default"
                      onConnected={onGithubConnected}
                      onError={setLocalError}
                      testId="share-connect-github-button"
                    />
                  </div>
                )}
              </div>
            </details>
            <details className="text-xs" data-testid="share-recent-conversations">
              <summary className="cursor-pointer text-muted-foreground">
                <Trans>Recent conversations</Trans>
              </summary>
              <div className="mt-2 flex flex-col gap-1.5">
                {!hasContacts ? (
                  <p className="text-xs text-muted-foreground">
                    <Trans>Pick a contact to see your conversations with them.</Trans>
                  </p>
                ) : (
                  <ul className="flex flex-col gap-1" data-testid="share-conversation-list">
                    {conversations.map((conv) => {
                      const isSelected = selected === conv.id;
                      return (
                        <li key={conv.id}>
                          {/* Click selects; double-click commits the share. */}
                          <button
                            type="button"
                            onClick={() => setSelected(conv.id)}
                            onDoubleClick={() => void doShare(conv.id)}
                            disabled={busy}
                            aria-pressed={isSelected}
                            data-selected={isSelected}
                            className={rowClasses(isSelected)}
                            data-testid={`share-conv-row-${conv.id}`}
                          >
                            <span className="flex-1 truncate text-foreground">{deriveConversationTitle(conv)}</span>
                            <span className="shrink-0 text-[10px] text-muted-foreground">
                              {formatTimeAgo(conv.updated_date ? new Date(conv.updated_date).toISOString() : null) ??
                                ''}
                            </span>
                          </button>
                        </li>
                      );
                    })}
                    {/* "Start new" is always last, set apart by a divider + gap. */}
                    <li className={cn(conversations.length > 0 && 'mt-2 border-t border-border/60 pt-2')}>
                      <button
                        type="button"
                        onClick={() => setSelected(NEW_CONVERSATION)}
                        onDoubleClick={() => void doShare(null)}
                        disabled={busy}
                        aria-pressed={isNewSelected}
                        data-selected={isNewSelected}
                        className={rowClasses(isNewSelected, true)}
                        data-testid="share-conv-row-new"
                      >
                        <MessageSquarePlus className="h-3.5 w-3.5 shrink-0 text-primary" />
                        <span className="flex-1 truncate" title={effectiveTitle}>
                          <Trans>Start new conversation · {effectiveTitle}</Trans>
                        </span>
                      </button>
                    </li>
                  </ul>
                )}
              </div>
            </details>
            {unshippable && (
              <div
                className="flex flex-col gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-400"
                data-testid="share-unshippable"
              >
                <p className="font-medium">
                  <Trans>Nothing would arrive for this, so it was not sent:</Trans>
                </p>
                <ul className="list-disc ps-4">
                  {unshippable.gaps.map((gap) => (
                    <li key={gap.type_id} className="break-all">
                      <span className="font-mono">{gap.type_id}</span> — {gap.reason}
                    </li>
                  ))}
                </ul>
                <p>
                  <Trans>
                    The file may have been removed, or it was never created — a session with no conversation yet has no
                    transcript.
                  </Trans>
                </p>
                <div className="flex flex-wrap gap-2">
                  {unshippable.canSendWithout ? (
                    <Button
                      size="sm"
                      onClick={() =>
                        void doShare(unshippable.existingId, new Set(unshippable.gaps.map((g) => g.type_id)))
                      }
                      disabled={busy}
                      data-testid="share-send-without"
                    >
                      {source.isProcess ? <Trans>Send without the session</Trans> : <Trans>Send without it</Trans>}
                    </Button>
                  ) : (
                    <span>
                      <Trans>Add a message to send without it.</Trans>
                    </span>
                  )}
                  <Button size="sm" variant="outline" onClick={() => setUnshippable(null)} disabled={busy}>
                    <Trans>Dismiss</Trans>
                  </Button>
                </div>
              </div>
            )}
            {gitignored && (
              <GitignoredNotice
                items={gitignored.items}
                busy={busy}
                confirmLabel={<Trans>Send anyway</Trans>}
                onConfirm={() => void doShare(gitignored.existingId, undefined, { includeGitignored: true })}
                onCancel={() => setGitignored(null)}
              />
            )}
            {shownError && <p className="text-xs text-destructive">{shownError}</p>}

            <div className="flex items-center gap-2 pt-1">
              {/* The share path is the slow one: `source.prepare` packs the asset and
                  the backend may summarize an attached session transcript before the
                  message is even pushed. Always treat it as attachment-bearing. */}
              <SendProgressNotice busy={busy} hasAttachments />
              <div className="ms-auto flex gap-2">
                <Button variant="outline" onClick={onClose} disabled={busy}>
                  <Trans>Cancel</Trans>
                </Button>
                <Button
                  onClick={() => void doShare(isNewSelected ? null : selected)}
                  disabled={busy || !canShareSelected}
                  data-testid="share-submit"
                  className="gap-1.5"
                >
                  {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4 rtl:-scale-x-100" />}
                  {busy ? t`Sharing…` : (submitLabel ?? t`Share`)}
                </Button>
              </div>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
