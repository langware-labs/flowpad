import { type ReactNode, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { DiagnosisAvailability, type HelpRequestDiagnosis } from '@sdk';
import { Badge } from '@src/components/ui/badge';

const TONE: Record<DiagnosisAvailability, 'warning' | 'success' | 'muted'> = {
  [DiagnosisAvailability.NOT_REQUESTED]: 'muted',
  [DiagnosisAvailability.ON_ITS_WAY]: 'warning',
  [DiagnosisAvailability.READY]: 'success',
  [DiagnosisAvailability.FAILED]: 'muted',
};

/** A label and its value in a line. */
function CardLine({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="flex gap-3">
      <span className="w-24 shrink-0 text-muted-foreground">{name}</span>
      <span className="min-w-0 text-foreground">{children}</span>
    </div>
  );
}

/** Whether there is a diagnosis, one is coming, or none will come; and what it found, when `found` says so. */
export function DiagnosisAvailabilityLine({
  availability,
  found,
}: {
  availability: DiagnosisAvailability | null;
  found?: string | null;
}) {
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
      {found && <span className="ms-2">{found}</span>}
    </CardLine>
  );
}

/**
 * A help request's diagnosis as its help task's page shows it — the issue as the person wrote it, in full, the root
 * cause and the fix; the rest folded under Details. Beside the conversation the Diagnosis app shows it.
 */
export function DiagnosisSummary({ state }: { state: HelpRequestDiagnosis }) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const d = state.diagnosis;
  const rootCause = d ? d.title || d.summary : state.finding;
  const bug = d?.bug
    ? [d.bug.package, d.bug.version].filter(Boolean).join(' ') + (d.bug.suspected ? `\n${d.bug.suspected}` : '')
    : '';
  const env = d?.environment;
  // What Details opens: what happened, why in full, whose it is.
  const rows: [string, ReactNode][] = [
    [t`What happened`, d?.symptoms || d?.summary],
    [t`Root cause`, d?.rca],
    [t`Whose it is`, d ? (d.cause_asset ? `${d.cause} — ${d.cause_asset}` : d.cause) : ''],
    [t`Suspected bug`, bug],
    [t`Also noticed`, (d?.findings ?? []).map((f) => f.title).join('\n')],
    [
      t`Environment`,
      env ? [env.os, env.app_version && `Flowpad ${env.app_version}`, env.instance].filter(Boolean).join(' · ') : '',
    ],
  ];
  return (
    <>
      <div className="space-y-1 break-words">
        <CardLine name={t`Issue`}>
          <span dir="auto" className="block whitespace-pre-wrap" data-testid="diagnosis-issue">
            {state.request || state.issue}
          </span>
        </CardLine>
        <DiagnosisAvailabilityLine availability={state.availability} />
        {rootCause && <CardLine name={t`Root cause`}>{rootCause}</CardLine>}
        {d?.fix && <CardLine name={d.status === 'fixed' ? t`What was done` : t`Suggested fix`}>{d.fix}</CardLine>}
      </div>
      <button
        type="button"
        className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        data-testid="diagnosis-details-toggle"
      >
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        {t`Details`}
      </button>
      {open && (
        <dl className="break-words rounded-md border bg-muted/30 px-2.5 py-2 text-xs" data-testid="diagnosis-details">
          {rows
            .filter(([, v]) => v)
            .map(([k, v]) => (
              <div key={k} className="mb-1 last:mb-0">
                <dt className="font-medium text-foreground">{k}</dt>
                <dd className="whitespace-pre-wrap text-muted-foreground">{v}</dd>
              </div>
            ))}
        </dl>
      )}
    </>
  );
}
