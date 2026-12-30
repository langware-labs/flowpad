import type { FileChoice } from '@sdk';

/**
 * Navigation error types for dock-based URL routing
 */
export enum NavigationErrorType {
  UNKNOWN_VIEW = 'UNKNOWN_VIEW',
  /** A pointer reached a parser in a form that parser cannot own — e.g. a
   *  project pointer still carrying its workspace host segments. */
  INVALID_POINTER = 'INVALID_POINTER',
}

/**
 * Navigation error class for structured error handling
 */
export class NavigationError extends Error {
  constructor(
    public readonly type: NavigationErrorType,
    message: string,
  ) {
    super(message);
    this.name = 'NavigationError';
  }
}

/** A clicked file name that several files have. Not a failure: whoever ran the click asks which. */
export class SeveralFiles extends Error {
  constructor(readonly files: FileChoice[]) {
    super('Several files have this name');
    this.name = 'SeveralFiles';
  }
}
