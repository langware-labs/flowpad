import { Trans } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { AgentPlugin, Project, TypeId } from '@sdk';
import { useProject } from '@sdk/react/hooks';

import { slugify } from '@src/components/credentials/credential-draft';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { describeApiError } from '@src/lib/error-message';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { chosenParts, PartPicker, partId } from './PartPicker';
import { Refused } from './plugin-ui';
import { refusalWords } from './plugin-words';

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId?: string | null;
}

/** New plugin: its name, and what goes in. Everything the project has that a plugin can hold is in to begin with. */
export function NewPluginDialog({ open, onOpenChange, projectId }: Props) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[560px]">
        <DialogHeader>
          <DialogTitle>
            <Trans>New plugin</Trans>
          </DialogTitle>
        </DialogHeader>
        {projectId ? (
          <NewPluginForm projectId={projectId} onClose={() => onOpenChange(false)} />
        ) : (
          <p className="text-sm text-muted-foreground">
            <Trans>A plugin is made in a project. Open one first.</Trans>
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}

function NewPluginForm({ projectId, onClose }: { projectId: string; onClose: () => void }) {
  const { navigation } = useDockNavigation();
  const { project } = useProject(new TypeId(Project.type, projectId));
  const { data: plugins } = useQuery({
    queryKey: ['project-plugins', projectId],
    queryFn: () => AgentPlugin.listForProject(projectId),
  });
  const { data: all } = useQuery({
    queryKey: ['plugin-parts', projectId],
    queryFn: () => AgentPlugin.candidates(projectId),
    refetchOnMount: 'always',
  });
  const [typed, setTyped] = useState<string | null>(null);
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  useEffect(() => {
    if (all) setChosen(new Set(all.filter((c) => c.fits).map(partId)));
  }, [all]);

  // The first plugin of a project is usually the project itself.
  const name = typed ?? (plugins?.length ? '' : slugify(project?.name ?? ''));
  const create = async () => {
    setBusy(true);
    setRefused('');
    try {
      const pluginId = await AgentPlugin.createInProject(projectId, name.trim(), chosenParts(all ?? [], chosen));
      onClose();
      navigation.openDock(DockPointer.forProjectPlugins(projectId, { pluginId }));
    } catch (error) {
      const { code, message } = describeApiError(error);
      setRefused(refusalWords(code, message));
      setBusy(false);
    }
  };

  return (
    <>
      <label className="flex flex-col gap-1.5">
        <span className="text-xs font-medium">
          <Trans>Name</Trans>
        </span>
        <Input
          autoFocus
          value={name}
          onChange={(e) => setTyped(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && name.trim() && !busy && void create()}
          data-testid="new-plugin-name"
        />
      </label>
      <div className="flex flex-col gap-1.5">
        <span className="text-xs font-medium">
          <Trans>What goes in</Trans>
        </span>
        {all && <PartPicker all={all} chosen={chosen} onChange={setChosen} />}
      </div>
      {refused && <Refused>{refused}</Refused>}
      <DialogFooter>
        <Button size="sm" variant="outline" onClick={onClose}>
          <Trans>Cancel</Trans>
        </Button>
        <Button
          size="sm"
          disabled={!name.trim() || !all || busy}
          onClick={() => void create()}
          data-testid="new-plugin-create"
        >
          <Trans>Create plugin</Trans>
        </Button>
      </DialogFooter>
    </>
  );
}
