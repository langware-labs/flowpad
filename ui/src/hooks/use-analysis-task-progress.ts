import { useEffect, useState } from 'react';
import { AgenticProcess, hasWorker, isSessionError, isTurnOver, releaseWhenWatched, type Task } from '@sdk';
import { useProcessState } from './use-process-state';
import { useProcessProgressInfo } from './use-process-progress-info';
import { hasStatusAnalysis, isActionTask, statusFamily, TaskType } from '@src/components/task-bar/task-utils';

interface AnalysisTaskProgress {
  isRunning: boolean;
  isComplete: boolean;
  isError: boolean;
  statusMessage: string | null;
  activityLabel: string | null;
  elapsedTime: string | null;
  analysisPath: string | null;
}

/**
 * Hook that tracks the progress of an analysis task by reconnecting
 * to its underlying AgenticProcess.
 */
export function useAnalysisTaskProgress(task: Task | null): AnalysisTaskProgress {
  const [process, setProcess] = useState<AgenticProcess | null>(null);

  const processId =
    task &&
    (task.task_type === TaskType.ANALYSIS ||
      task.task_type === TaskType.CLASSIFICATION ||
      isActionTask(task) ||
      // Analyze Status wizard runs stamp process_id + analysis paths on
      // ordinary tasks — watch those too.
      hasStatusAnalysis(task))
      ? (task.process_id ?? undefined)
      : undefined;
  const analysisPath = task?.analysis_path ?? null;

  // Reconnect to the AgenticProcess when processId changes.
  // Watch the process for WebSocket state updates so we detect completion.
  useEffect(() => {
    if (!processId) {
      setProcess(null);
      return;
    }

    let cancelled = false;
    // The promise is held, not the resolved release: an unmount before the `/watch` POST
    // returns still gives the count back.
    let watching: Promise<() => Promise<void>> | null = null;
    const attach = async () => {
      try {
        const p = await AgenticProcess.getByIdWithHistory(processId);
        if (!cancelled && p) {
          setProcess(p);
          // Subscribe to WebSocket updates so state changes (e.g. complete) are received
          watching = p.watch();
          await watching;
        }
      } catch (error) {
        console.error('[useAnalysisTaskProgress] Failed to attach to process:', error);
      }
    };
    void attach();

    return () => {
      cancelled = true;
      releaseWhenWatched(watching);
    };
  }, [processId]);

  const processState = useProcessState(process);
  const taskStatus = task?.status;

  const taskIsDone = statusFamily(taskStatus) === 'done';
  const taskIsRunning = statusFamily(taskStatus) === 'in_progress';

  const processRunning = hasWorker({ status: processState.status, pty_mode: false });
  const processComplete = isTurnOver(processState.status) && !isSessionError(processState.status);
  const processError = isSessionError(processState.status);

  const isRunning = taskIsDone ? false : processId ? processRunning : taskIsRunning;
  const isComplete = taskIsDone || processComplete;
  const isError = !taskIsDone && processError;

  const { statusMessage, activityLabel, elapsedTime } = useProcessProgressInfo(process, isRunning);

  return {
    isRunning,
    isComplete,
    isError,
    statusMessage,
    activityLabel,
    elapsedTime,
    analysisPath,
  };
}
