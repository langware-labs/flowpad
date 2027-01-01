/**
 * One run: what was asked, what came out, and the raw record underneath.
 *
 * Outputs lead. The single worst thing about the old artifact view was that a
 * generated HTML report — a thing whose entire purpose is to be read — was
 * shown as escaped markup in a 340px `<pre>`. Here a renderable file renders,
 * in a pane wide enough for it.
 */
import { Plural, Trans } from '@lingui/react/macro';
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import apiClient from '@sdk/client';
import { formatBytes } from '@src/utils/format-bytes';
import { localHtmlRef, OpenInBrowserButton } from '@src/lib/open-in-browser';
import { timeSince } from '@src/utils/duration';
import { openAgenticProcess } from '@src/navigation/agentic-process-open';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ResumeSessionButton } from '@src/components/workers/ContextWorkerToolbar';
import type { RunSummary } from './RunRow';

interface ArtifactFile {
  name: string;
  direction: 'input' | 'output';
  size: number;
  previewable: boolean;
  renderable: boolean;
  path: string;
}

interface Execution {
  key: string;
  label: string;
  seq: number;
  node: string;
  process_id?: string | null;
  files: ArtifactFile[];
}

interface RunDetailData extends RunSummary {
  instruction: string;
  workdir: string;
  worker_type: string;
  executions: Execution[];
}

interface ArtifactContent {
  name: string;
  size: number;
  path: string;
  text: string;
  renderable: boolean;
}

interface RunDetailProps {
  runId: string;
  /** Set for a run on a cloud machine: its row in the list is all this computer can read of it. */
  onMachine?: { run: RunSummary | null; loading: boolean };
}

export function RunDetail({ runId, onMachine }: RunDetailProps) {
  if (!onMachine) return <LocalRunDetail runId={runId} />;
  if (onMachine.loading)
    return (
      <p className="runs-empty pad">
        <Trans>loading…</Trans>
      </p>
    );
  const { run } = onMachine;
  if (!run)
    return (
      <p className="runs-empty pad">
        <Trans>This run is not in the machine's latest runs.</Trans>
      </p>
    );
  return (
    <div className="run-detail" data-testid="cloud-run-detail">
      <RunHeader run={run} />
      {run.prompt && <pre className="viewer-src">{run.prompt}</pre>}
      <p className="muted">
        <Trans>
          This run is on its cloud machine. Open the deployment's workspace to see its files and transcript.
        </Trans>
      </p>
    </div>
  );
}

/** Which run it is and how it went; `action` sits by its name, `children` follow its facts. */
function RunHeader({
  run,
  workerType,
  action,
  children,
}: {
  run: RunSummary;
  workerType?: string;
  action?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header>
      <div className="flex items-center gap-3">
        <h2>
          <span className={`g b-${run.badge}`}>{run.badge}</span>
          {run.name || run.id.slice(0, 8)}
        </h2>
        {action}
      </div>
      <div className="meta">
        {run.agent && <span className="chip agent">{run.agent}</span>}
        {workerType && <span className="chip">{workerType}</span>}
        <span>{timeSince(run.started_at)}</span>
        {typeof run.cost_usd === 'number' && run.cost_usd > 0 && <span>${run.cost_usd.toFixed(3)}</span>}
        {children}
      </div>
      {run.start_failure && <p className="run-fail">{run.start_failure}</p>}
    </header>
  );
}

function LocalRunDetail({ runId }: { runId: string }) {
  const [run, setRun] = useState<RunDetailData | null>(null);
  const [missing, setMissing] = useState(false);
  const [openFile, setOpenFile] = useState<{ key: string; name: string } | null>(null);
  const [content, setContent] = useState<ArtifactContent | null>(null);
  const [asSource, setAsSource] = useState(false);
  const { navigation } = useDockNavigation();

  useEffect(() => {
    setRun(null);
    setMissing(false);
    setOpenFile(null);
    setContent(null);
    let alive = true;
    void (async () => {
      try {
        const data = await apiClient.get<RunDetailData | null>(`/runs/${runId}`);
        if (!alive) return;
        if (!data) return setMissing(true);
        setRun(data);
        // Open the most interesting output straight away — a run's product is
        // why you clicked it, and one more click to see it is one too many.
        const best = pickHeadline(data.executions);
        if (best) setOpenFile(best);
      } catch {
        if (alive) setMissing(true);
      }
    })();
    return () => {
      alive = false;
    };
  }, [runId]);

  const show = useCallback(
    async (key: string, name: string) => {
      setContent(null);
      setAsSource(false);
      const q = `key=${encodeURIComponent(key)}&name=${encodeURIComponent(name)}`;
      try {
        setContent(await apiClient.get<ArtifactContent>(`/runs/${runId}/artifact?${q}`));
      } catch (e) {
        setContent({
          name,
          size: 0,
          path: '',
          renderable: false,
          text: e instanceof Error ? e.message : String(e),
        });
      }
    },
    [runId],
  );

  useEffect(() => {
    if (openFile) void show(openFile.key, openFile.name);
  }, [openFile, show]);
  // An HTML output on this machine's disk also opens in the system browser.
  const browserRef = content?.renderable ? localHtmlRef(content.path) : null;

  if (!run)
    return (
      <p className="runs-empty pad">{missing ? <Trans>Could not read this run.</Trans> : <Trans>loading…</Trans>}</p>
    );

  const outputs = run.executions.flatMap((ex) =>
    ex.files.filter((f) => f.direction === 'output').map((f) => ({ ex, f })),
  );
  const inputs = run.executions.flatMap((ex) =>
    ex.files.filter((f) => f.direction === 'input').map((f) => ({ ex, f })),
  );

  return (
    <div className="run-detail">
      <RunHeader
        run={run}
        workerType={run.worker_type}
        action={
          // No session: it never started, so there is nothing to continue.
          run.session_id && (
            <ResumeSessionButton
              workerType={run.worker_type}
              onResume={() => void openAgenticProcess(run.id, navigation, true)}
              testId="run-resume"
            />
          )
        }
      >
        {/* A run IS its process: the transcript is what it did, live while it runs. */}
        <button
          className="lnk"
          data-testid="run-open-transcript"
          onClick={() => void openAgenticProcess(run.id, navigation)}
        >
          <Trans>transcript</Trans>
        </button>
      </RunHeader>

      <section className="files">
        <h3>
          <Trans>Output</Trans> {outputs.length > 0 && <span className="muted">{outputs.length}</span>}
        </h3>
        {outputs.length === 0 ? (
          <p className="muted">
            <Trans>
              This run wrote no files. Runs launched outside a flow only produce artifacts when the agent is told where
              to write them.
            </Trans>
          </p>
        ) : (
          <ul className="filelist">
            {outputs.map(({ ex, f }) => (
              <li key={`${ex.key}/${f.name}`}>
                <button
                  className={isOpen(openFile, ex.key, f.name) ? 'on' : ''}
                  disabled={!f.previewable}
                  title={f.path}
                  onClick={() => setOpenFile({ key: ex.key, name: f.name })}
                >
                  <span className="fn">{f.name}</span>
                  {ex.label !== 'run' && <span className="chip">{ex.label}</span>}
                  <span className="sz">{formatBytes(f.size)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {content && (
        <section className="viewer">
          <div className="viewer-bar">
            <span className="fn">{content.name}</span>
            {content.renderable && (
              <button className="lnk" onClick={() => setAsSource((s) => !s)}>
                {asSource ? 'rendered' : 'source'}
              </button>
            )}
            <span className="muted path" title={content.path}>
              {content.path}
            </span>
            {browserRef && (
              <OpenInBrowserButton
                fileRef={browserRef}
                testId="run-open-browser"
                className="lnk"
                iconClassName="h-3.5 w-3.5"
              />
            )}
          </div>
          {content.renderable && !asSource ? (
            // Sandboxed: an artifact is agent-generated content, so it renders
            // with no script execution and no same-origin access to the app.
            <iframe className="viewer-frame" title={content.name} sandbox="" srcDoc={content.text} />
          ) : (
            <pre className="viewer-src">{content.text}</pre>
          )}
        </section>
      )}

      <details className="raw">
        <summary>
          <Plural
            value={inputs.length}
            one="What it was asked (# input file)"
            other="What it was asked (# input files)"
          />
        </summary>
        {run.instruction && <pre className="viewer-src">{run.instruction}</pre>}
        <ul className="filelist">
          {inputs.map(({ ex, f }) => (
            <li key={`${ex.key}/${f.name}`}>
              <button
                disabled={!f.previewable}
                title={f.path}
                onClick={() => setOpenFile({ key: ex.key, name: f.name })}
              >
                <span className="fn">{f.name}</span>
                <span className="sz">{formatBytes(f.size)}</span>
              </button>
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}

function isOpen(open: { key: string; name: string } | null, key: string, name: string): boolean {
  return !!open && open.key === key && open.name === name;
}

/** The file a person most likely wants: a rendered document beats raw data,
 *  and a later execution beats an earlier one. */
function pickHeadline(executions: Execution[]): { key: string; name: string } | null {
  const outputs = executions
    .flatMap((ex) => ex.files.filter((f) => f.direction === 'output').map((f) => ({ ex, f })))
    .filter(({ f }) => f.previewable);
  if (!outputs.length) return null;
  const best = [...outputs].reverse().find(({ f }) => f.renderable) ?? outputs[outputs.length - 1];
  return { key: best.ex.key, name: best.f.name };
}
