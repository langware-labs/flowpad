import { APIEntity, registerEntity } from '../APIEntity';
import { dataContext } from '../FlowSync/context';
import { FSRef } from '../fs/FSRef';
import { DockPointerData } from '../models/DockPointer';
import { TypeId } from '../models/TypeId';

/**
 * DynamicWorkflow entity — an authored dynamic-workflow script asset (the
 * Workflow-tool JS definition), like a SubAgent or a Skill. Creatable/editable;
 * running it spawns a worker that executes the script and produces a
 * WorkflowRun. Mirrors a backend `Entity` of the same type — a cache, never the
 * origin (slick P3).
 */
@registerEntity
export class DynamicWorkflow extends APIEntity<DynamicWorkflow> {
  static type: string = 'dynamic_workflow';

  description: string = '';
  asset_ref?: string;

  constructor(entity: Partial<DynamicWorkflow> = {}) {
    super(entity);
    this.description = entity.description ?? '';
    this.asset_ref = entity.asset_ref;
  }

  override get dockPointer(): DockPointerData {
    return this.assetEditorPointer() ?? this.defaultDockPointer;
  }

  override get editorDockPointer(): DockPointerData {
    return this.assetEditorPointer() ?? super.editorDockPointer;
  }


  /** Create a new dynamic workflow under the given project (or user-home).
   *  The backend materializes the starter `.js` script at its asset_ref. */
  static async createInProject(
    project: { typeId?: TypeId } | null,
    name: string,
    destination?: import('../fs/FSRef').FSRefJson,
  ): Promise<DynamicWorkflow> {
    const scopeIds = project?.typeId ? [project.typeId] : [];
    return new DynamicWorkflow({ name: name.trim() }).save(scopeIds, destination);
  }

  /** FsRef for the .js script. Resolves compute node from dataContext. */
  get doc(): FSRef | null {
    const typeId = dataContext.computeNodeTypeId;
    if (!typeId || !this.asset_ref) return null;
    return new FSRef(this.asset_ref, typeId);
  }

  /** What a worker is told to run this workflow. The run is a WorkflowRun once its journal lands on disk. */
  get runPrompt(): string {
    const where = this.asset_ref ? `the workflow script at ${this.asset_ref}` : `the workflow "${this.name}"`;
    return `Run ${where} using the Workflow tool (pass it via scriptPath if a path is given).`;
  }
}
