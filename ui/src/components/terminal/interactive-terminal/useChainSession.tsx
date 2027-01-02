import { type AgenticProcess, SessionRelation } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { useMemo, useState, type ReactNode } from 'react';
import { ProjectSelector } from '@src/components/project-selector';
import { projectEntitiesToSelectorItems } from '@src/components/project-selector/project-items';
import { workerLabel } from '@src/components/lens-viewer/shared/transcript-features/transcript-utils';
import { VibeWorkerSelect } from '@src/pages/flow-page/vibe-worker-select';
import { useStartWorker } from '@src/components/workers/context-worker';
import type { WorkerType } from '@src/components/workers/worker-types';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { useDefaultWorkerType } from '@src/contexts/HarnessCapabilitiesContext';
import { useProjects } from '@src/hooks/use-projects';

/** The first turn of a chained session: review the session it was chained from. */
export function chainPrompt(process: Pick<AgenticProcess, 'worker_type' | 'session_id'>): string {
  return `Review the ${workerLabel(process.worker_type ?? undefined)} session ${process.session_id}, analyze its content but don't generate files or actions. Just report.`;
}

/**
 * Forward session: pick a project (this one by default), launch a context worker there whose
 * first turn reviews this session, and open it.
 */
export function useChainSession(process: AgenticProcess): { start: () => void; picker: ReactNode } {
  const { t } = useLingui();
  const { start } = useStartWorker();
  const defaultWorkerType = useDefaultWorkerType();
  const [open, setOpen] = useState(false);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [workerType, setWorkerType] = useState<WorkerType>(defaultWorkerType);
  const { projects, isLoading } = useProjects({ enabled: open });
  const items = useMemo(() => projectEntitiesToSelectorItems(projects).filter((p) => !!p.path), [projects]);

  const launch = async () => {
    if (!projectId) return;
    const opened = await start(process.typeId, {
      worker: workerType,
      fresh: true,
      chosen: { project_id: projectId },
      target: '', // not one of this session's analyses
      prompt: () => chainPrompt(process),
      session: {
        // The backend answers with the other half: this session lists the new one as forwarded.
        shared_context_entity_data: { [process.typeId.toString()]: { relation: SessionRelation.ForwardedFrom } },
      },
    });
    if (opened) setOpen(false);
  };

  const picker = (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        setOpen(nextOpen);
      }}
    >
      <DialogContent className="sm:max-w-md" data-testid="chain-session-picker">
        <DialogHeader>
          <DialogTitle>{t`Forward session`}</DialogTitle>
          <p className="text-sm text-muted-foreground">
            {t`Choose the project this session is forwarded to and which worker handles it.`}
          </p>
        </DialogHeader>
        <div className="space-y-4">
          <div className="space-y-2">
            <div className="text-sm font-medium">{t`Project`}</div>
            <div className="h-52 rounded-md border p-2">
              <ProjectSelector
                projects={items}
                selectedId={projectId}
                onSelect={setProjectId}
                isLoading={isLoading}
              />
            </div>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-sm font-medium">{t`Worker`}</span>
            <VibeWorkerSelect value={workerType} onChange={setWorkerType} testId="chain-session-worker-select" />
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setOpen(false)}>
              {t`Cancel`}
            </Button>
            <Button type="button" disabled={!projectId} onClick={() => void launch()}>
              {t`Forward`}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );

  return {
    start: () => {
      setProjectId(process.project_id ?? null);
      setWorkerType((process.worker_type as WorkerType | null | undefined) ?? defaultWorkerType);
      setOpen(true);
    },
    picker,
  };
}
