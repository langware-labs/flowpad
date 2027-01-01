/**
 * AgenticProcess Module
 *
 * Provides client-side support for managing AgenticProcess entities.
 * AgenticProcess is an APIEntity subclass that receives entity notifications
 * from the backend via WebSocket.
 */

// Shared types (canonical source - breaks circular dependency)
export {
  WorkerStatus,
  WorkerMode,
  WorkerModelTier,
  NATIVE_MODEL,
  parseUIUri,
  getWorkerMode,
  ExecutionMode,
  supportedExecutionModes,
} from './agentic-types';
export {
  SessionStatus,
  statusFamily,
  forStatus,
  isInterrupted,
  isTurnError,
  isSessionError,
  isWorking,
  needsYou,
  isEnded,
  workerUp,
  hasWorker,
  isStartable,
  acceptsPrompt,
  errorReason,
} from './session-status';
export type { SessionStatusFamily, StatusCarrier } from './session-status';
export type { ParsedUIUri, ProcessIconKey, UIComponentPayload, StatusBearingProcess, WorkerType } from './agentic-types';
export { processIconTag } from './agentic-types';
export { releaseWhenWatched } from './watch-lease';
export { WORKER_STATUS_LABEL, sessionStatusLabel, workerStatusText } from './status-labels';
export type { StatusFlags } from './status-labels';

export { AgenticProcess, AgenticProcessEventName } from './agentic-process';
export type { SessionRecap, SessionRecapSuggestion, SessionBrowserTab, SessionBrowserTabs, SpawnedSubagentState } from './agentic-process';
export type {
  AgenticProcessReportEventResult,
  DisplayContextState,
  IAgenticProcess,
  LaunchFailureValue,
  MarkdownDoc,
  ProcessState,
  SessionNameState,
  SpawnResult,
} from './agentic-process';
export type { AgentHookData, ProcessHookCallback } from './process-hooks';
export { ProcessCounters, parseStatusReport } from './process-status-report';
export type { ProcessStatusReport, ProcessCountersData, FocusedAsset } from './process-status-report';
export { ProcessKind, ProcessType, SessionRelation } from './process-types';
export type { AssetScanIssue, AssetScanResult, AssetDescriptor, AssetSource, AssetUsage, AssetUsageKind, ProcessAssetUsage, ProcessAssetInventory } from './asset-descriptor';
export {
  ASSET_SOURCE_LABEL,
  READONLY_ASSET_SOURCES,
  WRITABLE_ASSET_SOURCES,
  assetDescriptorHasUsage,
  assetSourceLabel,
  isReadOnlySource,
} from './asset-descriptor';

export { serializeAgenticContext } from './agentic-context';
export type { AgenticContext, PermissionMode, IAgenticProcessOptions, ISpawnWorkerOptions } from './agentic-context';
export {
  launchWizard,
  setWizardLauncher,
  awaitWizardResult,
  completeWizard,
  normalizeWizardResult,
  buildWizardPrompt,
} from './wizard';
export type {
  WizardData,
  WizardLaunchContext,
  WizardLaunchRequest,
  WizardLauncher,
  WizardProcessResult,
  WizardStatus,
} from './wizard';

// Which surface launches processes from this runtime — the app sets 'app' at boot.
export { setLaunchSurface, launchSurfaceField, type LaunchSurface } from './launch-surface';
export { startWorker, startedWorker } from './start-worker';
export type { NeedsProject, ProjectChoice, WorkerStart, WorkerStarted } from './start-worker';
export { lastChatQuery, mostRecentProcess, recencyOf, toMs } from './last-chat';
