import { forwardRef, useEffect, useRef, useState, type ReactNode } from 'react';
import { FileCode, Maximize, Minus, Plus, WandSparkles, X } from 'lucide-react';
import { Project } from '@sdk';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import type { ChartFileRef } from './sequenceToMermaid';
import { Button } from '@src/components/ui/button';
import { Trans, useLingui } from '@lingui/react/macro';

/** One element's change request, before it goes to the chart's Changes list. */
export interface ChartChangeRequest {
  /** What the request is about — `<id> · <label>`, or the whole chart. */
  quote: string;
  instruction: string;
  runNow: boolean;
}

/** What a chart view gets to ask for changes: the request handler and the numbers already queued. */
export interface ChartChanges {
  request: (change: ChartChangeRequest) => void;
  /** Queued change numbers by the quote they are on. */
  marks: Map<string, number[]>;
}

/** The quote a change on an element carries: the id the worker finds it by, and its name. */
export const elementQuote = (id: string, label: string) => `${id} · ${label}`;

/** Zoom out · Fit · Zoom in, floating on the canvas corner. */
export function ZoomControls({ onFit, onIn, onOut }: { onFit: () => void; onIn: () => void; onOut: () => void }) {
  const { t } = useLingui();
  const btn = 'flex h-7 w-7 items-center justify-center rounded-md hover:bg-[var(--surface-2)]';
  return (
    <div
      className="absolute end-3 top-3 z-[2] flex items-center gap-0.5 rounded-lg border p-0.5 shadow-sm"
      style={{ background: 'var(--surface-1)', borderColor: 'var(--hairline-strong)', color: 'var(--text-secondary)' }}
      data-testid="chart-zoom"
    >
      <button type="button" className={btn} onClick={onOut} aria-label={t`Zoom out`} data-testid="chart-zoom-out">
        <Minus className="h-4 w-4" />
      </button>
      <button
        type="button"
        className="flex h-7 items-center gap-1 rounded-md px-2 text-[12px] font-medium hover:bg-[var(--surface-2)]"
        onClick={onFit}
        data-testid="chart-zoom-fit"
      >
        <Maximize className="h-3.5 w-3.5" />
        <Trans>Fit</Trans>
      </button>
      <button type="button" className={btn} onClick={onIn} aria-label={t`Zoom in`} data-testid="chart-zoom-in">
        <Plus className="h-4 w-4" />
      </button>
    </div>
  );
}

/**
 * "Change this" on a picked element: what to change, then Add (queue it in the chart's Changes
 * tab) or Add & run (queue and run the context worker now) — the same flow as a doc's wand.
 */
export function ChartChangeBox({
  label,
  at,
  files,
  onSubmit,
  onClose,
}: {
  label: string;
  /** Client coordinates to sit next to. */
  at: { x: number; y: number };
  /** The element's code files, listed above the change form. */
  files?: ReactNode;
  /** Absent: the chart takes no change requests, so the box only lists the files. */
  onSubmit?: (instruction: string, runNow: boolean) => void;
  onClose: () => void;
}) {
  const { t } = useLingui();
  const [text, setText] = useState('');
  const ref = useRef<HTMLTextAreaElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const hasFiles = !!files;
  useEffect(() => {
    if (!hasFiles) ref.current?.focus();
  }, [hasFiles]);
  // A press anywhere else closes it. A chart element is left to its own click: it picks, or unpicks.
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const onDown = (e: PointerEvent) => {
      const target = e.target as Element | null;
      if (!target || boxRef.current?.contains(target) || target.closest?.('[data-target]')) return;
      close.current();
    };
    document.addEventListener('pointerdown', onDown, true);
    return () => document.removeEventListener('pointerdown', onDown, true);
  }, []);
  const send = (runNow: boolean) => {
    if (!text.trim() || !onSubmit) return;
    onSubmit(text.trim(), runNow);
  };
  return (
    <div
      ref={boxRef}
      className="fixed z-20 w-[320px] rounded-xl border p-3 shadow-xl"
      style={{
        left: Math.max(8, Math.min(at.x, window.innerWidth - 336)),
        top: Math.max(8, Math.min(at.y, window.innerHeight - 200)),
        background: 'var(--surface-1, hsl(var(--popover)))',
        borderColor: 'var(--hairline-strong, hsl(var(--border)))',
        color: 'var(--text-primary, hsl(var(--foreground)))',
      }}
      data-testid="chart-change-box"
      onPointerDown={(e) => e.stopPropagation()}
    >
      <div className="mb-2 flex items-center gap-2 text-[12px]" style={{ color: 'var(--text-secondary)' }}>
        <WandSparkles className="h-3.5 w-3.5" />
        <span className="min-w-0 flex-1 truncate">
          <Trans>Change</Trans> <b style={{ color: 'var(--text-primary)' }}>{label}</b>
        </span>
        <button type="button" onClick={onClose} aria-label={t`Close`}>
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      {files}
      {onSubmit && (
        <>
          <textarea
            ref={ref}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') onClose();
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send(true);
            }}
            rows={3}
            placeholder={t`What should change here?`}
            className="w-full resize-none rounded-md border bg-transparent p-2 text-[13px] outline-none"
            style={{ borderColor: 'var(--hairline-strong)' }}
            data-testid="chart-change-text"
          />
          <div className="mt-2 flex justify-end gap-2">
            <button
              type="button"
              className="rounded-md border px-2.5 py-1 text-[12px] font-medium"
              style={{ borderColor: 'var(--hairline-strong)' }}
              onClick={() => send(false)}
              data-testid="chart-change-add"
            >
              <Trans>Add</Trans>
            </button>
            <button
              type="button"
              className="rounded-md px-2.5 py-1 text-[12px] font-semibold text-white"
              style={{ background: 'var(--focus, hsl(var(--primary)))' }}
              onClick={() => send(true)}
              data-testid="chart-change-run"
            >
              <Trans>Add & run</Trans>
            </button>
          </div>
        </>
      )}
    </div>
  );
}

/**
 * An element's `files`: project-relative paths, each a link that opens the file at its line. The
 * project root is resolved once on mount; a click only navigates.
 */
export function ChartFiles({ files, chartPath }: { files: ChartFileRef[]; chartPath: string }) {
  const { navigation } = useDockNavigation();
  const [root, setRoot] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  // Looked up once the list is opened: a click that never opens it costs nothing.
  useEffect(() => {
    if (!open || root) return;
    let live = true;
    void Project.getProjectByPath(chartPath).then((p) => live && setRoot(p?.fs_storage_mount_path ?? null));
    return () => {
      live = false;
    };
  }, [open, root, chartPath]);
  const list = (
    <ul className="mb-2 space-y-1 text-[12px]" data-testid="chart-files">
      {files.map((f) => (
        <li key={`${f.path}:${f.line ?? ''}`}>
          <button
            type="button"
            disabled={!root}
            className="flex w-full items-start gap-1.5 text-left hover:underline disabled:opacity-60"
            onClick={() =>
              root &&
              navigation.openMachinePath(`${root.replace(/\/+$/, '')}/${f.path}`, LOCAL_COMPUTE_NODE, { line: f.line })
            }
          >
            <FileCode className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span className="min-w-0">
              <span className="block truncate font-mono" style={{ color: 'var(--text-primary)' }}>
                {f.path}
                {f.line ? `:${f.line}` : ''}
              </span>
              {f.about && (
                <span className="block" style={{ color: 'var(--text-muted)' }}>
                  {f.about}
                </span>
              )}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
  return (
    <div className="mb-2">
      <button
        type="button"
        className="text-[12px] underline"
        style={{ color: 'var(--text-secondary)' }}
        onClick={() => setOpen((o) => !o)}
        data-testid="chart-refs-toggle"
      >
        <Trans>{files.length} refs</Trans> {open ? '▾' : '▸'}
      </button>
      {open && list}
    </div>
  );
}

/** The numbered marks of the changes queued on one element. */
export function Marks({ ns, x, y }: { ns?: number[]; x: number; y: number }) {
  if (!ns?.length) return null;
  return (
    <g data-testid="chart-change-mark">
      {ns.map((n, i) => (
        <g key={n}>
          <circle cx={x + i * 20} cy={y} r={9} fill="var(--focus)" stroke="var(--surface-1)" strokeWidth={2} />
          <text className="num" x={x + i * 20} y={y + 0.5}>
            {n}
          </text>
        </g>
      ))}
    </g>
  );
}

/** "Change chart": a request on the whole chart, not one element. */
export function ChangeWholeChart({ changes }: { changes: ChartChanges }) {
  const { t } = useLingui();
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  return (
    <>
      <Button size="sm" variant="outline" onClick={(e) => setAt({ x: e.clientX - 300, y: e.clientY + 16 })} data-testid="chart-change-whole">
        <WandSparkles className="me-1.5 h-3.5 w-3.5" />
        <Trans>Change chart</Trans>
      </Button>
      {at && (
        <ChartChangeBox
          label={t`the whole chart`}
          at={at}
          onClose={() => setAt(null)}
          onSubmit={(instruction, runNow) => {
            changes.request({ quote: t`the whole chart`, instruction, runNow });
            setAt(null);
          }}
        />
      )}
    </>
  );
}

/** Where a hover tooltip sits for a pointer at (x, y). */
export const tipStyle = (x: number, y: number) => ({
  left: `${Math.min(window.innerWidth - 328, x + 14)}px`,
  top: `${Math.max(8, y - 72)}px`,
});

/** The hover tooltip's frame; the view fills it and moves it with `tipStyle` (no render per pixel). */
export const ChartTooltip = forwardRef<HTMLDivElement, { at: { x: number; y: number }; children: ReactNode }>(
  function ChartTooltip({ at, children }, ref) {
    return (
      <div
        ref={ref}
        role="tooltip"
        data-testid="chart-tooltip"
        className="pointer-events-none fixed z-10 max-w-[320px] rounded-lg border px-2.5 py-2 text-xs shadow-lg"
        style={{ ...tipStyle(at.x, at.y), background: 'var(--surface-1)', borderColor: 'var(--hairline-strong)' }}
      >
        {children}
      </div>
    );
  },
);

/** Diagram ↔ Table. */
export function ViewToggle({ view, onChange }: { view: 'chart' | 'table'; onChange: (v: 'chart' | 'table') => void }) {
  const { t } = useLingui();
  return (
    <div className="inline-flex rounded-lg p-[3px]" style={{ background: 'var(--surface-2)' }} role="group" aria-label={t`View`}>
      {(['chart', 'table'] as const).map((v) => (
        <button
          key={v}
          type="button"
          aria-pressed={view === v}
          onClick={() => onChange(v)}
          data-testid={`chart-view-${v}`}
          className="rounded-md px-3 py-1 text-[13px] font-medium"
          style={
            view === v
              ? { background: 'var(--surface-1)', color: 'var(--text-primary)', boxShadow: '0 1px 2px rgba(0,0,0,.08)' }
              : { color: 'var(--text-secondary)' }
          }
        >
          {v === 'chart' ? <Trans>Diagram</Trans> : <Trans>Table</Trans>}
        </button>
      ))}
    </div>
  );
}

/** Props for a clickable pill or chip inside a pickable chart element: it acts, it never picks. */
export function chartAct(fn: () => void, role: 'link' | 'button' = 'link', className = 'act') {
  return {
    className,
    tabIndex: 0,
    role,
    onClick: (e: React.MouseEvent) => {
      e.stopPropagation();
      fn();
    },
    onKeyDown: (e: React.KeyboardEvent) => {
      e.stopPropagation();
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        fn();
      }
    },
  };
}
