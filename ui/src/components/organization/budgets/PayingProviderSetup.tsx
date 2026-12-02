/**
 * Making the organization the paying entity on its own provider key.
 *
 * Two states, driven by `OrgScopeBudget.is_root`/`credential_hint`, not by local state — a refetch
 * (another admin finished setup, a key was replaced elsewhere) must move this forward on its own:
 *
 * * **No pool yet:** pick a provider, paste a key, Activate. Two hub calls in sequence — create
 *   the org's root (`setPayingProvider`), then store the key on the id that call returns
 *   (`setCredential`). If the second call fails, the root now exists with no key; the component
 *   re-renders into the "has a root, no key yet" state on its own once the mutation's invalidate
 *   lands, and `CredentialField` picks up from there — nothing is lost, there is no partial state
 *   to reconcile by hand.
 * * **Has a root:** `CredentialField` in its normal "endpoint exists" mode — Save/Test/Delete
 *   against the real id. Provider is shown but not editable; `provider`/`base_url` are immutable
 *   on the hub once a root is spending traffic.
 *
 * A pool that already exists as a CHAIN (the older "draw from Flowpad's shared root" flow, still
 * reachable from `/dock/hub/token-plan`) gets neither state: converting a chain into a root in
 * place is not offered, so this renders a plain notice instead of a form nothing can submit.
 *
 * **Both `endpoint_id`s go through `endpointIdFromTypeId` first.** The budgets action answers with
 * a PREFIXED typeid (`llm_endpoint-<uuid>`, from `str(pool.typeid)`), while the credential calls
 * build `new TypeId('llm_endpoint', id)` and so want the BARE uuid. Handing the prefixed form
 * straight through makes that constructor throw synchronously, inside the service call and before
 * any HTTP: no request is ever sent, Save looks like a dead button and Test reports `Invalid (0)`
 * out of its own catch. The create flow failed the same way one step later — the root was created
 * and the key then thrown away — which is how an org ends up `is_root` with an empty
 * `credential_hint`. Every other consumer on this page (`setLifetimeCap`, `EndpointControls`,
 * `addOne`) already converts; this one is not special.
 */
import { llmEndpointsService, type NeedsModelChange, type OrgScopeBudget, type SwitchPayingProviderResult } from '@sdk';
import { KeyRound } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useLingui as useLinguiCore } from '@lingui/react';
import { Trans, useLingui } from '@lingui/react/macro';

import { CredentialField } from '@src/components/llm-endpoints/CredentialField';
import { endpointIdFromTypeId } from '@src/components/llm-endpoints/llm-endpoints-pointer';
import {
  PROVIDERS,
  isProvider,
  isVertexApiKey,
  keyShapeProblem,
  providerSpec,
  rootBaseUrl,
  type ProviderSpec,
} from '@src/components/llm-endpoints/endpoint-catalog';
import { explainsHubIdentity } from '@src/components/llm-endpoints/LlmEndpointDialog';
import { useLlmEndpoint, useLlmEndpointChain, useLlmEndpoints } from '@src/components/llm-endpoints/use-llm-endpoints';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

import { crossFamilyRedirects } from './budget-models';
import {
  useInvalidateBudgets,
  useSetPayingProvider,
  useSetupOrgFromEndpoint,
  useSwitchPayingProvider,
} from './use-budgets';

/** The provider dropdown's "not a provider" choice: draw on an endpoint the caller already has. */
const EXISTING = 'existing';

export interface PayingProviderSetupProps {
  orgId: string;
  org: Pick<
    OrgScopeBudget,
    | 'endpoint_id'
    | 'is_root'
    | 'provider'
    | 'credential_hint'
    | 'can_set_credential'
    | 'can_set_up_budget'
    | 'hub_identity_available'
  >;
}

export function PayingProviderSetup({ orgId, org }: PayingProviderSetupProps) {
  // NO POOL YET -- and this branch must be judged on `can_set_up_budget`, not on
  // `can_set_credential`. The latter is the `credential` question asked of the POOL, so an
  // organization that has none answers false for EVERYONE, its owner included: gating here on it
  // told the owner of a brand new org "its owner sets one up" and gave them no way to be that
  // owner. The right question is asked of the organization, and it is answerable before setup.
  if (!org.endpoint_id) {
    return org.can_set_up_budget ? (
      <OrgKeyCreateForm orgId={orgId} hubIdentityAvailable={org.hub_identity_available === true} />
    ) : (
      <PayingProviderSummary org={org} />
    );
  }

  // Same statement of fact for everyone: bringing a key is not offered on a pool that already
  // draws from the shared one, whoever is asking.
  if (!org.is_root) {
    return (
      <p className="text-xs text-muted-foreground" data-testid="org-root-legacy-chain">
        <Trans>
          This organization draws its budget from Flowpad's shared pool. Bringing your own key isn't offered for an
          organization already set up this way.
        </Trans>
      </p>
    );
  }

  // A root exists. Whose key it holds is the OWNER's answer, so an admin gets a statement of fact
  // instead of the field -- shown rather than hidden, because an admin dividing this money needs to
  // know which provider it runs on and that a key is in place, or a provider refusal is unreadable
  // to them. The last four characters are all a hint ever contains.
  return org.can_set_credential ? (
    <OrgKeyField
      orgId={orgId}
      endpointId={endpointIdFromTypeId(org.endpoint_id)}
      provider={org.provider}
      credentialHint={org.credential_hint ?? ''}
    />
  ) : (
    <PayingProviderSummary org={org} />
  );
}

/** What an admin sees where the owner sees the key form: the provider, and whether a key is set. */
function PayingProviderSummary({ org }: Pick<PayingProviderSetupProps, 'org'>) {
  const { t } = useLingui();
  const spec = org.provider ? providerSpec(org.provider) : undefined;
  const providerLabel = spec ? t(spec.label) : '';
  if (!org.endpoint_id) {
    return (
      <p className="text-xs text-muted-foreground" data-testid="org-root-owner-only">
        <Trans>This organization has no budget yet. Its owner sets one up.</Trans>
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-1 text-xs text-muted-foreground" data-testid="org-root-owner-only">
      <p>
        {providerLabel ? (
          <Trans>This organization pays on its own {providerLabel} key.</Trans>
        ) : (
          <Trans>This organization pays on its own provider key.</Trans>
        )}
      </p>
      <p data-testid="org-root-hint">
        {org.credential_hint ? (
          <Trans>Key ending {org.credential_hint} — only the owner can change it.</Trans>
        ) : (
          <Trans>No key has been set yet. Its owner sets one.</Trans>
        )}
      </p>
    </div>
  );
}

/**
 * The provider control. Editable while the org has no pool; shown and disabled once a root exists,
 * because the hub refuses to change `provider`/`base_url` on an endpoint that already exists
 * (`buildEntityJson` omits both when editing). Hiding it there would answer "which provider is
 * this org on?" with nothing; a live dropdown would be a form that lies. Disabled says both.
 */
function ProviderSelect({
  value,
  onChange,
  disabled,
  locked,
  allowExisting,
}: {
  value: string | null;
  onChange?: (next: ProviderSpec['id'] | typeof EXISTING) => void;
  disabled?: boolean;
  locked?: boolean;
  /** Offer "an existing endpoint" next to the providers: the pool draws on one the caller already has. */
  allowExisting?: boolean;
}) {
  const { t } = useLingui();
  return (
    <Select
      value={value ?? undefined}
      onValueChange={(v) => (v === EXISTING ? onChange?.(EXISTING) : isProvider(v) && onChange?.(v))}
      disabled={disabled || locked}
    >
      <SelectTrigger
        className="w-40"
        aria-label={t`Provider`}
        title={locked ? t`The provider cannot be changed once the budget exists.` : undefined}
        data-testid="org-root-provider"
      >
        <SelectValue placeholder={t`Provider`} />
      </SelectTrigger>
      <SelectContent>
        {PROVIDERS.map((p) => (
          <SelectItem key={p.id} value={p.id} data-testid={`org-root-provider-${p.id}`}>
            {t(p.label)}
          </SelectItem>
        ))}
        {allowExisting && (
          <SelectItem value={EXISTING} data-testid="org-root-provider-existing">
            <Trans>Existing endpoint</Trans>
          </SelectItem>
        )}
      </SelectContent>
    </Select>
  );
}

/** Provider + key entry when the org has no pool yet. One submit, two hub calls. */
function OrgKeyCreateForm({
  orgId,
  hubIdentityAvailable = false,
  onSwitched,
  onCancel,
}: {
  orgId: string;
  /** The hub says this person may start the organization on Flowpad's own Google identity. */
  hubIdentityAvailable?: boolean;
  /** Present when this form moves an EXISTING root to another provider instead of creating one. */
  onSwitched?: (result: SwitchPayingProviderResult) => void;
  onCancel?: () => void;
}) {
  const { t } = useLingui();
  const { i18n } = useLinguiCore();
  const [providerId, setProviderId] = useState<ProviderSpec['id']>(PROVIDERS[0].id);
  const [key, setKey] = useState('');
  const [project, setProject] = useState('');
  // Vertex without a key: the hub signs in with its own Google identity, for people it allows (the hub decides).
  const [hubIdentity, setHubIdentity] = useState(false);
  const [fromEndpoint, setFromEndpoint] = useState(false);
  const [busy, setBusy] = useState(false);
  const setup = useSetPayingProvider();
  const switcher = useSwitchPayingProvider();
  const invalidate = useInvalidateBudgets();
  const switching = onSwitched !== undefined;
  const spec = PROVIDERS.find((p) => p.id === providerId) ?? PROVIDERS[0];
  // A Vertex API key names no project (a service-account JSON does), and the root's URL must.
  const keyless = hubIdentity && providerId === 'vertex' && !switching;
  const needsProject = providerId === 'vertex' && isVertexApiKey(key) && !keyless;
  const missingProject = needsProject && !project.trim();

  const submit = async () => {
    if ((!key.trim() && !keyless) || busy) return;
    // Checked BEFORE the root is created. This flow's two calls are ordered create-then-store, so
    // letting a visibly wrong key through would leave behind exactly what it cannot undo: a root
    // with no usable credential.
    const badShape = keyless ? null : keyShapeProblem(providerId, key);
    if (badShape) {
      notify.error({ title: t`That key does not look right`, message: i18n._(badShape), id: 'org-root' });
      return;
    }
    if (missingProject) {
      notify.error({
        title: t`Name the Google Cloud project`,
        message: t`An API key does not say which project it belongs to.`,
        id: 'org-root',
      });
      return;
    }
    setBusy(true);
    try {
      const baseUrl = rootBaseUrl(providerId, spec.defaultBaseUrl, key, needsProject ? project : undefined);
      const request = { orgId, provider: providerId, baseUrl };
      const created = switching ? await switcher.mutateAsync(request) : await setup.mutateAsync(request);
      if (keyless) {
        // No key to store. The hub decides whether this person may use its identity, and says so only by what the
        // root can do: a root that reports no credential was not granted, and the key form below takes over.
        const endpointId = endpointIdFromTypeId(created.endpoint_id);
        let granted: boolean;
        try {
          const chain = await llmEndpointsService.getChain(endpointId);
          granted = chain.hops.some((hop) => hop.id === endpointId && hop.has_credential);
        } catch (e) {
          // The root exists. Only the status read failed, so say that instead of "could not activate": the
          // organization may already be active, and re-submitting a form that has moved on would be wrong.
          void invalidate();
          notify.error({
            title: t`Organization created, but its status could not be read`,
            message: errorMessage(e, t`Open Billing & keys to see whether it is active.`),
            id: 'org-root',
          });
          return;
        }
        void invalidate();
        if (granted) {
          notify.success({
            title: t`Organization activated`,
            message: t`Spending now bills Flowpad's Google Vertex AI.`,
            id: 'org-root',
          });
        } else {
          notify.error({
            title: t`Flowpad's Google identity is not available to you`,
            message: t`The organization was created without a credential. Ask an admin to grant it, or use “Use a different provider” below to set it up with your own key.`,
            id: 'org-root',
          });
        }
        return;
      }
      try {
        await llmEndpointsService.setCredential(endpointIdFromTypeId(created.endpoint_id), key.trim());
        // The setup's own refetch ran before the key existed; read again so the stored-key hint shows.
        void invalidate();
        const providerLabel = i18n._(spec.label);
        notify.success({
          title: switching ? t`Provider switched` : t`Organization activated`,
          message: t`Spending now bills your own ${providerLabel}.`,
          id: 'org-root',
        });
        setKey('');
        if (switching) onSwitched(created as SwitchPayingProviderResult);
      } catch (e) {
        // The root exists; only the key failed to store. Say so distinctly — a plain "could not
        // create" would send the admin back to re-submit a provider choice that already landed.
        notify.error({
          title: t`Organization created, but the key was not saved`,
          message: errorMessage(e, t`Paste it again below.`),
          id: 'org-root',
        });
      }
    } catch (e) {
      notify.error({ title: t`Could not activate the organization`, message: errorMessage(e, ''), id: 'org-root' });
    } finally {
      setBusy(false);
    }
  };

  if (fromEndpoint && !switching) {
    return (
      <OrgFromEndpointForm
        orgId={orgId}
        onProvider={(id) => {
          setFromEndpoint(false);
          setProviderId(id);
        }}
      />
    );
  }

  return (
    <div className="flex flex-col gap-2 rounded-md border border-dashed border-border p-3" data-testid="org-root-setup">
      <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        <KeyRound className="h-3.5 w-3.5" />
        <Trans>Bring your own key</Trans>
      </div>
      <p className="text-xs text-muted-foreground">
        <Trans>
          This organization spends against its own provider key. Everything you allocate to teams and people below draws
          on it.
        </Trans>
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <ProviderSelect
          value={providerId}
          allowExisting={!switching}
          onChange={(id) => {
            if (id === EXISTING) {
              setFromEndpoint(true);
              return;
            }
            setProviderId(id);
            if (id !== 'vertex') setHubIdentity(false);
          }}
          disabled={busy}
        />
        {keyless ? (
          <p className="min-w-56 flex-1 text-sm text-muted-foreground" data-testid="org-root-hub-identity">
            <Trans>Flowpad's own Google identity pays for this organization. No key is needed.</Trans>
          </p>
        ) : (
          <div className="min-w-56 flex-1">
            <CredentialField
              provider={providerId}
              value={key}
              onChange={setKey}
              placeholder={spec.keyPlaceholder}
              disabled={busy}
            />
          </div>
        )}
        {needsProject && (
          <Input
            className="h-8 w-48"
            value={project}
            onChange={(e) => setProject(e.target.value)}
            placeholder={t`Google Cloud project`}
            aria-label={t`Google Cloud project`}
            disabled={busy}
            data-testid="org-root-vertex-project"
          />
        )}
        <Button
          size="sm"
          disabled={busy || (!key.trim() && !keyless) || missingProject}
          onClick={() => void submit()}
          data-testid={switching ? 'org-root-switch' : 'org-root-activate'}
        >
          {busy ? '…' : switching ? t`Switch provider` : t`Activate`}
        </Button>
        {onCancel && (
          <Button size="sm" variant="ghost" disabled={busy} onClick={onCancel} data-testid="org-root-switch-cancel">
            <Trans>Cancel</Trans>
          </Button>
        )}
      </div>
      {providerId === 'vertex' && !switching && hubIdentityAvailable && (
        <button
          type="button"
          className="self-start text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
          onClick={() => setHubIdentity((on) => !on)}
          disabled={busy}
          data-testid="org-root-hub-identity-toggle"
        >
          {hubIdentity ? <Trans>I have a key after all</Trans> : <Trans>No key? Use Flowpad's Google identity</Trans>}
        </button>
      )}
      {needsProject && (
        <p className="text-xs text-muted-foreground" data-testid="org-root-vertex-api-key-hint">
          <Trans>API key: Gemini models only — upload the service-account JSON to reach Claude.</Trans>
        </p>
      )}
    </div>
  );
}

/** No key and no root of its own: the organization's pool draws on an endpoint the caller already has. The list is
 *  the endpoints this person may allocate from; the hub asks the same question again when the form is sent. */
function OrgFromEndpointForm({ orgId, onProvider }: { orgId: string; onProvider: (id: ProviderSpec['id']) => void }) {
  const { t } = useLingui();
  const { endpoints } = useLlmEndpoints();
  const setup = useSetupOrgFromEndpoint();
  const [sourceId, setSourceId] = useState('');
  const candidates = endpoints.filter((e) => e.isExpanded('permissions') && e.isAllowedAction('allocate'));

  const submit = async () => {
    const source = candidates.find((e) => e.id === sourceId);
    if (!source || setup.isPending) return;
    try {
      await setup.mutateAsync({ orgId, sourceEndpointId: source.id });
      const name = source.name;
      notify.success({ title: t`Organization activated`, message: t`Spending now draws on ${name}.`, id: 'org-root' });
    } catch (e) {
      notify.error({ title: t`Could not activate the organization`, message: errorMessage(e, ''), id: 'org-root' });
    }
  };

  return (
    <div
      className="flex flex-col gap-2 rounded-md border border-dashed border-border p-3"
      data-testid="org-root-from-endpoint"
    >
      <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        <KeyRound className="h-3.5 w-3.5" />
        <Trans>Use an existing endpoint</Trans>
      </div>
      <p className="text-xs text-muted-foreground">
        <Trans>
          This organization spends from an endpoint you already have access to. Everything you allocate to teams and
          people below draws on it.
        </Trans>
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <ProviderSelect value={EXISTING} allowExisting onChange={(id) => id !== EXISTING && onProvider(id)} />
        {candidates.length ? (
          <Select value={sourceId || undefined} onValueChange={setSourceId} disabled={setup.isPending}>
            <SelectTrigger className="min-w-56 flex-1" aria-label={t`Endpoint`} data-testid="org-root-source">
              <SelectValue placeholder={t`Choose an endpoint…`} />
            </SelectTrigger>
            <SelectContent>
              {candidates.map((e) => (
                <SelectItem key={e.id} value={e.id} data-testid={`org-root-source-${e.id}`}>
                  {e.name} ({e.kind === 'root' ? e.provider || t`API key` : t`chain`})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : (
          <p className="min-w-56 flex-1 text-sm text-muted-foreground" data-testid="org-root-no-source">
            <Trans>There is no endpoint you can draw on yet.</Trans>
          </p>
        )}
        <Button
          size="sm"
          disabled={!sourceId || setup.isPending}
          onClick={() => void submit()}
          data-testid="org-root-activate"
        >
          {setup.isPending ? '…' : t`Activate`}
        </Button>
      </div>
    </div>
  );
}

/** The org already has a root: an ordinary `CredentialField` against the real id, so Save/Test/
 *  Delete are the SAME code path the expert LLM Endpoints page already ships and tests. */
function OrgKeyField({
  orgId,
  endpointId,
  provider,
  credentialHint,
}: {
  orgId: string;
  endpointId: string;
  provider: string | null;
  credentialHint: string;
}) {
  const { t } = useLingui();
  const [value, setValue] = useState('');
  const [hint, setHint] = useState(credentialHint);
  // The component mounts BEFORE the key exists when the budget has just been created, and a bare
  // `useState(credentialHint)` keeps that first, empty value for good: the key was stored, the
  // page refetched, the new hint arrived as a prop -- and the field went on saying "No key stored".
  useEffect(() => setHint(credentialHint), [credentialHint]);
  const [switching, setSwitching] = useState(false);
  // Budgets below the root whose own model list the new provider does not serve: the admin has to give
  // each of those teams a model, and nothing else will tell them.
  const [needing, setNeeding] = useState<NeedsModelChange[]>([]);
  // What the provider's defaults put on this budget, read from the row itself: the note below says
  // exactly what is there, and goes away when the payer removes it.
  const endpoint = useLlmEndpoint(endpointId);
  const redirects = crossFamilyRedirects(endpoint?.filters.aliases ?? {});
  // A Vertex root the hub signs in to with its own Google identity stores no key yet can serve: there is nothing
  // to save, and a key typed here would be ignored. The chain's own hop says so (`has_credential`).
  const chain = useLlmEndpointChain(endpointId);
  const usesHubIdentity = explainsHubIdentity({
    local: false,
    provider,
    editing: { credential_hint: hint },
    storedHint: hint,
    hop: chain.data?.hops.find((hop) => hop.id === endpointId),
  });

  // Switching provider moves THIS root to the other provider in place (the hub's `switch-paying-provider`):
  // `provider` and `base_url` cannot be edited on a root, but the root keeps its id, so every team and
  // person below it stays. Removing only the stored key clears the credential and leaves the provider,
  // which is why a key delete appears to change nothing about the locked dropdown.
  if (switching) {
    return (
      <>
        <OrgKeyCreateForm
          orgId={orgId}
          onCancel={() => setSwitching(false)}
          onSwitched={(result) => {
            setSwitching(false);
            setNeeding(result.needs_model_change);
          }}
        />
      </>
    );
  }

  return (
    <div className="flex flex-col gap-1.5" data-testid="org-root-key">
      <div className="flex items-center gap-3">
        <ProviderSelect value={provider} locked />
        <div className="min-w-56 flex-1">
          {usesHubIdentity ? (
            <p className="text-sm text-muted-foreground" data-testid="org-root-hub-identity">
              <Trans>Flowpad's own Google identity pays for this organization. No key is needed.</Trans>
            </p>
          ) : (
            <CredentialField
              endpointId={endpointId}
              provider={provider}
              credentialHint={hint}
              value={value}
              onChange={setValue}
              onStored={setHint}
            />
          )}
        </div>
      </div>
      {redirects.length > 0 && hint && (
        <p className="text-xs text-muted-foreground" data-testid="org-root-redirects">
          <Trans>
            Suggested for this provider: requests for {redirects.map(([from]) => from).join(', ')} models are answered
            by {redirects.map(([, to]) => to).join(', ')} models. You can change this under Advanced.
          </Trans>
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        <Trans>The provider is fixed once a budget exists.</Trans>{' '}
        <Button
          type="button"
          variant="link"
          className="h-auto p-0 text-xs"
          data-testid="org-root-replace"
          onClick={() => setSwitching(true)}
        >
          <Trans>Use a different provider</Trans>
        </Button>
      </p>

      <ConfirmDialog
        open={needing.length > 0}
        onOpenChange={(open) => !open && setNeeding([])}
        title={t`Choose a model for these teams`}
        description={t`The new provider does not offer the models these budgets are set to. Open each team and pick a model it can use, or its members will be refused: ${needing
          .map((n) => `${n.scope_name ?? n.name} (${n.models.join(', ')})`)
          .join('; ')}`}
        confirmLabel={t`OK`}
        onConfirm={() => setNeeding([])}
        testId="org-root-needs-model"
      />
    </div>
  );
}
