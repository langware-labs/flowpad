import { useMemo } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { FlowpadDiagnosis, TypeId } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { Button } from '@src/components/ui/button';
import { diagnosisToText } from '@src/components/diagnose/diagnosis-details';
import { useStartWorker } from '@src/components/workers/context-worker';
import { SquareTerminal } from 'lucide-react';

/**
 * "Open in terminal" for a diagnosis: a worker session that read it and waits for the user. A second click opens the
 * same one. It runs in the diagnosis's project; one shared from another machine asks which project here that is.
 */
export function OpenInTerminalButton({
  diagnosisId,
  asIcon,
}: {
  diagnosisId: string;
  /** Render as a compact icon button (settings table) instead of a labelled one. */
  asIcon?: boolean;
}) {
  const { t } = useLingui();
  const typeId = useMemo(() => new TypeId(FlowpadDiagnosis.type, diagnosisId), [diagnosisId]);
  const { data: diag } = useEntity<FlowpadDiagnosis>(typeId, { enabled: !!diagnosisId });
  const { start, starting } = useStartWorker();

  const open = () => {
    if (!diag) return;
    const project = diag.origin_project_name ? `\n\nProject: ${diag.origin_project_name}` : '';
    void start(typeId, {
      prompt: () =>
        `${diagnosisToText(diag)}${project}\n\nDon't do anything yet, wait for further instructions or questions.`,
    });
  };

  if (asIcon) {
    return (
      <Button
        size="sm"
        variant="ghost"
        className="h-7 w-7 p-0"
        aria-label={t`Open in terminal`}
        title={t`Open in terminal`}
        disabled={!diag || starting}
        onClick={(e) => {
          e.stopPropagation();
          open();
        }}
      >
        <SquareTerminal className="h-4 w-4" />
      </Button>
    );
  }
  return (
    <Button
      type="button"
      size="sm"
      variant="outline"
      disabled={!diag || starting}
      onClick={open}
      className="h-6 gap-1 px-2 text-xs"
      data-testid="diagnosis-open-terminal"
    >
      <SquareTerminal className="h-3.5 w-3.5" />
      <Trans>Open in terminal</Trans>
    </Button>
  );
}
