import { APIEntity, registerEntity, dataManager } from '../APIEntity';
import { EntityMerge } from '../IEntity';
import { ActionInfo } from '../models';
import { JobExecutionStatus, JobRunnerType } from './jobs_enum';
import { IJobExecution } from './job_execution-types';
export type * from './job_execution-types';

// `implements IJobExecution` only checks the class; it contributes no members, so every
// field declared solely on IJobExecution read as "does not exist". deepAssign populates
// them from the wire — this merge makes them part of the class type.
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface JobExecution extends EntityMerge<IJobExecution> {}

@registerEntity
export class JobExecution extends APIEntity<JobExecution> implements IJobExecution {
  job_id: string;
  status: JobExecutionStatus;
  started_at?: Date | null;
  completed_at?: Date | null;
  duration_seconds?: number | null;
  exit_code?: string | null;
  error_message?: string | null;
  job_execution_provider_id?: string | null;
  job_provider_type?: JobRunnerType | null;
  params?: Record<string, any> | null;
  external_function_id?: string;
  static type: string = 'job_execution';

  constructor(entity: Partial<IJobExecution> = {}) {
    super(entity);
    this.job_id = entity.job_id || '';
    if (entity.status && typeof entity.status === 'string') {
      this.status = (Object.values(JobExecutionStatus) as string[]).includes(entity.status)
        ? entity.status
        : JobExecutionStatus.UNKNOWN;
    } else {
      this.status = entity.status || JobExecutionStatus.NEW;
    }
    this.started_at = entity.started_at ? new Date(entity.started_at) : null;
    this.completed_at = entity.completed_at ? new Date(entity.completed_at) : null;
    this.duration_seconds = entity.duration_seconds ?? null;
    this.exit_code = entity.exit_code ?? null;
    this.error_message = entity.error_message ?? null;
    this.returned_value = entity.returned_value;
    this.job_execution_provider_id = entity.job_execution_provider_id ?? null;
    this.params = entity.params ?? null;
  }

  get isRunning(): boolean {
    return this.status === JobExecutionStatus.RUNNING;
  }

  get isCompleted(): boolean {
    return (
      this.status === JobExecutionStatus.COMPLETED ||
      this.status === JobExecutionStatus.ERROR ||
      this.status === JobExecutionStatus.TIMEOUT ||
      this.status === JobExecutionStatus.CANCELED ||
      this.status === JobExecutionStatus.TERMINATED
    );
  }

  async stop(): Promise<JobExecution> {
    try {
      const response = await this.post<APIEntity<JobExecution>>('stop', {});
      console.log('stoped job', response);
      return new JobExecution(response);
    } catch (e: any) {
      console.error('Failed to stop job: ', e);
      throw e;
    }
  }

  async execute(): Promise<JobExecution> {
    try {
      const response = await this.post<APIEntity<JobExecution>>('execute', {});
      console.log('executed job', response);
      // Convert APIEntity<JobExecution> to JobExecution instance
      return new JobExecution(response);
    } catch (e: any) {
      console.error('Failed to execute job: ', e);
      throw e;
    }
  }

  async getStatus(): Promise<JobExecutionStatus> {
    const response = await this.get<JobExecutionStatus>('get_status');
    console.log('status job', response);
    return response;
  }

  async getLogs(): Promise<string> {
    const response = await this.get<string>('get_logs');
    console.log('logs job', response);
    return response;
  }
}

//   // Static methods for job management
//   static async execute_job(name: string, params: any): Promise<Job> {
//     const actionInfo = new ActionInfo('execute_job');
//     actionInfo.method = 'POST';
//     actionInfo.bodyParameters = { name, params };

//     const response = await dataManager.callAction(actionInfo);
//     return new Job(response);
//   }

//   // Instance methods for job control
//   async start(): Promise<Job> {
//     const actionInfo = new ActionInfo('job_start');
//     actionInfo.method = 'PUT';
//     actionInfo.actionUrl = `/api/graph/job/${this.id}/start`;

//     const response = await dataManager.callAction(actionInfo);
//     return new Job(response as Partial<Job>);
//   }

//   async download() {
//     try {
//       const actionInfo = new ActionInfo('stop', 'job_execution', this.id, 'PUT', true, false, null, 'blob');
//       const response = await dataManager.callAction<void, Blob>(actionInfo);
//       console.log('stoped job', response);
//       return response;
//     } catch (e: any) {
//       console.error('Failed to stop job: ', e);
//       throw e;
//     }
//   }

//   async stop(): Promise<Job> {
//     const actionInfo = new ActionInfo('job_stop');
//     actionInfo.method = 'PUT';
//     actionInfo.actionUrl = `/api/graph/job/${this.id}/stop`;

//     const response = await dataManager.callAction(actionInfo);
//     return new Job(response as Partial<Job>);
//   }

//   async getLogs(): Promise<string> {
//     const actionInfo = new ActionInfo('job_logs');
//     actionInfo.method = 'GET';
//     actionInfo.actionUrl = `/api/graph/job/${this.id}/logs`;

//     const response = await dataManager.callAction(actionInfo);
//     return (response as any).logs || '';
//   }

//   async delete(): Promise<void> {
//     await dataManager.delete(this.typeId);
//   }

//   // Helper methods
//   get displayName(): string {
//     return this.execution_title || this.job_type || `Job ${this.id}`;
//   }

//   get isRunning(): boolean {
//     return this.status === JobExecutionStatus.RUNNING;
//   }

//   get isCompleted(): boolean {
//     return (
//       this.status === JobExecutionStatus.COMPLETED ||
//       this.status === JobExecutionStatus.ERROR ||
//       this.status === JobExecutionStatus.TIMEOUT ||
//       this.status === JobExecutionStatus.CANCELED ||
//       this.status === JobExecutionStatus.TERMINATED
//     );
//   }

//   get progressPercentage(): number {
//     return this.progress?.progress || 0;
//   }
// }
