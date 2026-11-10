/**
 * FsRecordRef — lightweight reference to a filesystem record.
 * Used for parent/child/origin relationships between records.
 */
export interface FsRecordRef {
  id: string;
  type: string;
  record_path?: string;
}
