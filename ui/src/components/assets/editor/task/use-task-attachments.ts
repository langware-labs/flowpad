import { t } from '@lingui/core/macro';
import {
  dataContext,
  Folder,
  fsManager,
  gitOriginCloneUrl,
  launchWizard,
  Project,
  Task,
  TypeId,
  VFSPath,
  type GitOrigin,
} from '@sdk';
import { resolveLocalGitRoot } from '@src/utils/gitUtils';
import { type Attachment, attachmentKey, looksLikeFolder, makeAttachmentEntry, normalizeAttachments } from './task-attachments-utils';
import { TASK_ATTACHMENTS_DIR, uploadFilesToTask } from './task-attachment-upload';
import { useEntity } from '@sdk/react/hooks';
import { hasBrowseableDrag, hasExternalFilesDrag, readBrowseableDrag } from '@src/components/browseable-tree/drag';
import { isFsDragItem } from '@src/components/browseable-tree/adapters/fsFolderRoot';
import { openArtifact } from '@src/components/task-bar/task-utils';
import { errorMessage } from '@src/lib/error-message';
import { useProjectDependencies } from '@src/hooks/use-project-dependencies';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { useCallback, useEffect, useMemo, useState } from 'react';

/**
 * Local, per-machine record of which git folders this user has installed for a
 * task (keyed by task id → set of attachment KEYS — the machine-independent
 * `attachmentKey`, never the sender's path). Lives in localStorage, NOT in the
 * task's shared `artifacts` — install is a per-recipient action, so it must
 * never ride to other people who receive the task.
 */
const gitInstalledKey = (taskId: string) => `flowpad.task.gitInstalled.${taskId}`;

function readInstalledGitPaths(taskId: string): ReadonlySet<string> {
  try {
    const raw = localStorage.getItem(gitInstalledKey(taskId));
    const arr = raw ? (JSON.parse(raw) as unknown) : null;
    return new Set(Array.isArray(arr) ? arr.filter((x): x is string => typeof x === 'string') : []);
  } catch {
    return new Set();
  }
}

function writeInstalledGitPaths(taskId: string, paths: ReadonlySet<string>): void {
  try {
    localStorage.setItem(gitInstalledKey(taskId), JSON.stringify([...paths]));
  } catch {
    // Storage unavailable / quota — the in-memory set still holds for this load.
  }
}

function notifyAttachFailed(name: string, e: unknown) {
  notify.error({ title: t`Could not attach ${name}`, message: errorMessage(e, 'Copy failed.') });
}

/**
 * The files and folders a task is about, and what can be done with them. Added by drag & drop — in-app tree rows
 * or OS files (desktop app) — or picked in the native dialog. Stored in the existing `artifacts` field
 * (`{path, label, git_origin?}`), so the TaskCard artifacts row renders the same list. A folder inside a git
 * dependency has its repo origin captured at attach time (`git_origin`), so it rides in task.md to the recipient —
 * opening a not-present git folder there launches the git-dependency clone wizard.
 */
export function useTaskAttachments(task: Task, save: (patch: Partial<Task>) => Promise<void> = async () => {}) {
  const { navigation, currentDock } = useDockNavigation();
  const currentDockScope = currentDock?.scopeFilter ?? null;
  const [dragOver, setDragOver] = useState(false);
  // Git folders this user has installed via the wizard (keyed by attachment
  // path), persisted per-machine in localStorage. Mirrors the message chip's
  // per-recipient `installed` flag: the first click always installs (wizard),
  // later clicks open the folder's content.
  const [installedGitPaths, setInstalledGitPaths] = useState<ReadonlySet<string>>(() => readInstalledGitPaths(task.id));
  // Re-hydrate when the shown task changes (the component may be reused).
  useEffect(() => setInstalledGitPaths(readInstalledGitPaths(task.id)), [task.id]);

  const attachments = useMemo(() => normalizeAttachments(task.artifacts), [task.artifacts]);

  // Git detection: an attachment that IS (or lives inside) one of the
  // project's git dependencies gets the git sub-icon. User-scope tasks
  // (~/tasks) carry no project_id — fall back to the URL scope's project,
  // which is where the dragged dependency folders live.
  const scopeProjectId = task.project_id || currentDockScope?.activeProjectId || null;
  const { data: project } = useEntity<Project>(scopeProjectId ? new TypeId(Project.type, scopeProjectId) : null);
  const { contextDirInfos } = useProjectDependencies(project ?? null, { fetchStates: false });
  const gitDirs = useMemo(
    () =>
      contextDirInfos
        .filter((i) => i.origin_kind === 'git')
        .map((i) => ({ path: i.path.replace(/\/$/, ''), typeid: i.typeid })),
    [contextDirInfos],
  );
  const gitDirFor = useCallback(
    (path: string) => {
      const p = path.replace(/\/$/, '');
      return gitDirs.find((g) => p === g.path || p.startsWith(g.path + '/')) ?? null;
    },
    [gitDirs],
  );

  // Capture the repo origin for a path that lives in a git dependency, read
  // off the folder's Folder entity (the recipient has neither, so it must ride
  // on the attachment). Null for non-git paths or origins with no clone URL.
  const resolveGitOrigin = useCallback(
    async (path: string): Promise<GitOrigin | undefined> => {
      const dir = gitDirFor(path);
      if (!dir?.typeid) return undefined;
      try {
        const folder = await Folder.getById(new TypeId(dir.typeid).id);
        const origin = folder?.origin as GitOrigin | null | undefined;
        return origin && gitOriginCloneUrl(origin) ? origin : undefined;
      } catch {
        return undefined;
      }
    },
    [gitDirFor],
  );

  // Received tasks carry folder-relative attachment entries
  // (`attachments/<name>` — packed into the task folder by the sender's
  // bundle); resolve them against the task folder for open/git checks.
  const absolutePath = useCallback(
    (path: string) => (path.startsWith('/') ? path : `${(task.asset_ref || '').replace(/\/$/, '')}/${path}`),
    [task.asset_ref],
  );

  // Where an entry that is not stored on the task is on THIS machine; null for a git folder not cloned here.
  const localPath = useCallback(
    async (a: Attachment): Promise<string | null> => {
      if (!a.git_origin) return a.path ? absolutePath(a.path) : null;
      const root = await resolveLocalGitRoot(a.git_origin, gitDirs);
      return root && a.rel ? `${root}/${a.rel}` : root;
    },
    [absolutePath, gitDirs],
  );

  // Open an entry's content: a FOLDER browses via the generic
  // `navigation.openFolder`; a FILE opens in its viewer.
  const openPathContent = useCallback(
    (machinePath: string, asFolder: boolean) => {
      if (asFolder) navigation.openFolder(machinePath);
      else openArtifact(machinePath, navigation);
    },
    [navigation],
  );

  const persist = useCallback(
    (next: Attachment[]) => void save({ artifacts: next as unknown as Task['artifacts'] }),
    [save],
  );

  const addPaths = useCallback(
    async (paths: string[]) => {
      const existingKeys = new Set(attachments.map(attachmentKey));
      const added: Attachment[] = [];
      for (const p of paths) {
        if (!p) continue;
        // Git folder: identity is the origin; a machine-independent offset
        // within its dependency folder replaces the sender's absolute path.
        const git_origin = await resolveGitOrigin(p);
        const entry = makeAttachmentEntry(p, git_origin, git_origin ? (gitDirFor(p)?.path ?? null) : null);
        const key = attachmentKey(entry);
        if (existingKeys.has(key)) continue;
        existingKeys.add(key);
        added.push(entry);
      }
      if (added.length) persist([...attachments, ...added]);
    },
    [attachments, persist, resolveGitOrigin, gitDirFor],
  );

  /**
   * In-app tree drag: the row names its SOURCE entity + relative path, so copy
   * the BYTES into this task's own storage (download → upload, both existing fs
   * calls — no new endpoint). That copy is what makes the file reachable by
   * everyone: an upload on a shared task reflects to the hub automatically, and
   * a member fills their local cache from there on first open. The sender's
   * machine path never travels, because it means nothing on another disk.
   */
  const addFromEntityVfs = useCallback(
    async (sourceTypeId: TypeId, relPaths: string[]) => {
      const existingKeys = new Set(attachments.map(attachmentKey));
      const added: Attachment[] = [];
      for (const rel of relPaths) {
        const name = rel.split('/').pop() || rel;
        if (!name) continue;
        const machinePath = VFSPath.fromTypeId(sourceTypeId, rel).machinePath;

        // A GIT folder is a REFERENCE, never bytes — its content is a whole
        // repo that each machine resolves from its own checkout. Keep the
        // existing git entry shape; copying it would both lose `git_origin`
        // and try to blob-copy a directory.
        const gitOrigin = machinePath ? await resolveGitOrigin(machinePath) : undefined;
        if (gitOrigin) {
          const entry = makeAttachmentEntry(machinePath, gitOrigin, gitDirFor(machinePath)?.path ?? null);
          if (existingKeys.has(attachmentKey(entry))) continue;
          existingKeys.add(attachmentKey(entry));
          added.push(entry);
          continue;
        }
        // A plain DIRECTORY has no bytes to copy either — keep it as a local
        // path reference (opens for this user; does not travel).
        if (looksLikeFolder(name)) {
          if (!machinePath || existingKeys.has(machinePath)) continue;
          existingKeys.add(machinePath);
          added.push({ path: machinePath, label: name });
          continue;
        }

        if (existingKeys.has(`${TASK_ATTACHMENTS_DIR}/${name}`)) continue;
        let file: File;
        try {
          const blob = (await fsManager.download(sourceTypeId, rel, { asBlob: true })) as Blob;
          file = new File([blob], name, { type: blob.type });
        } catch (e) {
          notifyAttachFailed(name, e);
          continue;
        }
        const entries = await uploadFilesToTask(task.typeId, [file], [...attachments, ...added], (f, e) =>
          notifyAttachFailed(f.name, e),
        );
        added.push(...entries);
      }
      if (added.length) persist([...attachments, ...added]);
    },
    [attachments, persist, task.typeId, resolveGitOrigin, gitDirFor],
  );

  /**
   * OS drop (desktop or browser): the drop hands over real ``File`` objects, so
   * the bytes are already in hand — no read step, just the copy onto the task.
   * ``File.path`` is still consulted for git detection, since a dropped git
   * folder must stay a reference like everywhere else.
   */
  const addFromOsFiles = useCallback(
    async (files: File[]) => {
      const existingKeys = new Set(attachments.map(attachmentKey));
      const added: Attachment[] = [];
      const plain: File[] = [];
      for (const file of files) {
        const machinePath = (file as unknown as { path?: string }).path;
        const gitOrigin = machinePath ? await resolveGitOrigin(machinePath) : undefined;
        if (gitOrigin && machinePath) {
          const entry = makeAttachmentEntry(machinePath, gitOrigin, gitDirFor(machinePath)?.path ?? null);
          if (existingKeys.has(attachmentKey(entry))) continue;
          existingKeys.add(attachmentKey(entry));
          added.push(entry);
          continue;
        }
        plain.push(file);
      }
      added.push(
        ...(await uploadFilesToTask(task.typeId, plain, [...attachments, ...added], (f, e) =>
          notifyAttachFailed(f.name, e),
        )),
      );
      if (added.length) persist([...attachments, ...added]);
    },
    [attachments, persist, task.typeId, resolveGitOrigin, gitDirFor],
  );

  const removeEntry = useCallback(
    (key: string) => persist(attachments.filter((a) => attachmentKey(a) !== key)),
    [attachments, persist],
  );

  const pullGitFolder = useCallback(
    (a: Attachment) => {
      const url = a.git_origin ? gitOriginCloneUrl(a.git_origin) : '';
      if (!url) return null;
      return launchWizard('git-dependency', {
        title: t`Pull ${a.label}`,
        payload: {
          projectId: scopeProjectId ?? dataContext.project?.id ?? null,
          optional: false,
          mode: 'existing',
          url,
        },
      });
    },
    [scopeProjectId],
  );

  // Click behavior for a git dependency folder, matching the message chip: the
  // FIRST click launches the git-dependency clone/install wizard (URL
  // derived from the origin the attachment carries). Once installed, later
  // clicks resolve THIS machine's own checkout from the origin and open the
  // exact subfolder — never the sender's path. Every non-git entry opens in
  // place by its local path.
  const openEntry = useCallback(
    async (a: Attachment) => {
      if (a.git_origin) {
        const key = attachmentKey(a);
        if (!installedGitPaths.has(key)) {
          const result = await pullGitFolder(a);
          if (result?.status === 'done') {
            setInstalledGitPaths((prev) => {
              const next = new Set(prev).add(key);
              writeInstalledGitPaths(task.id, next);
              return next;
            });
          }
          return;
        }
        // Installed: resolve this machine's checkout root and open the subfolder.
        const local = await localPath(a);
        if (local) {
          navigation.openFolder(local);
          return;
        }
        // Marked installed but no local checkout found (e.g. removed) → re-pull.
        await pullGitFolder(a);
        return;
      }
      // Bytes stored ON the task: touch the file first so a member's machine
      // fills its cache from the hub (the local download falls back there on a
      // miss), then open the resolved local path.
      if (a.vfs) {
        try {
          // Touch it first so a member's machine fills its cache from the hub,
          // then ask the SERVER where the bytes actually are — only it can
          // resolve an entity's storage root (embedded storage lives under a
          // temp dir), so `local_path` is the one trustworthy answer. Same
          // contract as a message attachment's `local_path`.
          await fsManager.download(task.typeId, a.vfs, { asBlob: true });
          const local = (await fsManager.getInfo(task.typeId, a.vfs))?.local_path;
          if (!local) throw new Error('file not on local disk');
          openPathContent(local, false);
        } catch (e) {
          notify.error({
            title: t`Could not open ${a.label}`,
            message: errorMessage(e, 'File is not available yet.'),
          });
        }
        return;
      }
      // Legacy entry (a bare machine path): open in place on this machine only.
      if (a.path) openPathContent(absolutePath(a.path), looksLikeFolder(a.label));
    },
    [installedGitPaths, absolutePath, localPath, openPathContent, task.id, task.typeId, navigation, pullGitFolder],
  );

  const pickAndAdd = useCallback(
    async (mode: 'file' | 'folder') => {
      const computeNode = dataContext.computeNode;
      if (!computeNode) return;
      const picked = await computeNode.openPathDialog(undefined, mode);
      if (!picked) return;
      // The picker yields a bare machine path. THIS machine's filesystem is
      // itself an entity (the compute node), so a picked file is just another
      // entity-VFS source — the same copy path as an in-app tree drag, with no
      // separate import mechanism. Without a compute-node typeid there is
      // nothing to read through, so fall back to a path reference.
      const cn = computeNode.typeId;
      if (!cn) {
        await addPaths([picked]);
        return;
      }
      await addFromEntityVfs(cn, [VFSPath.fromMachinePath(picked, cn).entitySubPath]);
    },
    [addPaths, addFromEntityVfs],
  );

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setDragOver(false);

      // In-app tree rows (Assets navigator, file manager) carry the
      // browseable drag payload with a VFS-relative path.
      const dragData = readBrowseableDrag(e);
      if (dragData && isFsDragItem(dragData)) {
        const parts = dragData.id.split(':');
        const typeIdStr = parts.length >= 3 ? parts[1] : null;
        const entries = dragData.items?.length ? dragData.items.map((it) => it.relPath) : [dragData.relPath];
        // Copy the bytes onto the task rather than recording the sender's path —
        // see addFromEntityVfs.
        if (typeIdStr && entries.length) void addFromEntityVfs(new TypeId(typeIdStr), entries);
        return;
      }

      // OS drop: the File objects already carry the bytes, so they're copied
      // onto the task directly — no path round-trip, and it works in a plain
      // browser too. Only git detection needs `File.path`, which is
      // desktop-only.
      const files = Array.from(e.dataTransfer.files ?? []);
      if (files.length) void addFromOsFiles(files);
    },
    [addFromEntityVfs, addFromOsFiles],
  );

  const droppable = (e: React.DragEvent) => hasBrowseableDrag(e) || hasExternalFilesDrag(e);

  return {
    attachments,
    isGit: (a: Attachment) => !!a.git_origin || !!(a.path && gitDirFor(a.path)),
    localPath,
    openEntry,
    removeEntry,
    pickAndAdd,
    dragOver,
    dropProps: {
      onDragOver: (e: React.DragEvent) => {
        if (!droppable(e)) return;
        e.preventDefault();
        setDragOver(true);
      },
      onDragLeave: () => setDragOver(false),
      onDrop,
    },
  };
}
