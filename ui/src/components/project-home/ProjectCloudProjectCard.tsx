import { credentialsService, type CloudLink, type CloudProvider, type DiscoveryChoice, type Project } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { describeApiError } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { ChevronDown, Cloud, Loader2 } from 'lucide-react';
import React, { useEffect, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';

const PROVIDERS: { id: CloudProvider; label: string }[] = [
  { id: 'gcp', label: 'Google Cloud' },
  { id: 'aws', label: 'AWS' },
  { id: 'azure', label: 'Azure' },
];

const providerLabel = (id: CloudProvider) => PROVIDERS.find((p) => p.id === id)?.label ?? id;

/**
 * The project's cloud project — a provider and its project id (`project_manifest.json` `cloud`). Google
 * Cloud Secret Manager takes its project from it, so adding that vault asks nothing. "Default for new
 * projects on this machine" also keeps it as this computer's default (never in the project).
 */
export const ProjectCloudProjectCard: React.FC<{ project: Project }> = ({ project }) => {
  const { t } = useLingui();
  const projectId = String(project.id);
  const [link, setLink] = useState<CloudLink | null | undefined>(undefined);
  const [open, setOpen] = useState(false);
  const [provider, setProvider] = useState<CloudProvider>('gcp');
  const [listed, setListed] = useState<{ account: string; projects: DiscoveryChoice[]; listed: boolean } | null>(null);
  const [typed, setTyped] = useState('');
  const [asDefault, setAsDefault] = useState(true);
  const [error, setError] = useState('');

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

  useEffect(() => {
    if (!open) return;
    let live = true;
    setListed(null);
    setError('');
    credentialsService
      .cloudProjects(provider)
      .then((res) => live && setListed(res))
      .catch(
        (err) =>
          live &&
          (setListed({ account: '', projects: [], listed: false }),
          setError(describeApiError(err, t`Could not list the projects.`).message)),
      );
    return () => {
      live = false;
    };
  }, [open, provider, t]);

  const choose = async (projectIdInCloud: string) => {
    const id = projectIdInCloud.trim();
    if (!id) return;
    try {
      const state = await credentialsService.setCloudLink(projectId, { provider, project_id: id }, asDefault);
      setLink(state.link);
      setOpen(false);
    } catch (err) {
      setError(describeApiError(err, t`Could not link the project.`).message);
    }
  };

  return (
    <div className="rounded-lg border border-border p-4" data-testid="project-cloud-card">
      <div className="mb-3 flex items-center gap-2">
        <Cloud className="h-4 w-4 text-muted-foreground" />
        <h3 className="text-sm font-medium">
          <Trans>Cloud project</Trans>
        </h3>
      </div>
      <p className="mb-4 text-xs text-muted-foreground">
        <Trans>The cloud project this project's secrets live in. Used by Google Cloud Secret Manager.</Trans>
      </p>

      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            variant="outline"
            className="justify-start gap-2"
            aria-label={t`Change this project's cloud project`}
            data-testid="project-cloud-trigger"
          >
            {link === undefined ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <span>{link ? `${providerLabel(link.provider)} · ${link.project_id}` : <Trans>Not linked</Trans>}</span>
            )}
            <ChevronDown className="ms-auto h-4 w-4 text-muted-foreground" />
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-[340px] p-2" data-testid="project-cloud-picker">
          <div className="flex gap-1 p-1 text-xs" role="tablist">
            {PROVIDERS.map((p) => (
              <button
                key={p.id}
                type="button"
                role="tab"
                aria-selected={provider === p.id}
                onClick={() => setProvider(p.id)}
                className={cn('rounded px-2 py-1', provider === p.id ? 'bg-accent' : 'text-muted-foreground')}
                data-testid={`project-cloud-provider-${p.id}`}
              >
                {p.label}
              </button>
            ))}
          </div>
          {listed === null ? (
            <Loader2 className="m-2 h-3.5 w-3.5 animate-spin" />
          ) : listed.listed ? (
            <>
              {listed.account && <div className="px-2 pb-1 pt-1 text-xs text-muted-foreground">{listed.account}</div>}
              <div role="radiogroup" className="max-h-64 overflow-y-auto">
                {listed.projects.map((c) => {
                  const current = link?.provider === provider && link.project_id === c.value;
                  return (
                    <button
                      key={c.value}
                      type="button"
                      role="radio"
                      aria-checked={current}
                      onClick={() => void choose(c.value)}
                      className={cn(
                        'flex h-[30px] w-full items-center gap-2 whitespace-nowrap rounded-md px-2 text-start text-sm hover:bg-accent',
                        current && 'bg-accent',
                      )}
                      data-testid={`project-cloud-choice-${c.value}`}
                    >
                      <span className="w-3.5">{current ? '●' : '○'}</span>
                      <span className="shrink-0">{c.label}</span>
                      {c.detail && <span className="truncate text-muted-foreground">· {c.detail}</span>}
                    </button>
                  );
                })}
              </div>
            </>
          ) : (
            <form
              className="flex gap-2 p-1"
              onSubmit={(e) => {
                e.preventDefault();
                void choose(typed);
              }}
            >
              <Input
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                placeholder={t`${providerLabel(provider)} project id`}
                data-testid="project-cloud-typed"
              />
              <Button type="submit" disabled={!typed.trim()} data-testid="project-cloud-link">
                <Trans>Link</Trans>
              </Button>
            </form>
          )}
          <label className="mt-1 flex items-center gap-2 border-t px-2 pt-2 text-xs">
            <input
              type="checkbox"
              checked={asDefault}
              onChange={(e) => setAsDefault(e.target.checked)}
              data-testid="project-cloud-default"
            />
            <Trans>Default for new projects on this machine</Trans>
          </label>
          {error && <div className="px-2 pt-1 text-[11px] text-muted-foreground">{error}</div>}
        </PopoverContent>
      </Popover>
    </div>
  );
};
