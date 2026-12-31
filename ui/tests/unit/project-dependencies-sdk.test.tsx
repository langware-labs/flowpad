/**
 * TS SDK contract for the project dependency actions (`flow.json`).
 *
 * Each verb posts its action with the documented body, and the ones that change
 * what resolves ADOPT the response's context fields (`include_dirs`,
 * `context_roots`, `context_dir_infos`) rather than guessing locally — the
 * server canonicalizes paths, so a local guess can diverge.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  dataManager,
  DEPENDENCIES_CHANGED_TAG,
  onDependencyLoaded,
  onProjectDependenciesChanged,
  Project,
  type DependencyState,
} from '@sdk';
import { EventBus } from '@sdk/tags/EventBus';
import { settle } from './watch_test_utils';

let seq = 0;
function makeProject(dirs: string[] = []): Project {
  // A fresh id each time: the SDK registers every constructed entity by id.
  seq += 1;
  return new Project({
    id: `00000000-0000-4000-8000-${String(seq).padStart(12, '0')}`,
    type: 'project',
    name: 'deps-proj',
    include_dirs: dirs,
  } as Partial<Project>);
}

const STATE: DependencyState = {
  name: 'notes',
  source: 'file:/users/alice/notes',
  required: true,
  path: '.',
  state: 'ready',
  local_path: '/users/alice/notes',
  reason: null,
  via: null,
  dismissed: false,
};

const CONTEXT = {
  include_dirs: ['/users/alice/notes'],
  context_roots: ['/w/deps-proj', '/users/alice/notes'],
  context_dir_infos: [
    {
      path: '/users/alice/notes',
      origin_kind: 'local',
      typeid: 'folder-1',
      dependency: 'notes',
      required: true,
      via: '',
    },
  ],
};

type Call = {
  name?: string;
  method?: string;
  bodyParameters?: Record<string, unknown>;
  queryParameters?: Record<string, unknown>;
};
const callOf = (spy: { mock: { calls: unknown[][] } }, i = 0) => spy.mock.calls[i][0] as Call;

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Project.dependencies', () => {
  it('GETs dependencies and returns the states with the warnings', async () => {
    const project = makeProject();
    const missing = { ...STATE, name: 'docs', state: 'missing' as const, local_path: null, reason: 'not cloned' };
    const spy = vi
      .spyOn(dataManager, 'callAction')
      .mockResolvedValue({ dependencies: [STATE, missing], warnings: [missing], resolving: true });

    const result = await project.dependencies();

    expect(result).toEqual({ dependencies: [STATE, missing], warnings: [missing], resolving: true });
    expect(callOf(spy).name).toBe('dependencies');
    expect(callOf(spy).method).toBe('GET');
  });

  it('reads an empty answer as no dependencies', async () => {
    vi.spyOn(dataManager, 'callAction').mockResolvedValue(undefined);
    await expect(makeProject().dependencies()).resolves.toEqual({ dependencies: [], warnings: [], resolving: false });
  });
});

describe('Project.addDependency', () => {
  it('posts the source with its options and adopts the server-computed context', async () => {
    const project = makeProject();
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ dependency: STATE, ...CONTEXT });

    const state = await project.addDependency('/Users/Alice/Notes/', { optional: true, name: 'notes' });

    expect(state).toEqual(STATE);
    expect(callOf(spy).name).toBe('add-dependency');
    expect(callOf(spy).bodyParameters).toEqual({ source: '/Users/Alice/Notes/', optional: true, name: 'notes' });
    expect(project.include_dirs).toEqual(CONTEXT.include_dirs);
    expect(project.context_roots).toEqual(CONTEXT.context_roots);
    expect(project.context_dir_infos).toEqual(CONTEXT.context_dir_infos);
  });

  it('sends only the source when no options are given', async () => {
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ dependency: STATE, ...CONTEXT });
    await makeProject().addDependency('hub:00000000-0000-4000-8000-0000000000aa');
    expect(callOf(spy).bodyParameters).toEqual({ source: 'hub:00000000-0000-4000-8000-0000000000aa' });
  });

  it('rejects when the backend refuses the source', async () => {
    vi.spyOn(dataManager, 'callAction').mockRejectedValue(new Error('not a dependency source: ftp://x'));
    await expect(makeProject().addDependency('ftp://x')).rejects.toThrow('not a dependency source');
  });
});

describe('a package added in the background', () => {
  it('is announced once, when its resolve ended, without asking in between', async () => {
    const project = makeProject();
    const loaded = vi.fn();
    const off = onDependencyLoaded(loaded);
    let resolving = true;
    const spy = vi.spyOn(dataManager, 'callAction').mockImplementation(((action: Call) =>
      Promise.resolve(
        action.name === 'add-dependency' ? { dependency: STATE } : { dependencies: [STATE], warnings: [], resolving },
      )) as never);

    await project.addDependency('/x');
    await settle();
    expect(spy).toHaveBeenCalledTimes(2);
    expect(callOf(spy, 1)).toMatchObject({ name: 'dependencies', queryParameters: { now: '1' } });
    expect(loaded).not.toHaveBeenCalled();

    resolving = false;
    EventBus.emit(DEPENDENCIES_CHANGED_TAG, `project:${project.id}`, {});
    EventBus.emit(DEPENDENCIES_CHANGED_TAG, `project:${project.id}`, {});
    await settle();
    expect(loaded.mock.calls).toEqual([[STATE, project.id]]);
    off();
  });
});

describe('Project.removeDependency', () => {
  it('posts the name and adopts the response instead of filtering locally', async () => {
    const project = makeProject(['/a', '/b']);
    const spy = vi
      .spyOn(dataManager, 'callAction')
      .mockResolvedValue({
        dependencies: [],
        include_dirs: ['/b'],
        context_roots: ['/w', '/b'],
        context_dir_infos: [],
      });

    const states = await project.removeDependency('a');

    expect(states).toEqual([]);
    expect(callOf(spy).name).toBe('remove-dependency');
    expect(callOf(spy).bodyParameters).toEqual({ name: 'a' });
    expect(project.include_dirs).toEqual(['/b']);
  });

  it('keeps the local list untouched when the response carries no context', async () => {
    const project = makeProject(['/existing']);
    vi.spyOn(dataManager, 'callAction').mockResolvedValue(undefined);
    await project.removeDependency('x');
    expect(project.include_dirs).toEqual(['/existing']);
  });
});

describe('Project.resolveDependencies', () => {
  it('posts resolve-dependencies, with update only when asked', async () => {
    const project = makeProject();
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ dependencies: [STATE], ...CONTEXT });

    await expect(project.resolveDependencies()).resolves.toEqual([STATE]);
    await project.resolveDependencies({ update: true });

    expect(callOf(spy, 0).name).toBe('resolve-dependencies');
    expect(callOf(spy, 0).bodyParameters).toEqual({});
    expect(callOf(spy, 1).bodyParameters).toEqual({ update: true });
    expect(project.include_dirs).toEqual(CONTEXT.include_dirs);
  });
});

describe('Project.installDependency', () => {
  it('posts the name and adopts the context', async () => {
    const project = makeProject();
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ dependency: STATE, ...CONTEXT });

    await expect(project.installDependency('notes')).resolves.toEqual(STATE);

    expect(callOf(spy).name).toBe('install-dependency');
    expect(callOf(spy).bodyParameters).toEqual({ name: 'notes' });
    expect(project.include_dirs).toEqual(CONTEXT.include_dirs);
  });
});

describe('Project.dismissDependencyWarning', () => {
  it('posts the name', async () => {
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ dismissed: 'docs' });
    await makeProject().dismissDependencyWarning('docs');
    expect(callOf(spy).name).toBe('dismiss-dependency-warning');
    expect(callOf(spy).bodyParameters).toEqual({ name: 'docs' });
  });
});

describe('Project.adoptHelpdeskFromGit', () => {
  it('posts url, branch and optional — no scope', async () => {
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ outcome: 'adopted' });
    await makeProject().adoptHelpdeskFromGit('https://github.com/acme/desk', 'main', true);
    expect(callOf(spy).name).toBe('adopt-helpdesk-from-git');
    expect(callOf(spy).bodyParameters).toEqual({ url: 'https://github.com/acme/desk', branch: 'main', optional: true });
  });
});

describe('onProjectDependenciesChanged', () => {
  it('fires for every dependency verb on that project, failures included, and not for others', async () => {
    const project = makeProject();
    const listener = vi.fn();
    const elsewhere = vi.fn();
    const off = onProjectDependenciesChanged(project.id, listener);
    const offElsewhere = onProjectDependenciesChanged('00000000-0000-4000-8000-00000000ffff', elsewhere);
    const spy = vi
      .spyOn(dataManager, 'callAction')
      .mockResolvedValue({ dependency: STATE, dependencies: [], ...CONTEXT });

    await project.addDependency('/x');
    await project.removeDependency('x');
    await project.installDependency('x');
    await project.resolveDependencies();
    await project.dismissDependencyWarning('x');
    await project.adoptHelpdeskFromGit('https://github.com/acme/desk');
    expect(listener).toHaveBeenCalledTimes(6);

    spy.mockRejectedValue(new Error('refused'));
    await expect(project.addDependency('ftp://x')).rejects.toThrow('refused');
    expect(listener).toHaveBeenCalledTimes(7);

    // Reading is not a change.
    spy.mockResolvedValue({ dependencies: [], warnings: [], resolving: false });
    await project.dependencies();
    expect(listener).toHaveBeenCalledTimes(7);
    expect(elsewhere).not.toHaveBeenCalled();

    off();
    offElsewhere();
    await project.removeDependency('x');
    expect(listener).toHaveBeenCalledTimes(7);
  });
});

describe('Project Load lifecycle', () => {
  const projectId = '77777777-7777-4777-8777-777777777777';
  const outcome = { state: 'setup_required', detail: 'Tools required', run: null, project_id: projectId, asset: null };
  it('invokes Load without granting setup approval by default', async () => {
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue(outcome);
    expect(await Project.load(projectId)).toEqual(outcome);
    expect(callOf(spy).name).toBe('load');
    expect(callOf(spy).bodyParameters).toEqual({ approved: false });
  });
  it('reads progress without starting work', async () => {
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue(outcome);
    expect(await Project.loadState(projectId)).toEqual(outcome);
    expect(callOf(spy).name).toBe('load-state');
    expect(callOf(spy).method).toBe('GET');
    expect(callOf(spy).bodyParameters).toEqual({});
  });
});

describe('asset-scoped source dependencies', () => {
  const asset = 'agent-77777777-7777-4777-8777-777777777777';
  const source = 'data_source-88888888-8888-4888-8888-888888888888';
  it('reads candidates and previews without changing project context or announcing a mutation', async () => {
    const project = makeProject(['/existing']);
    const listener = vi.fn();
    const off = onProjectDependenciesChanged(project.id, listener);
    const spy = vi.spyOn(dataManager, 'callAction')
      .mockResolvedValueOnce({ source_typeids: [source] })
      .mockResolvedValueOnce({ dependencies: [STATE], warnings: [] });
    expect(await project.dependencyCandidates(asset)).toEqual([source]);
    expect(await project.previewDependencies(asset, [source])).toEqual({ dependencies: [STATE], warnings: [] });
    expect(callOf(spy, 0)).toMatchObject({ name: 'dependency-candidates', method: 'GET' });
    expect(callOf(spy, 1).bodyParameters).toEqual({ asset, sources: [source] });
    expect(project.include_dirs).toEqual(['/existing']);
    expect(listener).not.toHaveBeenCalled();
    off();
  });
  it('removes the direct declaration in the requested asset and adopts full project context', async () => {
    const project = makeProject();
    const spy = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ dependencies: [], ...CONTEXT });
    await project.removeDependency('personal', { asset });
    expect(callOf(spy).bodyParameters).toEqual({ name: 'personal', asset });
    expect(project.include_dirs).toEqual(CONTEXT.include_dirs);
  });
});
