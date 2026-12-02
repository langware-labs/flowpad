import {
  credentialsService,
  type CloudLink,
  type CloudProvider,
  type ManagerDiscovery,
  type Project,
  type SecretManagerInfo,
} from '@sdk';
import { ManagerDiscoveryView, managerLabel, runDiscoveryStep } from '@src/components/credentials/SecretVaultPicker';
import { Button } from '@src/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { describeApiError } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { ChevronDown, Loader2 } from 'lucide-react';
import React, { useEffect, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { FlowIcon } from '@sdk/react/FlowIcon';

const LABELS: Record<CloudProvider, string> = { gcp: 'Google Cloud', aws: 'AWS', azure: 'Azure' };

/** A provider's mark, from the brand icon pack (`brands.gcp` …). */
const CloudLogo = ({ provider, className = 'h-4 w-4' }: { provider: CloudProvider; className?: string }) => (
  <FlowIcon icon={`brands.${provider}`} className={`shrink-0 ${className}`} data-testid={`cloud-logo-${provider}`} />
);

export const cloudLinkLabel = (link: CloudLink) => `${LABELS[link.provider] ?? link.provider} · ${link.project_id}`;

/** The project's cloud link, read once and kept current after a pick. */
export function useCloudLink(projectId: string) {
  const [link, setLink] = useState<CloudLink | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    credentialsService
      .cloudLink(projectId)
      .then((state) => live && setLink(state.link))
      .catch(() => live && setLink(null));
    return () => {
      live = false;
    };
  }, [projectId]);
  return [link, setLink] as const;
}

/**
 * Picks the project's cloud project the way adding a Google Cloud vault does: the provider's manager checks
 * its CLI and sign-in (Install / Sign in with Google when one is missing), then lists the projects. Only
 * providers that a secret manager lists are offered (`cloud_provider` on its manifest).
 */
export function CloudProjectPopover({
  projectId,
  link,
  onLinked,
  trigger,
  side = 'bottom',
}: {
  projectId: string;
  link: CloudLink | null | undefined;
  onLinked: (link: CloudLink | null) => void;
  trigger: React.ReactNode;
  /** Which way it opens: the footer's menu opens it upward. */
  side?: 'top' | 'bottom';
}) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const [managers, setManagers] = useState<SecretManagerInfo[] | null>(null);
  const [provider, setProvider] = useState<CloudProvider | ''>('');
  /** What the provider's manager found; undefined while it looks. Kept across opens: it is looked at again
   *  only when the provider changes or after Install / Sign in. */
  const [found, setFound] = useState<ManagerDiscovery | null | undefined>(undefined);
  const [picked, setPicked] = useState('');
  const [asDefault, setAsDefault] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const providers = (managers ?? []).filter((m) => m.cloud_provider);
  const manager = providers.find((m) => m.cloud_provider === provider);

  // The managers, once: which clouds can be listed, the linked one first.
  useEffect(() => {
    if (!open || managers) return;
    credentialsService
      .listManagers()
      .then((list) => {
        setManagers(list);
        const first =
          list.find((m) => !!link && m.cloud_provider === link.provider) ?? list.find((m) => m.cloud_provider);
        setProvider((first?.cloud_provider as CloudProvider) ?? '');
      })
      .catch(() => setManagers([]));
  }, [open, managers, link]);

  const look = async (of: CloudProvider) => {
    setFound(undefined);
    setError(null);
    try {
      const res = await credentialsService.cloudProjects(of);
      setFound(res);
      setPicked(link?.provider === of ? link.project_id : (res?.choices[0]?.value ?? ''));
    } catch (err) {
      setFound(null);
      setError(describeApiError(err, t`Could not list the projects.`).message);
    }
  };

  useEffect(() => {
    if (provider) void look(provider);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- looks again only when the provider changes
  }, [provider]);

  const again = (work: () => Promise<{ ok: boolean; detail: string }>) => {
    if (!provider) return;
    void runDiscoveryStep(work, { setBusy, setError, failed: t`It did not work.` }).then(() => look(provider));
  };

  const save = async () => {
    if (!provider || !picked) return;
    setBusy(true);
    try {
      const state = await credentialsService.setCloudLink(projectId, { provider, project_id: picked }, asDefault);
      onLinked(state.link);
      setOpen(false);
    } catch (err) {
      setError(describeApiError(err, t`Could not link the project.`).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent
        side={side}
        align={side === 'top' ? 'end' : 'start'}
        collisionPadding={8}
        className="w-[360px] p-3"
        data-testid="project-cloud-picker"
      >
        {providers.length > 1 && (
          <div className="mb-2 flex gap-1 text-xs" role="tablist">
            {providers.map((m) => (
              <button
                key={m.name}
                type="button"
                role="tab"
                aria-selected={provider === m.cloud_provider}
                onClick={() => setProvider(m.cloud_provider as CloudProvider)}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded px-2 py-1',
                  provider === m.cloud_provider ? 'bg-accent' : 'text-muted-foreground',
                )}
                data-testid={`project-cloud-provider-${m.cloud_provider}`}
              >
                <CloudLogo provider={m.cloud_provider as CloudProvider} className="h-3.5 w-3.5" />
                {managerLabel(m)}
              </button>
            ))}
          </div>
        )}
        {managers && !manager ? (
          <p className="text-xs text-muted-foreground" data-testid="project-cloud-none">
            <Trans>No secret manager on this computer lists cloud projects.</Trans>
          </p>
        ) : !manager || found === undefined ? (
          <div className="flex items-center gap-2 text-xs text-muted-foreground" data-testid="project-cloud-checking">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            {manager && <Trans>Checking {managerLabel(manager)}…</Trans>}
          </div>
        ) : (
          found && (
            <ManagerDiscoveryView
              manager={manager}
              found={found}
              saving={busy}
              onAgain={again}
              picked={picked}
              setPicked={setPicked}
            />
          )
        )}
        {found?.needs === 'pick' && (
          <>
            <label className="mt-2 flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={asDefault}
                onChange={(e) => setAsDefault(e.target.checked)}
                data-testid="project-cloud-default"
              />
              <Trans>Default for new projects on this machine</Trans>
            </label>
            <div className="mt-2 flex justify-end">
              <Button size="sm" onClick={() => void save()} disabled={busy || !picked} data-testid="project-cloud-link">
                <Trans>Link {picked}</Trans>
              </Button>
            </div>
          </>
        )}
        {error && <div className="pt-1 text-[11px] text-muted-foreground">{error}</div>}
      </PopoverContent>
    </Popover>
  );
}

/**
 * The project's cloud project — a provider and its project id (`project_manifest.json` `cloud`). Google
 * Cloud Secret Manager takes its project from it, so adding that vault asks nothing.
 */
export const ProjectCloudProjectCard: React.FC<{ project: Project }> = ({ project }) => {
  const { t } = useLingui();
  const projectId = String(project.id);
  const [link, setLink] = useCloudLink(projectId);

  return (
    <div className="rounded-lg border border-border p-4" data-testid="project-cloud-card">
      <div className="mb-3 flex items-center gap-2">
        <span className="flex gap-1">
          {(Object.keys(LABELS) as CloudProvider[]).map((p) => (
            <CloudLogo key={p} provider={p} />
          ))}
        </span>
        <h3 className="text-sm font-medium">
          <Trans>Cloud provider</Trans>
        </h3>
      </div>
      <p className="mb-4 text-xs text-muted-foreground">
        <Trans>
          The cloud provider and project this project's secrets live in. Used by Google Cloud Secret Manager.
        </Trans>
      </p>
      <CloudProjectPopover
        projectId={projectId}
        link={link}
        onLinked={setLink}
        trigger={
          <Button
            variant="outline"
            className="justify-start gap-2"
            aria-label={t`Change this project's cloud provider`}
            data-testid="project-cloud-trigger"
          >
            {link === undefined ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : link ? (
              <>
                <CloudLogo provider={link.provider} />
                <span>{cloudLinkLabel(link)}</span>
              </>
            ) : (
              <Trans>Not set</Trans>
            )}
            <ChevronDown className="ms-auto h-4 w-4 text-muted-foreground" />
          </Button>
        }
      />
    </div>
  );
};
