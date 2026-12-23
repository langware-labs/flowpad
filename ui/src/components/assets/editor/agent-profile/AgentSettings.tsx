/**
 * The agent's settings, a tab per subject: who it is, its instructions, where people reach it, what runs it, its
 * environment, and what is rarely changed (how it starts, how it replies, what it can do).
 */
import {
  Agent,
  AgentReplyMode,
  type AgentRequirement,
  dataContext,
  QueryRequest,
  SubAgent,
  TypeId,
  Project,
} from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { ArrowLeft, Loader2 } from 'lucide-react';
import { type ReactNode, useCallback, useEffect, useMemo, useState } from 'react';

import { SettingsGroup, SettingsLine } from '@src/components/settings/settings-card';
import { Button } from '@src/components/ui/button';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { Switch } from '@src/components/ui/switch';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@src/components/ui/tabs';
import { Textarea } from '@src/components/ui/textarea';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import type { MarkdownContentState } from '@src/hooks/use-markdown-content';
import { errorMessage } from '@src/lib/error-message';

import type { AgentDocumentPatch } from './agent-fields';
import { AgentAssistantSkillsField } from './AgentAssistantSkillsField';
import { AgentChannelsTab } from './AgentChannelsTab';
import { AgentEnvironment } from './AgentEnvironment';
import { AgentHarnessTab } from './AgentHarnessTab';
import { AddIntroTranslationButton, IntroTranslationFields } from './AgentIntroTranslations';
import { AgentPhoneFields, AgentPickList, AgentTextInput, namesOf } from './AgentProfileFields';
import { needsAttention } from './project-secrets';
import type { AgentSecrets } from './use-agent-secrets';

/** The reply-mode segment for an agent with no `reply_mode` of its own: its channel's driver decides. */
const REPLY_MODE_DEFAULT = 'default';

/** The settings' subjects; the URL's `?tab=` names the one shown. */
export enum SettingsTab {
  About = 'about',
  Instructions = 'instructions',
  Channels = 'channels',
  Harness = 'harness',
  Environment = 'env',
  Advanced = 'advanced',
}

export const isSettingsTab = (value: string | undefined): value is SettingsTab =>
  (Object.values(SettingsTab) as string[]).includes(value ?? '');

interface AgentSettingsProps {
  agent: Agent;
  content: MarkdownContentState;
  save: (patch: AgentDocumentPatch) => Promise<boolean>;
  secrets: AgentSecrets;
  /** The definition cannot be edited here: the hub's published copy, or one that could not be read. */
  readOnly: boolean;
  /** The instructions editor. */
  instructions: ReactNode;
  tab: SettingsTab;
  onTab: (tab: SettingsTab) => void;
  /** Back to where the agent is published; absent when there is nothing to go back to. */
  onBack?: () => void;
}

export function AgentSettings({
  agent,
  content,
  save,
  secrets,
  readOnly,
  instructions,
  tab,
  onTab,
  onBack,
}: AgentSettingsProps) {
  const { t } = useLingui();
  const profile = content.typedFields as Partial<Agent>;
  const attention = needsAttention(secrets.rows ?? []);
  const panel = 'mt-0 w-full max-w-[760px]';

  return (
    <div data-testid="agent-settings">
      <div className="mb-4 flex flex-col items-start gap-1">
        {onBack && (
          <button
            type="button"
            className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
            onClick={onBack}
            data-testid="agent-settings-back"
          >
            <ArrowLeft className="h-4 w-4 rtl:-scale-x-100" />
            <Trans>Published</Trans>
          </button>
        )}
        <h2 className="text-lg font-semibold">
          <Trans>Settings</Trans>
        </h2>
      </div>
      <Tabs value={tab} onValueChange={(next) => onTab(next as SettingsTab)}>
        <TabsList className="mb-4 h-auto min-h-9 flex-wrap" aria-label={t`Settings`}>
          <TabsTrigger value={SettingsTab.About} data-testid="agent-tab-about">
            <Trans>About</Trans>
          </TabsTrigger>
          <TabsTrigger value={SettingsTab.Instructions} data-testid="agent-tab-instructions">
            <Trans>Agent instructions</Trans>
          </TabsTrigger>
          <TabsTrigger value={SettingsTab.Channels} data-testid="agent-tab-channels">
            <Trans>Channels</Trans>
          </TabsTrigger>
          <TabsTrigger value={SettingsTab.Harness} data-testid="agent-tab-harness">
            <Trans>Harness</Trans>
          </TabsTrigger>
          <TabsTrigger value={SettingsTab.Environment} data-testid="agent-tab-env">
            <Trans>Environment</Trans>
            {attention > 0 && (
              <span
                className="ms-1.5 text-amber-500"
                title={attention === 1 ? t`1 credential needs attention` : t`${attention} credentials need attention`}
                data-testid="agent-tab-env-issues"
              >
                ⚠ {attention}
              </span>
            )}
          </TabsTrigger>
          <TabsTrigger value={SettingsTab.Advanced} data-testid="agent-tab-advanced">
            <Trans>Advanced</Trans>
          </TabsTrigger>
        </TabsList>
        <TabsContent value={SettingsTab.About} className={panel}>
          <fieldset disabled={readOnly} className="contents" data-testid="agent-settings-fields">
            <AboutSettings content={content} save={save} profile={profile} />
          </fieldset>
        </TabsContent>
        <TabsContent value={SettingsTab.Instructions} className={panel}>
          {instructions}
        </TabsContent>
        <TabsContent value={SettingsTab.Channels} className={panel}>
          <AgentChannelsTab agent={agent} />
        </TabsContent>
        <TabsContent value={SettingsTab.Harness} className={panel}>
          <AgentHarnessTab profile={profile} save={save} readOnly={readOnly} />
        </TabsContent>
        <TabsContent value={SettingsTab.Environment} className={panel}>
          {/* A value is written to the project, from the hub's read-only page too. */}
          <AgentEnvironment
            agent={agent}
            secrets={secrets}
            onRequire={
              readOnly
                ? undefined
                : ({ name, vars }) =>
                    save({
                      requirements: [
                        ...(profile.requirements ?? []),
                        { kind: 'credential', name, vars } as AgentRequirement,
                      ],
                    })
            }
          />
        </TabsContent>
        <TabsContent value={SettingsTab.Advanced} className={panel}>
          <fieldset disabled={readOnly} className="flex flex-col gap-5" data-testid="agent-advanced">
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
        </TabsContent>
      </Tabs>
    </div>
  );
}

/** Who it is: what it is for, and what it says first. */
function AboutSettings({ content, save, profile }: Pick<GroupProps, 'content' | 'save' | 'profile'>) {
  const { t } = useLingui();
  const description = content.fields.description ?? '';
  const intro = content.fields.intro ?? '';
  const introTranslations = profile.intro_translations ?? {};
  return (
    <div className="flex flex-col divide-y rounded-md border">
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
    </div>
  );
}

type GroupProps = Pick<AgentSettingsProps, 'agent' | 'content' | 'save'> & { profile: Partial<Agent> };

/** When it opens, what it is told first, and where its sessions stay. */
function StartSettings({ agent, save, profile }: GroupProps) {
  const { t } = useLingui();
  const hub = !dataContext.caps.localFiles;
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
  const [phoneOpen, setPhoneOpen] = useState(false);
  const phone = profile.phone;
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
      <SettingsLine
        label={<Trans>Phone number</Trans>}
        help={t`The agent's own number, for WhatsApp. Its sessions read it as AGENT_PHONE.`}
        testId="agent-phone"
        below={
          phoneOpen && (
            <AgentPhoneFields
              value={phone}
              onSave={(next) => {
                void save({ phone: next });
                setPhoneOpen(false);
              }}
              onCancel={() => setPhoneOpen(false)}
            />
          )
        }
      >
        {phone && <span className="text-xs">{`+${phone.country_code} ${phone.number}`}</span>}
        {!phoneOpen && (
          <Button size="sm" variant="ghost" onClick={() => setPhoneOpen(true)} data-testid="agent-phone-change">
            {phone ? <Trans>Change</Trans> : <Trans>Set number</Trans>}
          </Button>
        )}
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
