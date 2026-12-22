import { Plural, Trans, useLingui } from '@lingui/react/macro';
import { ContactDialog } from '@src/components/conversation/ContactDialog';
import { useOrgRoute } from '@src/components/organization/tabs/org-route';
import { ContactsGroup, ConversationParticipant, Deployment, normalizeEmail, Team, User, participantKey, teamAsParticipant } from '@sdk';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { Input } from '@src/components/ui/input';
import { Separator } from '@src/components/ui/separator';
import { Bot, UsersRound, X, type LucideIcon } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';
import { SourceChip, useChannelAttribution } from '@src/components/conversation/channel-attribution';
import {
  EMAIL_RE,
  filterContacts,
  isChannelOnly,
  participantFromContact,
  participantFromProfile,
  participantOn,
  participantsOn,
  contactsOn,
  useContacts,
  type ContactChannel,
} from './use-contacts';
import { filterGroups, mergeGroupMembers, useContactsGroups } from './use-contacts-groups';
import { useRecentContacts } from './use-recent-contacts';
import { filterTeams, useTeamSuggestions, type TeamSuggestion } from './use-team-suggestions';
import {
  deploymentParticipant,
  filterDeployments,
  useDeploymentSuggestions,
  type DeploymentSuggestion,
} from './use-deployment-suggestions';
import { participantSubtitle, personName } from '@src/components/conversation/participant-display';

interface ContactPickerProps {
  /** Currently selected contacts as ConversationParticipant entries. */
  value: ConversationParticipant[];
  onChange: (next: ConversationParticipant[]) => void;
  /** Hide this user id from the typeahead (typically the local user). */
  excludeUserId?: string | null;
  /** Cap on how many contacts can be selected. Omit for unlimited. */
  max?: number;
  disabled?: boolean;
  enabled?: boolean;
  placeholder?: string;
  testId?: string;
  /** Offer contacts GROUPS in the dropdown (default on). Selecting a group
   *  bulk-adds its members as individual chips (deduped) — groups never
   *  become chips themselves. The group-create dialog turns this off. */
  includeGroups?: boolean;
  /** Offer the user's hub TEAMS in the dropdown (default off). A picked team is ONE chip: it joins as one
   *  principal, and the people on it follow it. */
  includeTeams?: boolean;
  /** Offer the deployments the user may add to a conversation (default off). Unlike a team, a picked
   *  deployment IS a chip: the hub adds it as one member, and the agent on its machine answers. */
  includeDeployments?: boolean;
  /** Who is already in, outside `value` (e.g. a roster): shown, but not offered to pick again. */
  taken?: (participant: ConversationParticipant) => boolean;
  /** A contact known only on a channel (a WhatsApp number, …). ``pick``: each of their profiles is a row that
   *  adds them as a chip on that channel — only where nothing is sent (a contacts group). ``disabled`` (default):
   *  shown, not pickable, with the reason — an existing conversation is bound to its own channel. */
  channelContacts?: 'pick' | 'disabled';
  /** The channel the message goes out on: only the people it reaches are listed, as it addresses them. `null` is
   *  Flowpad itself. Left out: everybody, per `channelContacts`. A channel's conversation starts with ONE person:
   *  on one, no more can be picked, and no group, team or deployment is offered. */
  on?: ContactChannel | null;
  /** Controls beside the input (the channel, the address book). They stay on its line while the list is open. */
  trailing?: ReactNode;
}

/**
 * Typeahead picker for ConversationParticipant: searches existing User entities
 * (the contact list) by name/email, accepts a free-form email if no match, and
 * surfaces selections as removable chips.
 *
 * Used by NewConversationDialog (multi-select) and SendPlanNotificationDialog
 * (single-select via `max={1}`). Keeps the contact-picker UX consistent
 * everywhere it's offered.
 */
export function ContactPicker({
  value,
  onChange,
  excludeUserId,
  max: maxPicked,
  disabled,
  enabled = true,
  placeholder = 'Search by name or email — Enter to add',
  testId = 'contact-input',
  includeGroups: withGroups = true,
  includeTeams = false,
  includeDeployments = false,
  taken,
  channelContacts = 'disabled',
  on,
  trailing,
}: ContactPickerProps) {
  const [filterText, setFilterText] = useState('');
  const typedEmail = filterText.trim();
  const [listOpen, setListOpen] = useState(false);
  const { t } = useLingui();
  const { openTeam } = useOrgRoute();
  // The contact whose detail dialog is open from a row's open icon (null = closed).
  const [detailFor, setDetailFor] = useState<User | null>(null);
  const PersonIcon = iconForType(User.type);
  const { attributionForChannel } = useChannelAttribution();

  const { contacts: everyone } = useContacts(excludeUserId, enabled);
  const contacts = useMemo(() => contactsOn(everyone, on), [everyone, on]);
  const max = on ? 1 : maxPicked;
  const includeGroups = withGroups && !on;
  const recent = useRecentContacts(contacts, enabled);
  const { groups } = useContactsGroups(enabled && includeGroups);
  const { teams } = useTeamSuggestions(enabled && includeTeams && !on);
  const TeamIcon = iconForType(Team.type);
  const { deployments } = useDeploymentSuggestions(enabled && includeDeployments && !on);

  const filteredContacts = useMemo(() => filterContacts(contacts, filterText), [contacts, filterText]);
  const filteredGroups = useMemo(
    () => (includeGroups ? filterGroups(groups, filterText) : []),
    [includeGroups, groups, filterText],
  );

  const filteredTeams = useMemo(() => filterTeams(teams, filterText), [teams, filterText]);
  const filteredDeployments = useMemo(() => filterDeployments(deployments, filterText), [deployments, filterText]);

  const isFull = typeof max === 'number' && value.length >= max;

  const alreadyAdded = (participant: ConversationParticipant) => {
    const key = participantKey(participant);
    return (!!key && value.some((p) => participantKey(p) === key)) || !!taken?.(participant);
  };

  const add = (participant: ConversationParticipant | null | undefined) => {
    if (!participant || alreadyAdded(participant) || isFull) return;
    onChange([...value, participant]);
    setFilterText('');
    setListOpen(false);
  };
  const addContact = (u: User) => add(participantOn(u, on));

  // Somebody typed as an email, on the channel in hand; null when it is no email, or the channel takes none.
  const typedPerson = (text: string): ConversationParticipant | null => {
    const email = normalizeEmail(text) || '';
    if (!EMAIL_RE.test(email) || (on && !on.byEmail)) return null;
    return on ? { name: email, channel: on.channel, address: email } : { email, name: null };
  };

  const addFreeFormEmail = () => add(typedPerson(filterText));

  // A group may hold people known only on a channel: a Flowpad conversation cannot take them.
  const membersOf = (group: ContactsGroup) =>
    (group.contacts ?? []).filter((p) => on === undefined || !p.channel || p.email || p.user_id);

  // Bulk-add a group's members (deduped, self excluded); the group itself is
  // never a chip.
  const addGroup = (group: ContactsGroup) => {
    if (isFull) return;
    const next = mergeGroupMembers(value, membersOf(group), excludeUserId);
    const capped = typeof max === 'number' ? next.slice(0, max) : next;
    if (capped.length === value.length) return;
    onChange(capped);
    setFilterText('');
    setListOpen(false);
  };

  // A team is ONE chip: it joins as one principal, and the people on it follow it.
  const addTeam = (team: TeamSuggestion) => add(teamAsParticipant(team));

  const addDeployment = (deployment: DeploymentSuggestion) => add(deploymentParticipant(deployment));

  const trimmed = filterText.trim();
  const typed = typedPerson(trimmed);
  const showList = !isFull && (trimmed.length > 0 || listOpen);
  const listSource = trimmed.length > 0 ? filteredContacts : contacts;
  // The open, unfiltered list starts with the people last talked to, then a line, then everyone else.
  const recentRows = trimmed ? [] : recent;
  const otherContacts = useMemo(
    () => (trimmed || !recent.length ? listSource : listSource.filter((u) => !recent.includes(u))),
    [listSource, recent, trimmed],
  );
  const visibleContacts = listOpen && !trimmed ? otherContacts : otherContacts.slice(0, 8);
  const groupSource = trimmed.length > 0 ? filteredGroups : groups;
  const visibleGroups = listOpen && !trimmed ? groupSource : groupSource.slice(0, 4);
  const visibleTeams = listOpen && !trimmed ? filteredTeams : filteredTeams.slice(0, 4);
  const visibleDeployments = listOpen && !trimmed ? filteredDeployments : filteredDeployments.slice(0, 4);

  const removeParticipant = (participant: ConversationParticipant) => {
    const key = participantKey(participant);
    onChange(value.filter((p) => participantKey(p) !== key));
  };

  // A channel-only contact: one row per profile, each wearing its channel's icon, so it is plain which
  // channel the pick goes over.
  const profileRows = (u: User) =>
    (on ? participantsOn(u, on) : u.profiles.map((p) => participantFromProfile(u, p))).map((participant) => {
      const channel = String(participant.channel);
      const address = String(participant.address);
      const label = attributionForChannel(channel)?.label ?? channel;
      const blocked = channelContacts !== 'pick' && !on;
      return (
        <div key={`${u.id}:${channel}:${address}`} className="flex items-center hover:bg-muted">
          <button
            type="button"
            className="flex min-w-0 flex-1 items-center justify-between gap-2 px-2 py-1.5 text-start text-sm disabled:opacity-50"
            onClick={() => add(participant)}
            disabled={blocked || alreadyAdded(participant) || disabled}
            title={blocked ? t`Reachable on ${label} only: start a new conversation to write to them` : undefined}
            data-testid={`contact-profile-option-${u.id}-${channel}`}
          >
            <span className="flex min-w-0 items-center gap-1.5">
              <SourceChip attribution={attributionForChannel(channel)} iconOnly />
              <span className="truncate">{personName(u)}</span>
            </span>
            <span className="truncate text-xs text-muted-foreground">
              {blocked ? <Trans>{label} only</Trans> : address}
            </span>
          </button>
          <OpenButton
            Icon={PersonIcon}
            title={t`View contact details`}
            onClick={() => setDetailFor(u)}
            testId={`contact-open-${u.id}-${channel}`}
          />
        </div>
      );
    });

  const contactRow = (u: User) => on || isChannelOnly(u) ? profileRows(u) : (
    <div key={u.id} className="flex items-center hover:bg-muted">
      <button
        type="button"
        className="flex min-w-0 flex-1 items-center justify-between gap-2 px-2 py-1.5 text-start text-sm disabled:opacity-50"
        onClick={() => addContact(u)}
        disabled={alreadyAdded(participantFromContact(u)) || disabled}
        data-testid={`contact-option-${u.id}`}
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <PersonIcon className="h-3.5 w-3.5 flex-shrink-0 text-muted-foreground" />
          <span className="truncate">{personName(u)}</span>
        </span>
        {participantSubtitle(u) && (
          <span className="truncate text-xs text-muted-foreground">{participantSubtitle(u)}</span>
        )}
      </button>
      <OpenButton
        Icon={PersonIcon}
        title={t`View contact details`}
        onClick={() => setDetailFor(u)}
        testId={`contact-open-${u.id}`}
      />
    </div>
  );

  const chips = value.length > 0 && (
    <div className="flex flex-wrap gap-1.5">
      {value.map((p) => (
        <span
          key={participantKey(p)}
          className="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-0.5 text-xs"
          data-testid={`contact-chip-${participantKey(p)}`}
        >
          <ChipIcon participant={p} />
          {personName(p)}
          <button
            type="button"
            className="rounded-full p-0.5 hover:bg-muted-foreground/20"
            onClick={() => removeParticipant(p)}
            aria-label={`Remove ${personName(p)}`}
            disabled={disabled}
          >
            <X className="h-3 w-3" />
          </button>
        </span>
      ))}
    </div>
  );
  const input = !isFull && (
    <Input
      placeholder={placeholder}
      value={filterText}
      onChange={(e) => setFilterText(e.target.value)}
      onDoubleClick={() => setListOpen(true)}
      onBlur={() => {
        // Moving on from a complete email adds it, as Enter would: the person typed who they
        // meant and went to the next field. A partial name is left for the list.
        addFreeFormEmail();
        setTimeout(() => setListOpen(false), 150);
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          setListOpen(false);
          return;
        }
        if (e.key !== 'Enter') return;
        e.preventDefault();
        if (filteredContacts.length === 1) {
          addContact(filteredContacts[0]);
        } else {
          addFreeFormEmail();
        }
      }}
      disabled={disabled}
      data-testid={testId}
    />
  );

  return (
    <div className="flex flex-col gap-1.5">
      {trailing ? (
        <>
          {!isFull && chips}
          <div className="flex items-center gap-2">
            <div className="min-w-0 flex-1">{isFull ? chips : input}</div>
            {trailing}
          </div>
        </>
      ) : (
        <>
          {chips}
          {input}
        </>
      )}

      {showList &&
        (recentRows.length > 0 ||
          visibleContacts.length > 0 ||
          visibleGroups.length > 0 ||
          visibleTeams.length > 0 ||
          visibleDeployments.length > 0) && (
        <div className="max-h-40 overflow-y-auto rounded-md border border-border">
          {/* Groups first — one click adds every member. */}
          {visibleGroups.map((g) => (
            <button
              key={g.id}
              type="button"
              className="flex w-full items-center justify-between gap-2 px-2 py-1.5 text-start text-sm hover:bg-muted disabled:opacity-50"
              onClick={() => addGroup(g)}
              disabled={disabled || !membersOf(g).length}
              data-testid={`contact-group-option-${g.id}`}
            >
              <span className="flex min-w-0 items-center gap-1.5">
                <UsersRound className="h-3.5 w-3.5 flex-shrink-0 text-muted-foreground" />
                <span className="truncate">{g.displayName}</span>
                {g.computed && (
                  <span className="shrink-0 text-[10px] uppercase text-muted-foreground/70">
                    <Trans>auto</Trans>
                  </span>
                )}
              </span>
              <span className="shrink-0 text-xs text-muted-foreground">
                <Plural value={membersOf(g).length} one="# member" other="# members" />
              </span>
            </button>
          ))}
          {/* Teams — one chip each, joining as one member. */}
          {visibleTeams.map((team) => (
            <div key={team.id} className="flex items-center hover:bg-muted">
              <button
                type="button"
                className="flex min-w-0 flex-1 items-center justify-between gap-2 px-2 py-1.5 text-start text-sm disabled:opacity-50"
                onClick={() => addTeam(team)}
                disabled={alreadyAdded(teamAsParticipant(team)) || disabled}
                data-testid={`contact-team-option-${team.id}`}
              >
                <span className="flex min-w-0 items-center gap-1.5">
                  <TeamIcon className="h-3.5 w-3.5 flex-shrink-0 text-muted-foreground" />
                  <span className="truncate">{team.name}</span>
                </span>
                <span className="shrink-0 rounded border border-border px-1 text-[10px] text-muted-foreground">
                  <Trans>Team</Trans>
                </span>
              </button>
              <OpenButton
                Icon={TeamIcon}
                title={t`Open team`}
                onClick={() => openTeam(team.id)}
                testId={`contact-team-open-${team.id}`}
              />
            </div>
          ))}
          {/* Deployments — one click adds the deployment as a member; the agent on its machine answers. */}
          {visibleDeployments.map((deployment) => (
            <button
              key={deployment.id}
              type="button"
              className="flex w-full items-center justify-between gap-2 px-2 py-1.5 text-start text-sm hover:bg-muted disabled:opacity-50"
              onClick={() => addDeployment(deployment)}
              disabled={alreadyAdded(deploymentParticipant(deployment)) || disabled}
              data-testid={`contact-deployment-option-${deployment.id}`}
            >
              <span className="flex min-w-0 items-center gap-1.5">
                <Bot className="h-3.5 w-3.5 flex-shrink-0 text-muted-foreground" />
                <span className="truncate">{deployment.name}</span>
              </span>
              <span className="shrink-0 rounded border border-border px-1 text-[10px] text-muted-foreground">
                <Trans>Agent</Trans>
              </span>
            </button>
          ))}
          {recentRows.map(contactRow)}
          {recentRows.length > 0 && visibleContacts.length > 0 && (
            <Separator data-testid="contact-recent-divider" />
          )}
          {visibleContacts.map(contactRow)}
        </div>
      )}

      {on && showList && !typed && filteredContacts.length === 0 && (
        <p className="px-2 py-1.5 text-xs text-muted-foreground" data-testid="contact-none-on-channel">
          <Trans>No {on.label} contacts found.</Trans>
        </p>
      )}

      {!isFull &&
        filterText.trim() &&
        filteredContacts.length === 0 &&
        typed &&
        !alreadyAdded(typed) && (
          <button
            type="button"
            className="rounded-md border border-dashed border-border px-2 py-1.5 text-start text-sm text-muted-foreground hover:bg-muted disabled:opacity-50"
            onClick={addFreeFormEmail}
            disabled={disabled}
          >
            <Trans>
              Add <span className="font-medium text-foreground">{typedEmail}</span>
            </Trans>
          </button>
        )}
      {detailFor && <ContactDialog open onClose={() => setDetailFor(null)} user={detailFor} />}
    </div>
  );
}

/** What a chip is, before its name: the channel's own icon for somebody reached on a channel, else the
 *  type's icon (a person, a team, an agent). */
function ChipIcon({ participant }: { participant: ConversationParticipant }) {
  const { attributionForChannel } = useChannelAttribution();
  if (typeof participant.channel === 'string' && participant.channel && typeof participant.address === 'string') {
    return <SourceChip attribution={attributionForChannel(participant.channel)} iconOnly />;
  }
  const type = participant.kind === 'team' ? Team.type : participant.kind === 'deployment' ? Deployment.type : User.type;
  const Icon = iconForType(type);
  return <Icon className="h-3 w-3 shrink-0 text-muted-foreground" />;
}

/** A row's trailing open icon — the row's type glyph; opens the entity instead of adding it. */
function OpenButton({
  Icon,
  title,
  onClick,
  testId,
}: {
  Icon: LucideIcon;
  title: string;
  onClick: () => void;
  testId: string;
}) {
  return (
    <button
      type="button"
      className="shrink-0 rounded p-1.5 text-muted-foreground hover:bg-background hover:text-foreground"
      onClick={onClick}
      title={title}
      aria-label={title}
      data-testid={testId}
    >
      <Icon className="h-3.5 w-3.5" />
    </button>
  );
}
