import { t } from '@lingui/core/macro';
import {
  AgentTrace,
  AgenticProcess,
  ExpressionNode,
  ProcessKind,
  QueryFilter,
  QueryRequest,
  Skill,
  TypeId,
} from '@sdk';
import { notify } from '@src/notifications';
import { basename } from '@src/components/asset-manager/asset-row-helpers';
import { startContextWorker } from '@src/components/workers/context-worker';
import type { AgentTraceDoc, TraceFinding } from '../agent-trace/trace-types';

const SKILLIT_NAME = 'skillit';
const AGENT_TRACE_NAME = 'agent-trace';

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * All skills indexed by name (non-React; the cache-first query makes repeat
 * calls cheap). Shared by the in-trace Evaluate path here and the tab-close
 * adapter so the "fetch all skills, index by name" logic lives in one place —
 * the reactive `useSkillsByName` hook mirrors this for React callers.
 */
export async function loadSkillsByName(): Promise<Map<string, Skill>> {
  const skills = await Skill.query<Skill>(new QueryRequest({ type: Skill.type, scope: [], name: 'skillsByName:all' }));
  return new Map(skills.map((s) => [s.name, s]));
}

interface SkillRun {
  /** A function is asked once the session is there: what it writes is not left behind by a start that never was. */
  prompt: string | ((process: AgenticProcess) => Promise<string>);
  /** The title of the error when the skill is not installed. */
  notInstalled: string;
  kind?: ProcessKind;
  /** The list the run shows in, when that is not its item's; empty for none. */
  target?: string;
  /** Otherwise it names itself after its first prompt. */
  name?: string;
  /** Kept apart from the session its item comes back to, under this key. */
  key?: string;
  canAsk?: boolean;
}

/** Runs a skill in the background, in `item`'s project: every call is another session. Null: it did not start. */
export async function runSkillWorker(
  attachSkillName: string,
  item: TypeId,
  { prompt, notInstalled, kind = ProcessKind.Execution, target, name, key, canAsk }: SkillRun,
): Promise<AgenticProcess | null> {
  const skill = (await loadSkillsByName()).get(attachSkillName) ?? null;
  if (!skill) {
    notify.error({ title: notInstalled, message: t`The "${attachSkillName}" skill is not installed.` });
    return null;
  }
  const started = await startContextWorker(item, {
    kind,
    target,
    canAsk,
    fresh: true,
    pty_mode: false,
    session: { name, context_key: key },
  });
  const proc = started && (await AgenticProcess.getById<AgenticProcess>(started.process_id));
  if (!proc) return null;
  // No prompt at the start: the skill has to be there first.
  try {
    await proc.embeddedAssets.attach(skill.typeId.toString());
  } catch (err) {
    console.error(`[skillWorker] attach ${attachSkillName} failed`, err);
  }
  await proc.submit(typeof prompt === 'string' ? prompt : await prompt(proc));
  return proc;
}

/**
 * Evaluate how `skill` was used in a run that was just closed. In that run's folder, listed with the skill; nobody is
 * there to ask for a project.
 */
export function launchSkillEval(skill: Skill, run: AgenticProcess): Promise<AgenticProcess | null> {
  const session = run.session_id ? ` (session ${run.session_id})` : '';
  return runSkillWorker(SKILLIT_NAME, run.typeId, {
    prompt:
      `Use the skillit skill to evaluate the skill "${skill.name}". Context: it was just used in the closed run ${run.id}${session}. ` +
      `Review how this skill is written and how it was used, against skill-writing best practices, and report findings.`,
    notInstalled: 'Cannot evaluate skill',
    target: skill.typeId.toString(),
    canAsk: false,
  });
}

/**
 * Launch the **agent-trace** analyzer on a past session that used `skill` (the "analyze" step of the asset improvement
 * cycle). Produces an `AgentTrace` record keyed to `sessionId` (with verified per-asset `by_skill` findings), surfaced
 * by `useSessionAnalyses(sessionId)`.
 */
export function launchSessionAnalysis(
  skill: Skill,
  sessionId: string,
  workerType: string = 'claude',
): Promise<AgenticProcess | null> {
  return runSkillWorker(AGENT_TRACE_NAME, skill.typeId, {
    prompt:
      `Use the agent-trace skill to analyze session ${sessionId} (worker type: ${workerType}) ` +
      `and produce the AgentTrace record.`,
    notInstalled: 'Cannot analyze session',
    kind: ProcessKind.Analysis,
    target: '',
    key: `trace:${sessionId}`,
  });
}

export interface LaunchAssetAnalysisArgs {
  assetKey: string;
  assetTypeid: string;
  assetPath: string;
  assetLabel: string;
  issueRequest: string;
  /** The session the asset was used in: it is what is analyzed, and its folder is where the work runs. */
  run: AgenticProcess;
  workerType: string;
}

export function launchAssetAnalysis({
  assetKey,
  assetTypeid,
  assetPath,
  assetLabel,
  issueRequest,
  run,
  workerType,
}: LaunchAssetAnalysisArgs): Promise<AgenticProcess | null> {
  return runSkillWorker(AGENT_TRACE_NAME, run.typeId, {
    prompt:
      `Use the agent-trace skill to analyze session ${run.session_id} (worker type: ${workerType}) for a targeted asset improvement.\n\n` +
      `Asset:\n- key: ${assetKey}\n- typeid: ${assetTypeid}\n- label: ${assetLabel}\n- path: ${assetPath}\n\n` +
      `User requested fix:\n${issueRequest}\n\n` +
      `Do not edit files. Produce the AgentTrace record for this session. In trace.json, include verified findings under ` +
      `annotations.by_asset["${assetKey}"] with { asset_ref: "${assetPath}", typeid: "${assetTypeid}", findings: [...] }. ` +
      `Each finding must include concrete evidence from the transcript and be specific enough for a correction worker to apply.`,
    notInstalled: 'Cannot analyze asset',
    kind: ProcessKind.Analysis,
    target: assetTypeid,
    name: `Improve ${assetLabel} — analyze`,
    key: `trace:${assetTypeid}`,
  });
}

export interface AssetAnalysisResult {
  trace: AgentTrace;
  findings: TraceFinding[];
}

function traceCreatedMs(trace: AgentTrace): number {
  const raw =
    (trace as unknown as { created_date?: string | Date; createdDate?: string | Date }).created_date ??
    (trace as unknown as { createdDate?: string | Date }).createdDate;
  if (raw instanceof Date) return raw.getTime();
  if (typeof raw === 'string') {
    const ms = Date.parse(raw);
    return Number.isNaN(ms) ? 0 : ms;
  }
  return 0;
}

async function readTraceDoc(trace: AgentTrace): Promise<AgentTraceDoc | null> {
  try {
    const raw = await trace.doc?.read();
    return raw ? (JSON.parse(raw) as AgentTraceDoc) : null;
  } catch {
    return null;
  }
}

/**
 * Pure bucket selection for a targeted-asset analysis: `annotations.by_asset`
 * keyed by the launch key (a mis-keyed but field-populated bucket is rescued
 * by the asset_ref/typeid scan). When the trace has NO by_asset at all — a
 * pre-by_asset analyzer — fall back to the legacy heuristic of the asset
 * main-file stem as a `by_skill` key (`vibe.md` → by_skill["vibe"]; only
 * meaningful for single-file agents — remove once pre-by_asset traces age
 * out). A present-but-empty by_asset bucket is a real "analyzer found
 * nothing" signal and does NOT fall through.
 */
export function selectAssetFindings(
  doc: AgentTraceDoc | null,
  sel: { assetKey: string; assetTypeid: string; assetPath: string },
): TraceFinding[] {
  const byAsset = doc?.annotations?.by_asset ?? {};
  const bucket =
    byAsset[sel.assetKey] ??
    Object.values(byAsset).find((value) => value.asset_ref === sel.assetPath || value.typeid === sel.assetTypeid);
  if (bucket || Object.keys(byAsset).length) return bucket?.findings ?? [];
  const stem = basename(sel.assetPath).replace(/\.[^.]+$/, '');
  return (stem && doc?.annotations?.by_skill?.[stem]?.findings) || [];
}

async function findAssetAnalysisResult(
  sessionId: string,
  assetKey: string,
  assetTypeid: string,
  assetPath: string,
  sinceMs: number,
): Promise<AssetAnalysisResult | null> {
  const traces = await AgentTrace.query<AgentTrace>(
    new QueryRequest({
      type: AgentTrace.type,
      scope: [],
      name: `agentTracesForAssetImprove:${sessionId}`,
      query: new QueryFilter({ match: new ExpressionNode({ session_id: sessionId }) }),
    }),
  );
  const ordered = [...traces].sort((a, b) => traceCreatedMs(b) - traceCreatedMs(a));
  for (const trace of ordered) {
    const created = traceCreatedMs(trace);
    if (created && created < sinceMs - 5000) continue;
    const doc = await readTraceDoc(trace);
    const findings = selectAssetFindings(doc, { assetKey, assetTypeid, assetPath });
    if (findings.length) return { trace, findings };
  }
  return null;
}

export async function waitForAssetAnalysisResult(args: {
  sessionId: string;
  assetKey: string;
  assetTypeid: string;
  assetPath: string;
  sinceMs: number;
  attempts?: number;
}): Promise<AssetAnalysisResult | null> {
  const attempts = args.attempts ?? 20;
  for (let i = 0; i < attempts; i += 1) {
    const result = await findAssetAnalysisResult(
      args.sessionId,
      args.assetKey,
      args.assetTypeid,
      args.assetPath,
      args.sinceMs,
    );
    if (result) return result;
    await sleep(1000);
  }
  return null;
}

export interface LaunchSkillCorrectArgs {
  /** The skill being corrected — the process is keyed to its TypeId. */
  targetSkill: Skill;
  /** The analyzed session (for the correction prompt context). */
  sessionId?: string | null;
  /** The verified per-asset findings (`AgentTrace.annotations.by_skill[<skill>].findings`). */
  findings: unknown[];
  /**
   * When set, the improvement is started from this analysis trace instead of
   * the skill — so it surfaces as that analysis's improvement
   * (`useProcessesForTarget(trace.typeId, Execution)`), the "attached to the
   * analysis" link the terminal Analysis side-window relies on.
   */
  analysisTrace?: AgentTrace | null;
}

export interface LaunchAssetCorrectArgs {
  assetKey: string;
  assetTypeid: string;
  assetPath: string;
  assetLabel: string;
  workdir: string;
  file: string;
  issueRequest: string;
  run: AgenticProcess;
  findings: unknown[];
  analysisTrace: AgentTrace;
}

export function launchAssetCorrect({
  assetKey,
  assetTypeid,
  assetPath,
  assetLabel,
  workdir,
  file,
  issueRequest,
  run,
  findings,
  analysisTrace,
}: LaunchAssetCorrectArgs): Promise<AgenticProcess | null> {
  if (!findings.length) {
    notify.error({ title: t`Nothing to improve`, message: t`No substantiated findings to apply for this asset.` });
    return Promise.resolve(null);
  }
  return runSkillWorker(SKILLIT_NAME, run.typeId, {
    prompt:
      `Use the skillit skill in CORRECT mode on the asset "${assetLabel}". (from analysis of session ${run.session_id})\n\n` +
      `Asset identity:\n- key: ${assetKey}\n- typeid: ${assetTypeid}\n- asset path: ${assetPath}\n- working directory: ${workdir}\n- main file: ${file}\n\n` +
      `User requested fix:\n${issueRequest}\n\n` +
      `Apply these verified findings and edit the asset in place. Only edit files inside the asset path when it is a folder-backed asset; otherwise only edit the main file. ` +
      `Map each change to its finding and keep unrelated behavior unchanged.\n\n` +
      JSON.stringify(findings, null, 2),
    notInstalled: 'Cannot improve asset',
    target: analysisTrace.typeId.toString(),
    name: `Improve ${assetLabel} — apply`,
  });
}

/**
 * Launch skillit in **correct mode** fed the analysis's verified per-asset
 * findings (the "improve" step). The worker edits `SKILL.md` in place; the
 * caller commits the result via the `commit-asset` action once it finishes.
 */
export function launchSkillCorrect({
  targetSkill,
  sessionId,
  findings,
  analysisTrace,
}: LaunchSkillCorrectArgs): Promise<AgenticProcess | null> {
  if (!findings.length) {
    notify.error({ title: t`Nothing to improve`, message: t`No substantiated findings to apply for this skill.` });
    return Promise.resolve(null);
  }
  const ctx = sessionId ? ` (from analysis of session ${sessionId})` : '';
  return runSkillWorker(SKILLIT_NAME, (analysisTrace ?? targetSkill).typeId, {
    prompt:
      `Use the skillit skill in CORRECT mode on the skill "${targetSkill.name}".${ctx} ` +
      `Apply these per-asset findings, mapping each fix to its issue, and edit the skill in place:\n\n` +
      JSON.stringify(findings, null, 2),
    notInstalled: 'Cannot improve skill',
  });
}
