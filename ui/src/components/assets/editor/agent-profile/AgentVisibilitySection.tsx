import {
  Agent,
  clearPublicAccess,
  cloudManager,
  getPublicAccess,
  PUBLIC_VIEWER_ROLE,
  setPublicAccess,
  type AgentVersionState,
} from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { Globe, GlobeLock, Loader2 } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';

import { Button } from '@src/components/ui/button';
import { CopyButton } from '@src/components/ui/copy-button';
import { ShareButton } from '@src/components/entity-actions/ShareButton';
import { endpointTypeId } from '@src/components/llm-endpoints/llm-endpoints-pointer';
import { fundingSources } from '@src/components/llm-endpoints/funding-sources';
import { useLlmEndpoints } from '@src/components/llm-endpoints/use-llm-endpoints';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

import { DEFAULT_CAP_USD, DEFAULT_MAX_DEPLOYMENTS, turnOnPublicDeployments } from './AgentAutoLaunchTab';
import { AgentPublishButton } from './AgentPublishButton';
import { ShareAgentDialog } from './ShareAgentDialog';

/**
 * The "launch a new sandbox running this agent" link (`<hub>/launch?agent=<id>`).
 *
 * `/launch` is served by the hub's app origin, not this computer's local backend, so the
 * origin is `cloudAppUrl` — the account's hub (dev/staging/prod), read off `cloud/status`.
 */
export function agentLaunchLink(agent: Agent): string | null {
  const hubUrl = cloudManager.cloudAppUrl;
  if (!hubUrl) return null;
  return `${hubUrl.replace(/\/+$/, '')}${agentLaunchPath(agent)}`;
}

/** The launch page's path on the hub app, for a router navigation inside it. */
export function agentLaunchPath(agent: Pick<Agent, 'id'>): string {
  return `/launch?agent=${encodeURIComponent(agent.id)}`;
}

/**
 * The role the `visitor` audience holds on the agent: "Set public" and public deployments (the Auto-launch
 * tab) write the same one stamp. null until the hub
 * reports one — an unread or unreadable grant (not the owner, or a hub without the API) shows as private.
 * Not read until `published`: the stamp lives on the hub row, which an unpublished agent does not have.
 */
export function useVisitorRole(agent: Agent, published: boolean): [string | null, (role: string | null) => void] {
  const [role, setRole] = useState<string | null>(null);

  // Keyed on the id, not the entity: a re-render may hand over a fresh `Agent` for the same row.
  const agentRef = useRef(agent);
  agentRef.current = agent;
  useEffect(() => {
    let cancelled = false;
    setRole(null);
    if (!published) return;
    getPublicAccess(agentRef.current.typeId, 'visitor')
      // A hub without the public-access API answers this path with the agent row itself — no `audience`.
      .then((access) => !cancelled && access?.audience === 'visitor' && setRole(access.roles.join(', ') || null))
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [agent.id, published]);

  return [role, setRole];
}

/**
 * Toggle the agent's public access for the `visitor` audience: Set public when that audience holds
 * no role, Remove public access when it does (any role, the visitor-trial one included).
 */
function PublicAccessButton({
  agent,
  role,
  setRole,
  onNeedsDeployment,
}: {
  agent: Agent;
  role: string | null;
  setRole: (role: string | null) => void;
  /** Called after Set public when the agent has no public-link deployment: outsiders cannot launch it yet. */
  onNeedsDeployment: () => void;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);

  const isPublic = role !== null;

  const handleClick = async () => {
    setBusy(true);
    try {
      const access = isPublic
        ? await clearPublicAccess(agent.typeId, 'visitor')
        : await setPublicAccess(agent.typeId, 'visitor', PUBLIC_VIEWER_ROLE);
      setRole(access.roles.join(', ') || null);
      if (isPublic) {
        notify.success({
          title: t`Public access removed`,
          message: t`Only people you share with can view this agent.`,
        });
      } else {
        notify.success({ title: t`Agent is public`, message: t`Anyone with the link can view this agent.` });
        const deployments = await agent.publicDeployments().catch(() => null);
        if (deployments && deployments.settings?.allow_visitor_deployment !== true) onNeedsDeployment();
      }
    } catch (e) {
      notify.error({
        title: isPublic ? t`Could not remove public access` : t`Could not make the agent public`,
        message: errorMessage(e, t`The hub refused the change.`),
        forceToast: true,
      });
    } finally {
      setBusy(false);
    }
  };

  const Icon = busy ? Loader2 : isPublic ? GlobeLock : Globe;
  return (
    <Button
      variant="outline"
      size="sm"
      onClick={() => void handleClick()}
      disabled={busy}
      title={
        isPublic
          ? t`Anyone with the link can view this agent — remove to make it private again`
          : t`Let anyone with the link view this agent — its files stay private`
      }
      data-testid="agent-public-access"
    >
      <Icon className={`me-1.5 h-3.5 w-3.5${busy ? 'animate-spin' : ''}`} />
      {isPublic ? <Trans>Remove public access</Trans> : <Trans>Set public</Trans>}
    </Button>
  );
}

/**
 * After Set public: the Launch link runs the agent for an outsider only through a public-link deployment
 * (the hub's `visitor-sandbox`). Offer to turn one on here with the Deployments tab's defaults — the same
 * `turnOnPublicDeployments` call — so the owner ends with one link that works.
 */
function PublicDeployOffer({
  agent,
  role,
  setRole,
  onDone,
}: {
  agent: Agent;
  role: string | null;
  setRole: (role: string | null) => void;
  onDone: () => void;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const { endpoints } = useLlmEndpoints();
  const source = fundingSources(endpoints)[0];

  const accept = async () => {
    if (!source) return;
    setBusy(true);
    try {
      const stamped = await turnOnPublicDeployments(
        agent,
        {
          mode: 'link',
          max_deployments: DEFAULT_MAX_DEPLOYMENTS,
          llm_source: endpointTypeId(source.id),
          cap_usd: DEFAULT_CAP_USD,
        },
        role,
      );
      setRole(stamped);
      onDone();
    } catch (e) {
      notify.error({
        title: t`Could not turn on public deployments`,
        message: errorMessage(e, t`The hub refused the change.`),
        forceToast: true,
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-3 rounded-md border border-border p-2 text-xs" data-testid="agent-public-deploy-offer">
      <p className="text-muted-foreground">
        {source ? (
          <Trans>
            People outside the project can run it from the Launch link only with a public deployment. Each gets a
            machine of their own, funded up to ${DEFAULT_CAP_USD} from {source.name}.
          </Trans>
        ) : (
          <Trans>
            People outside the project can run it from the Launch link only with a public deployment, which needs a
            token source. Add one, then turn it on under Deployments.
          </Trans>
        )}
      </p>
      <div className="mt-2 flex gap-2">
        {source && (
          <Button size="sm" onClick={() => void accept()} disabled={busy} data-testid="agent-public-deploy-offer-accept">
            {busy && <Loader2 className="me-1.5 h-3.5 w-3.5 animate-spin" />}
            <Trans>Allow anyone with the link to run it</Trans>
          </Button>
        )}
        <Button variant="ghost" size="sm" onClick={onDone} disabled={busy}>
          <Trans>Not now</Trans>
        </Button>
      </div>
    </div>
  );
}

/**
 * Share the agent by email (a hub role on the agent), make it public, and, once published, its
 * launch link. All need the agent on the hub: the invite and the public grant only land on a
 * published row — so an unpublished agent is offered Publish here, the same control the deploy
 * checklist uses. `onPublished` re-reads the version that decides `published`.
 */
export function AgentVisibilitySection({
  agent,
  version,
  onPublished,
}: {
  agent: Agent;
  version: AgentVersionState | null;
  onPublished?: () => void | Promise<void>;
}) {
  const { t } = useLingui();
  const published = version?.published === true;
  const launchLink = published ? agentLaunchLink(agent) : null;
  const [shareOpen, setShareOpen] = useState(false);
  const [visitorRole, setVisitorRole] = useVisitorRole(agent, published);
  const [offerDeploy, setOfferDeploy] = useState(false);

  return (
    <section className="mt-4 border-t pt-4" data-testid="agent-visibility">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">
          <Trans>Visibility Settings</Trans>
        </h3>
        <div className="flex items-center gap-2">
          {published ? (
            <PublicAccessButton
              agent={agent}
              role={visitorRole}
              setRole={setVisitorRole}
              onNeedsDeployment={() => setOfferDeploy(true)}
            />
          ) : (
            // Unknown (`version` unread) is not "unpublished": nothing is offered until it is known.
            version && <AgentPublishButton agent={agent} onPublished={onPublished} testId="agent-visibility-publish" />
          )}
          <ShareButton
            onClick={() => setShareOpen(true)}
            disabled={!published}
            tooltip={published ? t`Share this agent with specific people` : t`Publish this agent to share it`}
            testId="agent-share-with-people"
          />
        </div>
      </div>
      {offerDeploy && visitorRole !== null && (
        <PublicDeployOffer
          agent={agent}
          role={visitorRole}
          setRole={setVisitorRole}
          onDone={() => setOfferDeploy(false)}
        />
      )}
      {launchLink && (
        <div className="mt-3" data-testid="agent-launch-link">
          <p className="mb-1 text-xs text-muted-foreground">
            <Trans>Launch link: opens this agent on a desktop or in a cloud sandbox</Trans>
          </p>
          <div className="flex items-center gap-2 rounded-md border border-border px-2 py-1.5">
            <span className="min-w-0 flex-1 truncate font-mono text-xs text-muted-foreground">{launchLink}</span>
            <CopyButton
              value={launchLink}
              testId="agent-launch-link-copy"
              title={t`Copy launch link`}
              copiedIconClassName="text-green-500"
              className="shrink-0 rounded-sm p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            />
          </div>
          <p className="mt-1 text-xs text-muted-foreground" data-testid="agent-launch-link-hint">
            <Trans>
              This is the link to share. People the project is shared with launch it on their desktop; anyone else
              gets a machine of their own when the agent has a public deployment.
            </Trans>
          </p>
        </div>
      )}
      <ShareAgentDialog open={shareOpen} onOpenChange={setShareOpen} agent={agent} />
    </section>
  );
}
