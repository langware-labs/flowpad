import { t } from '@lingui/core/macro';
import { dataContext, type Task, TaskKind, VFSPath } from '@sdk';
import { isTaskArchived } from '@src/components/task-bar/constants';
import { DockPointer } from '@src/navigation/DockPointer';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { SkillsScope } from '@src/components/assets/editor/skill/skillEditorUtils';

export const TaskEventType = {
  TASK_CREATED: 'task_created',
  TASK_UPDATED: 'task_updated',
} as const;

export const TaskStatus = {
  TO_DO: 'to_do',
  IN_PROGRESS: 'in_progress',
  DONE: 'done',
  // A delegated task's lifecycle — written by the task ledger (flow_sdk/tasks), never by a click.
  SUBMITTED: 'submitted',
  WORKING: 'working',
  INPUT_REQUIRED: 'input_required',
  FAILED: 'failed',
  CANCELED: 'canceled',
  // A person's task that waits for the person who asked — picked on the status control, or an agent's named outcome.
  WAITING_REPLY: 'waiting_reply',
} as const;

/** The three buckets every task surface shows (New / In progress / Done). */
export type TaskStatusFamily = typeof TaskStatus.TO_DO | typeof TaskStatus.IN_PROGRESS | typeof TaskStatus.DONE;

/** Where each status sits on the three-bucket board — mirrors `STATUS_FAMILY` in
 *  `flow_sdk/schema/data_spec/task_spec.py`. */
const STATUS_FAMILY: Record<string, TaskStatusFamily> = {
  [TaskStatus.TO_DO]: TaskStatus.TO_DO,
  [TaskStatus.SUBMITTED]: TaskStatus.TO_DO,
  [TaskStatus.IN_PROGRESS]: TaskStatus.IN_PROGRESS,
  [TaskStatus.WORKING]: TaskStatus.IN_PROGRESS,
  [TaskStatus.INPUT_REQUIRED]: TaskStatus.IN_PROGRESS,
  [TaskStatus.WAITING_REPLY]: TaskStatus.IN_PROGRESS,
  [TaskStatus.DONE]: TaskStatus.DONE,
  [TaskStatus.FAILED]: TaskStatus.DONE,
  [TaskStatus.CANCELED]: TaskStatus.DONE,
};

/** The bucket a status belongs to; an unknown (or legacy `open`) one reads as New. */
export function statusFamily(status?: string | null): TaskStatusFamily {
  return STATUS_FAMILY[status ?? ''] ?? TaskStatus.TO_DO;
}

/** Still to do: not in the Done bucket (Done / Failed / Canceled) and not archived. */
export function isOpenTask(task: Pick<Task, 'status' | 'archived_at'>): boolean {
  return statusFamily(task.status) !== TaskStatus.DONE && !isTaskArchived(task);
}

/** Who owns a task, as stored: a group task's group, else its assignee (their email, else their hub
 *  user id). Null when nobody does. To show a person, name them with `useTaskPeople`. */
export function taskOwner(task: Pick<Task, 'kind' | 'group_name' | 'assignee' | 'assignee_id'>): string | null {
  return (task.kind === TaskKind.GROUP && task.group_name) || task.assignee || task.assignee_id || null;
}

/** Newest first — by when the task was created. */
export function byNewestTask(a: Pick<Task, 'created_date'>, b: Pick<Task, 'created_date'>): number {
  return new Date(b.created_date ?? 0).getTime() - new Date(a.created_date ?? 0).getTime();
}

/** Every status a person picks on a task, in order. Each control shows the ones that fit it: My tasks all of
 *  them, a task's own status control without Canceled, and Waiting for reply only when someone else asked. */
export const PICKABLE_STATUSES = [
  TaskStatus.TO_DO,
  TaskStatus.IN_PROGRESS,
  TaskStatus.WAITING_REPLY,
  TaskStatus.DONE,
  TaskStatus.CANCELED,
] as const;

/** The bucket statuses — what a person sets by hand. */
export const STATUS_FAMILIES: readonly TaskStatusFamily[] = [TaskStatus.TO_DO, TaskStatus.IN_PROGRESS, TaskStatus.DONE];

/** Every stored status, in lifecycle order — what a filter offers. */
export const ALL_TASK_STATUSES: readonly string[] = [
  TaskStatus.TO_DO,
  TaskStatus.SUBMITTED,
  TaskStatus.IN_PROGRESS,
  TaskStatus.WORKING,
  TaskStatus.INPUT_REQUIRED,
  TaskStatus.DONE,
  TaskStatus.FAILED,
  TaskStatus.CANCELED,
];

/** A delegated task: the ledger owns its status (a subagent or an agent is its owner). */
export function isDelegatedTask(task: Pick<Task, 'owner'> | null | undefined): boolean {
  return !!task?.owner;
}

export const TaskType = {
  TASK: 'Task',
  ANALYSIS: 'analysis',
  SKILL_CREATION: 'skill_creation',
  CLASSIFICATION: 'classification',
  MEMORY_CREATION: 'memory_creation',
  RULE_CREATION: 'rule_creation',
  HOOK_CREATION: 'hook_creation',
} as const;

export function isSkillCreationTask(task: Task): boolean {
  return task.task_type === TaskType.SKILL_CREATION;
}

export function isAnalysisTask(task: Task): boolean {
  return task.task_type === TaskType.ANALYSIS;
}

export function isClassificationTask(task: Task): boolean {
  return task.task_type === TaskType.CLASSIFICATION;
}

/** Task types produced by "act according to classification" (phase 2). */
const ACTION_TASK_TYPES: ReadonlySet<string> = new Set([
  TaskType.SKILL_CREATION,
  TaskType.MEMORY_CREATION,
  TaskType.RULE_CREATION,
  TaskType.HOOK_CREATION,
]);

export function isActionTask(task: Task): boolean {
  return ACTION_TASK_TYPES.has(task.task_type ?? '');
}

export interface ClassificationInfo {
  category: string;
  title: string;
  command: string;
}

/** Extract classification result from a completed classification task. */
export function getClassificationInfo(task: Task): ClassificationInfo | null {
  if (task.task_type !== TaskType.CLASSIFICATION) return null;
  const { classification_category: category, classification_title: title, classification_command: command } = task;
  if (typeof category !== 'string' || typeof title !== 'string' || typeof command !== 'string') return null;
  return { category, title, command };
}

/** Get the analysis report machine path from a task, or null. The fields are
 *  only ever written by analysis-producing flows (analysis tasks and the
 *  Analyze Status wizard), so no task_type gate. */
export function getAnalysisPath(task: Task): string | null {
  return task.analysis_path ?? null;
}

/** Get the analysis JSON machine path from a task, or null. */
export function getAnalysisJsonPath(task: Task): string | null {
  return task.analysis_json_path ?? null;
}

/** True when an Analyze Status run left its stamps on a (non-analysis) task —
 *  a process to watch plus a report to open. Lights the AnalysisProgressRow. */
export function hasStatusAnalysis(task: Task): boolean {
  return !!task.process_id && (!!task.analysis_path || !!task.analysis_json_path);
}

export interface ArtifactInfo {
  path: string;
  label: string;
  /** When set, clicking navigates to the skills tab instead of opening the file. */
  skillDockPath?: string;
}

const SKILL_SCOPE_TO_DOCK: Record<string, SkillsScope> = {
  user: SkillsScope.User,
  project: SkillsScope.Project,
  system: SkillsScope.System,
};

/** Get artifact paths from a task. */
export function getArtifactPaths(task: Task): ArtifactInfo[] {
  const artifacts: ArtifactInfo[] = [];

  const skillPath = task.skill_path;
  const analysisPath = task.analysis_path;
  const analysisJsonPath = task.analysis_json_path;
  const outputDir = task.output_dir;
  const skillName = task.skill_name;
  const folderName = task.folder_name;
  const skillScope = task.skill_scope;

  // folder_name is the kebab-case name used for file paths; skill_name is the display name
  const effectiveFolder = typeof folderName === 'string' && folderName ? folderName : skillName;

  // Build the skills-tab dock path from scope + folder name
  const dockPrefix = SKILL_SCOPE_TO_DOCK[typeof skillScope === 'string' ? skillScope : ''] ?? SkillsScope.User;
  const skillDockPath =
    typeof effectiveFolder === 'string' && effectiveFolder ? `${dockPrefix}/${effectiveFolder}` : undefined;

  // SKILL.md -- explicit path or derived from output_dir + folder_name
  if (typeof skillPath === 'string') {
    artifacts.push({ path: skillPath, label: t`SKILL.md`, skillDockPath });
  } else if (typeof outputDir === 'string' && typeof effectiveFolder === 'string' && effectiveFolder) {
    const normalized = outputDir.replace(/\\/g, '/');
    artifacts.push({ path: `${normalized}/${effectiveFolder}/SKILL.md`, label: t`SKILL.md`, skillDockPath });
  }

  // analysis report (analysis.html) — in references subfolder
  if (typeof analysisPath === 'string') {
    artifacts.push({ path: analysisPath, label: analysisPath.split('/').pop() || 'analysis' });
  } else if (typeof outputDir === 'string') {
    const normalized = outputDir.replace(/\\/g, '/');
    artifacts.push({ path: `${normalized}/analysis.html`, label: t`analysis.html` });
  }

  // analysis.json — in references subfolder
  if (typeof analysisJsonPath === 'string') {
    artifacts.push({ path: analysisJsonPath, label: t`analysis.json` });
  } else if (typeof outputDir === 'string') {
    const normalized = outputDir.replace(/\\/g, '/');
    artifacts.push({ path: `${normalized}/analysis.json`, label: t`analysis.json` });
  }

  // classification.json for classification tasks
  const classificationPath = task.classification_path;
  if (typeof classificationPath === 'string') {
    artifacts.push({ path: classificationPath, label: t`classification.json` });
  } else if (task.task_type === TaskType.CLASSIFICATION && typeof outputDir === 'string') {
    const normalized = outputDir.replace(/\\/g, '/');
    artifacts.push({ path: `${normalized}/classification.json`, label: t`classification.json` });
  }

  // Generic artifacts from task.artifacts array
  const taskArtifacts = task.artifacts;
  if (Array.isArray(taskArtifacts)) {
    for (const artifact of taskArtifacts) {
      if (typeof artifact === 'string') {
        // Simple string path
        const filename = artifact.split('/').pop() || artifact;
        artifacts.push({ path: artifact, label: filename });
      } else if (artifact && typeof artifact === 'object') {
        // Object with path and optional label
        const path = artifact.path;
        const label = artifact.label || artifact.name || path?.split('/').pop() || 'file';
        if (typeof path === 'string') {
          artifacts.push({ path, label });
        }
      }
    }
  }

  return artifacts;
}

/** Open an analysis report in its type-appropriate viewer (reports are .html). */
export function openAnalysisReport(analysisPath: string, navigation: NavigationActions): void {
  const computeNodeTypeId = dataContext.computeNode?.typeId;
  const path = computeNodeTypeId ? VFSPath.fromMachinePath(analysisPath, computeNodeTypeId).absVfsPath : analysisPath;
  navigation.openFile(path);
}

/** Open any file artifact in its type-appropriate viewer. */
export function openArtifact(artifactPath: string, navigation: NavigationActions): void {
  openAnalysisReport(artifactPath, navigation); // Reuse the same logic
}

/** Return Tailwind classes for a task status badge. */
export function getStatusBadgeClass(status: string): string {
  switch (status) {
    case TaskStatus.DONE:
      return 'bg-green-100 text-green-800';
    case TaskStatus.IN_PROGRESS:
      return 'bg-blue-100 text-blue-800';
    default:
      return 'bg-gray-100 text-gray-800';
  }
}

/**
 * Get a displayable type label from the task.
 * Checks active_form, task_type_label, or task_type field.
 */
export function getTaskTypeLabel(task: Task): string | null {
  if (task.active_form) return task.active_form;
  if (task.task_type_label) return task.task_type_label;
  if (task.task_type && task.task_type !== TaskType.TASK && task.task_type !== 'task') {
    return task.task_type
      .split('_')
      .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
      .join(' ');
  }
  return null;
}
