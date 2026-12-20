/**
 * The agent's settings: what people set (who it is, its model size, its environment), and under Advanced what is
 * rarely changed (how it starts, how it replies, what it can do).
 */
import { Agent, AgentReplyMode, QueryRequest, SubAgent, TypeId, Project } from '@sdk';
import { isHubOnly } from '@sdk/utils/hub-runtime';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';

import { AdvancedSettings, SettingsGroup, SettingsLine } from '@src/components/settings/settings-card';
import { Button } from '@src/components/ui/button';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { Switch } from '@src/components/ui/switch';
import { Textarea } from '@src/components/ui/textarea';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import type { MarkdownContentState } from '@src/hooks/use-markdown-content';
import { errorMessage } from '@src/lib/error-message';

import type { AgentDocumentPatch } from './agent-fields';
import { AgentAssistantSkillsField } from './AgentAssistantSkillsField';
import { AgentEnvironment } from './AgentEnvironment';
import { AddIntroTranslationButton, IntroTranslationFields } from './AgentIntroTranslations';
import { AgentModelSizeField } from './AgentModelSizeField';
import { AgentPickList, AgentTextInput, namesOf } from './AgentProfileFields';
import type { AgentSecrets } from './use-agent-secrets';

/** The reply-mode segment for an agent with no `reply_mode` of its own: its channel's driver decides. */
const REPLY_MODE_DEFAULT = 'default';

interface AgentSettingsTabProps {
  agent: Agent;
  content: MarkdownContentState;
  save: (patch: AgentDocumentPatch) => Promise<boolean>;
  secrets: AgentSecrets;
  /** The definition cannot be edited here: the hub's published copy, or one that could not be read. */
  readOnly: boolean;
}

export function AgentSettingsTab({ agent, content, save, secrets, readOnly }: AgentSettingsTabProps) {
  const { t } = useLingui();
  const profile = content.typedFields as Partial<Agent>;
  const description = content.fields.description ?? '';
  const intro = content.fields.intro ?? '';
  const introTranslations = profile.intro_translations ?? {};

  return (
    <div className="flex w-full max-w-[760px] flex-col gap-5" data-testid="agent-settings">
      <fieldset disabled={readOnly} className="contents" data-testid="agent-settings-fields">
        <SettingsGroup title={<Trans>About</Trans>}>
          <SettingsLine
            label={<Trans>Description</Trans>}
            below={
              <Textarea
                value={description}
                onChange={(e) => content.setField('description', e.target.value)}
                onBlur={() => void save({ description: description.trim() })}
                placeholder={t`What is this agent for?`}
                aria-label={t`Description`}
                className="min-h-0 resize-none text-sm [field-sizing:content]"
                rows={1}
              />
            }
          />
          <SettingsLine
            label={
              <>
                <Trans>First message</Trans>
                <AddIntroTranslationButton
                  translations={introTranslations}
                  onAdd={(code) => content.setField('intro_translations', { ...introTranslations, [code]: '' })}
                />
              </>
            }
            below={
              <>
                <Textarea
                  value={intro}
                  onChange={(e) => content.setField('intro', e.target.value)}
                  onBlur={() => void save({ intro: intro.trim() })}
                  placeholder={t`Welcome! Tell the user what this agent can do and how to start…`}
                  aria-label={t`First message`}
                  data-testid="agent-intro-field"
                  className="min-h-0 resize-none text-sm [field-sizing:content]"
                  rows={1}
                />
                <IntroTranslationFields
                  translations={introTranslations}
                  onChange={(next) => content.setField('intro_translations', next)}
                  onCommit={(next) => void save({ intro_translations: next })}
                />
              </>
            }
          />
        </SettingsGroup>
        <SettingsGroup title={<Trans>Model</Trans>}>
          <AgentModelSizeField value={profile.model} onCommit={(v) => void save({ model: v })} />
        </SettingsGroup>
      </fieldset>
      {/* Outside the fieldset: a value is written to the project, from the hub's read-only page too. */}
      <AgentEnvironment
        agent={agent}
        secrets={secrets}
        phone={profile.phone}
        onPhone={readOnly ? undefined : (phone) => void save({ phone })}
      />
      <AdvancedSettings hint={t`start, replies, abilities`}>
        <fieldset disabled={readOnly} className="contents" data-testid="agent-advanced">
          <StartSettings agent={agent} content={content} save={save} profile={profile} />
          <RepliesSettings profile={profile} save={save} />
          <AbilitiesSettings agent={agent} profile={profile} save={save} />
          <p className="text-xs text-muted-foreground">
            <Trans>
              Folder name:{' '}
              <code className="font-mono" data-testid="agent-name">
                {agent.name}
              </code>
            </Trans>
          </p>
        </fieldset>
      </AdvancedSettings>
    </div>
  );
}

type GroupProps = Pick<AgentSettingsTabProps, 'agent' | 'content' | 'save'> & { profile: Partial<Agent> };

/** When it opens, what it is told first, and where its sessions stay. */
function StartSettings({ agent, save, profile }: GroupProps) {
  const { t } = useLingui();
  const hub = isHubOnly();
  // Has this agent already used its once-per-project opening? Local only: the mark lives on this computer,
  // beside the project.
  const [launched, setLaunched] = useState<boolean | null>(null);
  const [resetting, setResetting] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  useEffect(() => {
    if (hub) return;
    let live = true;
    agent
      .autoLaunchState()
      .then((state) => live && setLaunched(state.launched))
      .catch(() => live && setLaunched(null));
    return () => {
      live = false;
    };
  }, [hub, agent]);

  const reset = useCallback(async () => {
    setResetting(true);
    setFailure(null);
    try {
      await agent.resetAutoLaunch();
      setLaunched(false);
    } catch (e) {
      setFailure(errorMessage(e, t`Could not reset it`));
    } finally {
      setResetting(false);
    }
  }, [agent, t]);

  return (
    <SettingsGroup title={<Trans>Start</Trans>}>
      <SettingsLine
        label={<Trans>Open when the project opens</Trans>}
        help={t`Once per project, the first time it is opened. Only one agent in a project can do this. Reset: it opens again next time.`}
        sub={
          failure ??
          (launched === null
            ? null
            : launched
              ? t`Already launched in this project`
              : t`Not launched yet in this project`)
        }
        testId="agent-auto-launch-row"
      >
        {launched && (
          <Button
            size="sm"
            variant="ghost"
            disabled={resetting}
            onClick={() => void reset()}
            data-testid="agent-auto-launch-reset"
          >
            {resetting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            <Trans>Reset</Trans>
          </Button>
        )}
        <Switch
          checked={!!profile.auto_launch}
          onCheckedChange={(v) => void save({ auto_launch: v })}
          aria-label={t`Open when the project opens`}
          data-testid="agent-auto-launch"
        />
      </SettingsLine>
      {/* Its own setting: sent on every new session, not only an auto-launch. */}
      <SettingsLine
        label={<Trans>Say this first</Trans>}
        help={t`Sent to the agent as the first message of every new session.`}
      >
        <AgentTextInput
          label={t`Say this first`}
          value={profile.auto_launch_prompt}
          placeholder={t`First message to send…`}
          className="w-72"
          multiline
          onCommit={(v) => void save({ auto_launch_prompt: v ?? '' })}
          testId="agent-auto-prompt"
        />
      </SettingsLine>
      <SettingsLine
        label={<Trans>Stay in Vibe</Trans>}
        help={t`No tabs, and no switch to Chat or Terminal.`}
        testId="agent-vibe-only"
      >
        <Switch
          checked={!!profile.vibe_only}
          onCheckedChange={(v) => void save({ vibe_only: v })}
          aria-label={t`Stay in Vibe`}
        />
      </SettingsLine>
    </SettingsGroup>
  );
}

/** Whether its last words reach the person, and how often it looks at its channels. */
function RepliesSettings({ profile, save }: Pick<GroupProps, 'profile' | 'save'>) {
  const { t } = useLingui();
  return (
    <SettingsGroup title={<Trans>Replies</Trans>}>
      <SettingsLine
        label={<Trans>Send the agent's answer to the person</Trans>}
        help={t`Default: the channel decides. Only while alone: until someone on the team picks the conversation up.`}
        testId="agent-reply-mode"
      >
        <SegmentedControl
          testId="agent-reply-mode-control"
          ariaLabel={t`Send the agent's answer to the person`}
          value={profile.reply_mode ?? REPLY_MODE_DEFAULT}
          onChange={(v) => void save({ reply_mode: v === REPLY_MODE_DEFAULT ? undefined : v })}
          options={[
            [REPLY_MODE_DEFAULT, t`Default`],
            [AgentReplyMode.ALWAYS, t`Always`],
            [AgentReplyMode.AUTO, t`Only while alone`],
            [AgentReplyMode.NEVER, t`Never`],
          ]}
        />
      </SettingsLine>
      <SettingsLine label={<Trans>Check channels every</Trans>} help={t`In seconds.`} testId="agent-poll-interval">
        <AgentTextInput
          label={t`Check channels every`}
          value={profile.poll_interval_seconds == null ? '' : String(profile.poll_interval_seconds)}
          placeholder={t`each channel's own pace`}
          className="w-52"
          onCommit={(v) => {
            const n = v == null ? undefined : Math.trunc(Number(v));
            if (n !== undefined && (Number.isNaN(n) || n < 1)) return;
            void save({ poll_interval_seconds: n });
          }}
        />
      </SettingsLine>
    </SettingsGroup>
  );
}

/** What it may use: the assistant's skills, a staff of its own, and what is kept from it. */
function AbilitiesSettings({ agent, profile, save }: Pick<GroupProps, 'agent' | 'profile' | 'save'>) {
  const { t } = useLingui();
  return (
    <SettingsGroup title={<Trans>Abilities</Trans>}>
      <SettingsLine
        label={<Trans>Flowpad Assistant</Trans>}
        help={t`Loads the assistant and the skills you pick. Off: the agent runs without it.`}
      >
        {profile.load_flowpad_assistant && (
          <AgentAssistantSkillsField
            agent={agent}
            value={profile.assistant_skills}
            onCommit={(v) => void save({ assistant_skills: v })}
          />
        )}
        <Switch
          checked={!!profile.load_flowpad_assistant}
          onCheckedChange={(v) => void save({ load_flowpad_assistant: v })}
          aria-label={t`Flowpad Assistant`}
        />
      </SettingsLine>
      <SettingsLine
        label={<Trans>Chief of Staff</Trans>}
        help={t`Answers fast and hands longer work to its staff as tasks.`}
        testId="agent-chief-of-staff"
      >
        <Switch
          checked={!!profile.chief_of_staff}
          onCheckedChange={(v) => void save({ chief_of_staff: v })}
          aria-label={t`Chief of Staff`}
        />
      </SettingsLine>
      {profile.chief_of_staff && (
        <SettingsLine
          label={<Trans>Staff</Trans>}
          help={t`The sub-agents it hands work to. The general worker is always there.`}
        >
          <StaffPicker agent={agent} value={profile.subagents ?? []} onCommit={(v) => void save({ subagents: v })} />
        </SettingsLine>
      )}
      <SettingsLine label={<Trans>Blocked tools</Trans>}>
        <AgentTextInput
          label={t`Blocked tools`}
          value={(profile.disallowed_tools ?? []).join(', ')}
          placeholder={t`none`}
          className="w-72"
          onCommit={(v) => void save({ disallowed_tools: v ? namesOf(v) : undefined })}
        />
      </SettingsLine>
      <SettingsLine label={<Trans>Extra folders</Trans>}>
        <AgentTextInput
          label={t`Extra folders`}
          value={(profile.additional_dirs ?? []).join(', ')}
          placeholder={t`none`}
          className="w-72"
          onCommit={(v) => void save({ additional_dirs: namesOf(v) })}
        />
      </SettingsLine>
    </SettingsGroup>
  );
}

/** The project's sub-agents, as a Chief of Staff's staff. A name picked before that is not one of them stays listed. */
function StaffPicker({
  agent,
  value,
  onCommit,
}: {
  agent: Agent;
  value: string[];
  onCommit: (value: string[]) => void;
}) {
  const { t } = useLingui();
  const request = useMemo(
    () =>
      new QueryRequest({
        type: SubAgent.type,
        scope: agent.project_id ? [new TypeId(Project.type, agent.project_id)] : [],
        name: 'AgentSettingsTab.staff',
      }),
    [agent.project_id],
  );
  const { data = [] } = useEntitiesQuery<SubAgent>(request);
  const known = new Map(data.flatMap((s) => (s.name ? [[s.name, s.description] as const] : [])));
  for (const name of value) if (!known.has(name)) known.set(name, undefined);
  return (
    <AgentPickList
      label={t`Staff`}
      shown={value.length ? value.join(', ') : t`general worker`}
      options={[...known].map(([name, description]) => ({ name, description }))}
      picked={value}
      onPick={onCommit}
      className="w-56"
      testId="agent-staff"
    />
  );
}
