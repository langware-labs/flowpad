import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { type ReactNode, useEffect, useState } from 'react';
import {
  AgentPlugin,
  type PluginPlaceId,
  type PluginPlaces,
  type PluginSettingsPatch,
  type PluginTarget,
  type PluginView,
  type Project,
} from '@sdk';

import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { InputDialog } from '@src/components/ui/input-dialog';
import { Switch } from '@src/components/ui/switch';
import { useMembers } from '@src/hooks/use-members';
import { describeApiError } from '@src/lib/error-message';
import { listOf } from '@src/lib/list-of';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { Refused, Section } from './plugin-ui';
import { PlaceIcon, placeName, refusalWords, targetName, TargetIcon, TARGETS } from './plugin-words';
import { useRefreshPlugin } from './use-plugin';

/** Who finds it in Flowpad: the people the project is shared with. */
function useAudience(project: Project): string {
  const { members } = useMembers(project.typeId);
  if (!project.remote) return t`The project is not shared yet, so nobody finds it.`;
  const organizations = members.filter((m) => m.type === 'organization' && m.name).map((m) => String(m.name));
  if (organizations.length) return t`Everyone at ${listOf(organizations)}`;
  return members.length > 1 ? t`The ${members.length} people on the project` : t`Only you`;
}

/** Its name and what it says, the agents it is made for, and where a release goes. Each change is saved at once. */
export function PluginSettings({ project, plugin }: { project: Project; plugin: PluginView }) {
  const { navigation } = useDockNavigation();
  const refresh = useRefreshPlugin(String(project.id), plugin.id);
  const [description, setDescription] = useState(plugin.description);
  const [renaming, setRenaming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  const audience = useAudience(project);
  useEffect(() => setDescription(plugin.description), [plugin.description]);

  const save = async (settings: PluginSettingsPatch) => {
    setBusy(true);
    setRefused('');
    try {
      await AgentPlugin.setSettings(plugin.id, settings);
    } catch (error) {
      const { code, message } = describeApiError(error);
      setRefused(refusalWords(code, message));
    } finally {
      await refresh();
      setBusy(false);
    }
  };
  const toggleAgent = (agent: PluginTarget) => {
    const on = plugin.made_for.includes(agent);
    void save({ made_for: TARGETS.filter((x) => (x === agent ? !on : plugin.made_for.includes(x))) });
  };
  const place = (id: keyof PluginPlaces) => (
    <Switch
      checked={plugin.places[id]}
      disabled={busy}
      onCheckedChange={(on) => void save({ places: { ...plugin.places, [id]: on } })}
      aria-label={placeName(id)}
      data-testid={`plugin-place-switch-${id}`}
    />
  );

  return (
    <>
      {refused && <Refused>{refused}</Refused>}
      <section className="flex max-w-[640px] flex-col gap-3" data-testid="plugin-settings">
        <div className="flex items-end gap-2">
          <Field label={t`Name`} className="flex-1">
            <Input value={plugin.name} disabled className="text-muted-foreground" data-testid="plugin-name" />
          </Field>
          <Button
            size="sm"
            variant="outline"
            className="h-9"
            disabled={busy}
            title={plugin.version ? t`A new name breaks every install` : undefined}
            onClick={() => setRenaming(true)}
            data-testid="plugin-rename"
          >
            <Trans>Rename…</Trans>
          </Button>
        </div>
        <Field label={t({ message: 'What it does', context: 'a plugin' })}>
          <Input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            onBlur={() => description.trim() !== plugin.description && void save({ description: description.trim() })}
            onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
            data-testid="plugin-description"
          />
        </Field>
        <div>
          <span className="text-xs font-medium">
            <Trans>Made for</Trans>
          </span>
          <div className="mt-1.5 flex flex-wrap gap-2">
            {TARGETS.map((agent) => {
              const on = plugin.made_for.includes(agent);
              // A plugin for nobody is no plugin: the last one stays.
              const last = on && plugin.made_for.length === 1;
              return (
                <button
                  key={agent}
                  type="button"
                  aria-pressed={on}
                  disabled={busy || last}
                  title={last ? t`It has to be made for one agent at least` : undefined}
                  onClick={() => toggleAgent(agent)}
                  className={cn(
                    'inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm',
                    on ? 'border-primary bg-primary/10' : 'border-border text-muted-foreground hover:bg-muted/60',
                  )}
                  data-testid={`plugin-made-for-${agent}`}
                >
                  <TargetIcon target={agent} />
                  {targetName(agent)}
                </button>
              );
            })}
          </div>
        </div>
      </section>
      <Section title={<Trans>Where a release goes</Trans>} className="max-w-[640px]">
        <ul className="flex flex-col divide-y rounded-md border">
          <PlaceSetting
            id="github"
            sub={
              plugin.repo
                ? t`${plugin.repo}. The others install from it.`
                : t`The project has no GitHub repository yet.`
            }
            control={
              <span className="text-xs text-muted-foreground">
                <Trans>Always</Trans>
              </span>
            }
          />
          <PlaceSetting
            id="flowpad"
            sub={audience}
            control={
              <>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => navigation.openDock(DockPointer.forProjectPeople(String(project.id)))}
                  data-testid="plugin-change-people"
                >
                  <Trans>Change</Trans>
                </Button>
                {place('flowpad')}
              </>
            }
          />
          <PlaceSetting id="claude" sub={t`Public. It picks up each release by itself.`} control={place('claude')} />
          <PlaceSetting id="codex" sub={t`Public. You upload each version by hand.`} control={place('codex')} />
        </ul>
      </Section>
      <InputDialog
        open={renaming}
        onOpenChange={setRenaming}
        title={t`Rename ${plugin.name}`}
        description={
          plugin.version
            ? t`Everyone who installed it has it under the old name. They stop getting updates until they install it again.`
            : t`Use lowercase letters, digits, dots and dashes.`
        }
        defaultValue={plugin.name}
        confirmLabel={t`Rename`}
        cancelLabel={t`Cancel`}
        onConfirm={(name) => name !== plugin.name && void save({ name })}
        testId="plugin-rename-dialog"
      />
    </>
  );
}

function Field({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <label className={cn('flex flex-col gap-1.5', className)}>
      <span className="text-xs font-medium">{label}</span>
      {children}
    </label>
  );
}

function PlaceSetting({ id, sub, control }: { id: PluginPlaceId; sub: string; control: ReactNode }) {
  return (
    <li className="flex items-center gap-3 px-3 py-3">
      <PlaceIcon id={id} />
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium">{placeName(id)}</span>
        <span className="block truncate text-xs text-muted-foreground">{sub}</span>
      </span>
      <span className="flex shrink-0 items-center gap-2">{control}</span>
    </li>
  );
}
