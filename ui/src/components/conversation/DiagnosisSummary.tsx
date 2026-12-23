import { type ReactNode, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { DiagnosisAvailability, type HelpRequestDiagnosis } from '@sdk';
import { Badge } from '@src/components/ui/badge';
import { CardLine, DetailsList, DetailsToggle } from './StatusCard';

const TONE: Record<DiagnosisAvailability, 'warning' | 'success' | 'muted'> = {
  [DiagnosisAvailability.NOT_REQUESTED]: 'muted',
  [DiagnosisAvailability.ON_ITS_WAY]: 'warning',
  [DiagnosisAvailability.READY]: 'success',
  [DiagnosisAvailability.FAILED]: 'muted',
};

/** Whether there is a diagnosis, one is coming, or none will come. */
export function DiagnosisAvailabilityLine({ availability }: { availability: DiagnosisAvailability | null }) {
  const { t } = useLingui();
  if (!availability) return null;
  const label: Record<DiagnosisAvailability, string> = {
    [DiagnosisAvailability.NOT_REQUESTED]: t`Not requested`,
    [DiagnosisAvailability.ON_ITS_WAY]: t`On its way`,
    [DiagnosisAvailability.READY]: t`Ready`,
    [DiagnosisAvailability.FAILED]: t`Could not run`,
  };
  return (
    <CardLine name={t`Diagnosis`}>
      <Badge variant={TONE[availability]} data-testid="diagnosis-availability" data-availability={availability}>
        {label[availability]}
      </Badge>
    </CardLine>
  );
}

/**
 * A help request's diagnosis — the issue as the person wrote it, in full, and the root cause; the rest
 * folded under Details. The one rendering of it: the card on the request's message adds its status and buttons
 * around it, the help task's page shows it as the task's context (with the fix in a line too).
 */
export function DiagnosisSummary({
  state,
  lead,
  fix = false,
  beside,
  moreRows = [],
}: {
  state: HelpRequestDiagnosis;
  /** A line above the issue (the card's status). */
  lead?: ReactNode;
  /** Say the fix in a line of its own, not only under Details. */
  fix?: boolean;
  /** Sits beside the Details toggle. */
  beside?: ReactNode;
  /** Rows only this host has, after the diagnosis' own. */
  moreRows?: [string, ReactNode][];
}) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const d = state.diagnosis;
  const rootCause = d ? d.title || d.summary : state.finding;
  const bug = d?.bug
    ? [d.bug.package, d.bug.version].filter(Boolean).join(' ') + (d.bug.suspected ? `\n${d.bug.suspected}` : '')
    : '';
  const env = d?.environment;
  // What Details opens: what happened, why, the fix, whose it is.
  const rows: [string, ReactNode][] = [
    [t`What happened`, d?.symptoms || d?.summary],
    [t`Root cause`, d?.rca],
    [d?.status === 'fixed' ? t`What was done` : t`Suggested fix`, d?.fix],
    [t`Whose it is`, d ? (d.cause_asset ? `${d.cause} — ${d.cause_asset}` : d.cause) : ''],
    [t`Suspected bug`, bug],
    [t`Also noticed`, (d?.findings ?? []).map((f) => f.title).join('\n')],
    [
      t`Environment`,
      env ? [env.os, env.app_version && `Flowpad ${env.app_version}`, env.instance].filter(Boolean).join(' · ') : '',
    ],
    ...moreRows,
  ];
  return (
    <>
      <div className="space-y-1 break-words">
        {lead}
        <CardLine name={t`Issue`}>
          <span dir="auto" className="block whitespace-pre-wrap" data-testid="diagnosis-issue">
            {state.request || state.issue}
          </span>
        </CardLine>
        <DiagnosisAvailabilityLine availability={state.availability} />
        {rootCause && <CardLine name={t`Root cause`}>{rootCause}</CardLine>}
        {fix && d?.fix && <CardLine name={t`Fix`}>{d.fix}</CardLine>}
      </div>
      <div className="flex items-center gap-2">
        <DetailsToggle open={open} onToggle={() => setOpen((v) => !v)} testId="diagnosis-details-toggle" />
        {beside}
      </div>
      {open && <DetailsList rows={rows} testId="diagnosis-details" />}
    </>
  );
}
