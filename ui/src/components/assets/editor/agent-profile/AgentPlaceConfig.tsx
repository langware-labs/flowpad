import {
  MAIN_AGENT_OVERRIDE_FIELDS as AGENT_PLACE_FIELDS,
  type Agent,
  type Deployment,
  type MainAgentOverrideField as AgentPlaceField,
} from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useState } from 'react';
import { Loader2 } from 'lucide-react';

import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { providerLabel } from '@src/components/llm-sources/provider-label';
import { workerLabel } from '@src/components/lens-viewer/shared/transcript-features/transcript-utils';
import { SettingsGroup, SettingsLine } from '@src/components/settings/settings-card';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';

import { useModelSizes } from './use-model-sizes';
import {
  AGENT_EFFORTS,
  AGENT_MODEL_TIERS,
  AGENT_PERMISSION_MODES,
  AGENT_PROVIDERS,
  AGENT_WORKER_TYPES,
} from './agent-vocabularies';

interface AgentPlaceConfigProps {
  /** The deployment's main agent — its definition is what an override overrides. */
  agent: Agent;
  deployment: Deployment;
  onChanged: () => void | Promise<void>;
}

const SUGGESTIONS: Record<Exclude<AgentPlaceField, 'mcp_servers'>, readonly string[]> = {
  worker_type: AGENT_WORKER_TYPES,
  model: AGENT_MODEL_TIERS,
  permission_mode: AGENT_PERMISSION_MODES,
  effort: AGENT_EFFORTS,
  provider: AGENT_PROVIDERS,
};

/**
 * How this deployment runs: every setting with the value in effect — its own override, else the
 * agent's (the definition). "Change" makes an override for this deployment only; "Reset" drops it.
 * Overrides are stored on the deployment row (`main_agent_overrides`), never in git.
 */
export function AgentPlaceConfig({ agent, deployment, onChanged }: AgentPlaceConfigProps) {
  const overrides = deployment.main_agent_overrides;
  const { t } = useLingui();
  const { labelOf } = useModelSizes();
  const [editing, setEditing] = useState<{ field: AgentPlaceField; draft: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const labels: Record<AgentPlaceField, string> = {
    worker_type: t`Worker`,
    model: t`Model`,
    permission_mode: t`Permissions`,
    effort: t`Effort`,
    provider: t`Model provider`,
    mcp_servers: t`MCP servers`,
  };
  const definition: Record<AgentPlaceField, unknown> = {
    worker_type: agent.worker_type,
    model: agent.model,
    permission_mode: agent.permission_mode,
    effort: agent.effort,
    provider: agent.provider,
    mcp_servers: undefined,
  };

  /** A value in the words the setting is known by; empty when it is not set. */
  const show = (field: AgentPlaceField, value: unknown): string => {
    if (Array.isArray(value)) return value.join(', ');
    if (typeof value !== 'string' || !value) return '';
    if (field === 'worker_type') return workerLabel(value);
    if (field === 'model') return labelOf(value);
    if (field === 'provider') return providerLabel(value);
    if (field === 'permission_mode')
      return value === 'bypassPermissions' ? t`Runs without asking` : value === 'askUser' ? t`Asks first` : value;
    return value;
  };

  /** What is typed, or the value it is the wording of: the hint and the options show the words. */
  const valueOf = (field: Exclude<AgentPlaceField, 'mcp_servers'>, typed: string): string =>
    SUGGESTIONS[field].find((option) => show(field, option).toLowerCase() === typed.toLowerCase()) ?? typed;

  const isOwn = (field: AgentPlaceField) => overrides[field] !== undefined && overrides[field] !== null;
  // What the agent itself (the definition) says for a field.
  const agentValue = (field: AgentPlaceField) => show(field, definition[field]) || t`Default`;

  const write = async (field: AgentPlaceField, value: string | string[] | null) => {
    setBusy(true);
    try {
      await deployment.setMainAgentOverride(field, value);
      setEditing(null);
      await onChanged();
    } catch (e) {
      notify.error({
        title: t`Could not save the override`,
        message: errorMessage(e, t`Override not saved.`),
        forceToast: true,
      });
    } finally {
      setBusy(false);
    }
  };

  const save = () => {
    if (!editing) return;
    const draft = editing.draft.trim();
    if (!draft) return;
    const value =
      editing.field === 'mcp_servers'
        ? draft
            .split(',')
            .map((name) => name.trim())
            .filter(Boolean)
        : valueOf(editing.field, draft);
    void write(editing.field, value);
  };

  const editor = ({ field, draft }: { field: AgentPlaceField; draft: string }) => (
    <div className="flex flex-wrap items-center gap-2" data-testid="agent-place-override-editor">
      <Input
        autoFocus
        className="h-8 min-w-[10rem] flex-1 text-sm"
        list={field === 'mcp_servers' ? undefined : `place-override-options-${field}`}
        value={draft}
        placeholder={field === 'mcp_servers' ? t`zendesk, gmail` : show(field, definition[field])}
        onChange={(e) => setEditing({ field, draft: e.target.value })}
        onKeyDown={(e) => {
          if (e.key === 'Enter') save();
          if (e.key === 'Escape') setEditing(null);
        }}
        aria-label={labels[field]}
        data-testid="agent-place-override-input"
      />
      {field !== 'mcp_servers' && (
        <datalist id={`place-override-options-${field}`}>
          {SUGGESTIONS[field].map((option) => (
            <option key={option} value={option}>
              {show(field, option)}
            </option>
          ))}
        </datalist>
      )}
      <Button size="sm" disabled={busy || !draft.trim()} onClick={save} data-testid="agent-place-override-save">
        {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trans>Save</Trans>}
      </Button>
      <Button size="sm" variant="ghost" onClick={() => setEditing(null)}>
        <Trans>Cancel</Trans>
      </Button>
    </div>
  );

  return (
    <SettingsGroup title={<Trans>Different from the agent</Trans>} testId="agent-place-config">
      {AGENT_PLACE_FIELDS.map((field) => {
        const own = isOwn(field);
        // Enforced on the agent: no deployment runs it differently.
        const enforced = (agent.enforced ?? ([] as string[])).includes(field);
        return (
          <SettingsLine
            key={field}
            label={labels[field]}
            sub={
              own
                ? t`${show(field, overrides[field])}. The agent's: ${agentValue(field)}`
                : enforced
                  ? t`Set by the agent: ${agentValue(field)}`
                  : t`The agent's: ${agentValue(field)}`
            }
            testId={own ? `agent-place-override-${field}` : `agent-place-inherited-${field}`}
            below={editing?.field === field && editor(editing)}
          >
            {own ? (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => void write(field, null)}
                data-testid={`agent-place-reset-${field}`}
              >
                <Trans>Reset</Trans>
              </Button>
            ) : (
              !enforced &&
              editing?.field !== field && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => setEditing({ field, draft: '' })}
                  data-testid={`agent-place-add-override-${field}`}
                >
                  <Trans>Change</Trans>
                </Button>
              )
            )}
          </SettingsLine>
        );
      })}
    </SettingsGroup>
  );
}
