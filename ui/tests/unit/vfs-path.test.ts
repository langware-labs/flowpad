import { TypeId, VFSPath, VFS_PROTOCOL } from '@sdk';
import { describe, expect, it } from 'vitest';

describe('VFSPath', () => {
  /** What `VFSPath.parse(input)` must read back; only the listed properties are checked. */
  type Parsed = Partial<{
    type: string | null;
    id: string | null;
    entitySubPath: string;
    isAbsolute: boolean;
    identifierType: string;
    absVfsPath: string;
    machinePath: string;
    filename: string;
  }>;
  const UUID = '6bc04758-6594-47bc-9545-1383eff24446';
  const NO_ENTITY: Parsed = { type: null, id: null, entitySubPath: '' };

  function expectParsed(input: string | null | undefined, expected: Parsed) {
    const vpath = VFSPath.parse(input);
    const { identifierType, ...own } = expected;
    for (const [key, value] of Object.entries(own)) {
      expect(vpath[key as keyof typeof own], key).toBe(value);
    }
    if (identifierType !== undefined) expect(vpath.typeId?.identifierType).toBe(identifierType);
  }

  describe('parse - basic functionality', () => {
    const FILE: Parsed = { type: 'compute_node', id: UUID, entitySubPath: 'Users/test/file.md', isAbsolute: true };
    it.each<[string, string | null | undefined, Parsed]>([
      ['should parse path with vfs:// protocol', `vfs://compute_node-${UUID}/Users/test/file.md`, FILE],
      ['should parse path without vfs:// protocol', `compute_node-${UUID}/Users/test/file.md`, FILE],
      ['should handle null input', null, { ...NO_ENTITY, isAbsolute: false }],
      ['should handle undefined input', undefined, NO_ENTITY],
      ['should handle empty string', '', NO_ENTITY],
    ])('%s', (_title, input, expected) => expectParsed(input, expected));
  });

  describe('parse - different TypeId formats', () => {
    it.each<[string, string, Parsed]>([
      [
        'should parse path with UUID TypeId',
        'agent-550e8400-e29b-41d4-a716-446655440000/skills/test.md',
        {
          type: 'agent',
          id: '550e8400-e29b-41d4-a716-446655440000',
          entitySubPath: 'skills/test.md',
          identifierType: 'uuid',
        },
      ],
      [
        'should parse path with named TypeId (@local)',
        'agent-@local/skills/test.md',
        { type: 'agent', id: '@local', entitySubPath: 'skills/test.md', identifierType: 'named' },
      ],
      [
        'should parse path with namespace TypeId',
        'workspace-WORKSPACE-123/files/doc.pdf',
        { type: 'workspace', id: 'WORKSPACE-123', entitySubPath: 'files/doc.pdf', identifierType: 'namespace' },
      ],
      [
        'should parse path with prop_id TypeId',
        'user-email.john_doe/documents/file.txt',
        { type: 'user', id: 'email.john_doe', entitySubPath: 'documents/file.txt', identifierType: 'prop_id' },
      ],
    ])('%s', (_title, input, expected) => expectParsed(input, expected));
  });

  describe('parse - edge cases', () => {
    it.each<[string, string, Parsed]>([
      [
        'should handle TypeId without subpath',
        'agent-@local',
        { type: 'agent', id: '@local', entitySubPath: '', isAbsolute: true },
      ],
      ['should handle TypeId with trailing slash', 'agent-@local/', { type: 'agent', id: '@local', entitySubPath: '' }],
      [
        'should handle path with spaces',
        'compute_node-@local/Users/test/My Documents/file.md',
        { type: 'compute_node', entitySubPath: 'Users/test/My Documents/file.md' },
      ],
      [
        'should handle path with special characters',
        'compute_node-@local/path/file (1).md',
        { entitySubPath: 'path/file (1).md' },
      ],
      [
        'should handle relative path without TypeId',
        '/relative/path/file.md',
        { type: null, id: null, entitySubPath: '/relative/path/file.md', isAbsolute: false },
      ],
    ])('%s', (_title, input, expected) => expectParsed(input, expected));
  });

  describe('absVfsPath property', () => {
    it('should return path without vfs:// protocol', () => {
      const vpath = VFSPath.parse('vfs://compute_node-@local/Users/test/file.md');

      expect(vpath.absVfsPath).toBe('compute_node-@local/Users/test/file.md');
      expect(vpath.absVfsPath).not.toContain('vfs://');
    });

    it('should return consistent path regardless of input format', () => {
      const withProtocol = VFSPath.parse('vfs://agent-@local/skills/test.md');
      const withoutProtocol = VFSPath.parse('agent-@local/skills/test.md');

      expect(withProtocol.absVfsPath).toBe(withoutProtocol.absVfsPath);
      expect(withProtocol.absVfsPath).toBe('agent-@local/skills/test.md');
    });

    it.each<[string, string, Parsed]>([
      ['should include trailing slash for root paths', 'agent-@local', { absVfsPath: 'agent-@local/' }],
      ['should return just subpath when no TypeId', '/some/relative/path', { absVfsPath: '/some/relative/path' }],
    ])('%s', (_title, input, expected) => expectParsed(input, expected));
  });

  describe('machinePath property (the asset_ref form)', () => {
    it('round-trips fromMachinePath → machinePath', () => {
      const machine = '/Users/alice/Documents/dev/flowpad-app/.claude/skills/e2e-qa';
      const vpath = VFSPath.fromMachinePath(machine, new TypeId('compute_node', '@local'));
      expect(vpath.absVfsPath).toBe(`compute_node-@local${machine}`);
      expect(vpath.machinePath).toBe(machine);
    });

    it('does NOT carry the compute-node prefix (distinct from absVfsPath)', () => {
      const vpath = VFSPath.parse('compute_node-@local/Users/x/file.md');
      expect(vpath.absVfsPath).toBe('compute_node-@local/Users/x/file.md');
      expect(vpath.machinePath).toBe('/Users/x/file.md');
      expect(vpath.machinePath).not.toContain('compute_node');
    });

    it.each<[string, string, Parsed]>([
      [
        're-adds the leading slash that fromMachinePath dropped (POSIX)',
        'compute_node-@local/Users/x/y/skill',
        { entitySubPath: 'Users/x/y/skill', machinePath: '/Users/x/y/skill' },
      ],
      [
        'passes an already-absolute subpath through unchanged',
        '/some/relative/path',
        { machinePath: '/some/relative/path' },
      ],
      ['returns empty string when there is no sub-path', 'compute_node-@local', { machinePath: '' }],
    ])('%s', (_title, input, expected) => expectParsed(input, expected));
  });

  describe('uri property', () => {
    it('should return path with vfs:// protocol', () => {
      const vpath = VFSPath.parse('compute_node-@local/Users/test/file.md');

      expect(vpath.uri).toBe('vfs://compute_node-@local/Users/test/file.md');
      expect(vpath.uri).toContain('vfs://');
    });

    it('should be idempotent when input already has protocol', () => {
      const vpath = VFSPath.parse('vfs://agent-@local/skills/test.md');

      expect(vpath.uri).toBe('vfs://agent-@local/skills/test.md');
      // Should not have double protocol
      expect(vpath.uri).not.toContain('vfs://vfs://');
    });
  });

  describe('typeId property', () => {
    it('should return valid TypeId when path has TypeId prefix', () => {
      const vpath = VFSPath.parse('agent-@local/skills/test.md');
      const typeId = vpath.typeId;

      expect(typeId).not.toBeNull();
      expect(typeId).toBeInstanceOf(TypeId);
      expect(typeId?.type).toBe('agent');
      expect(typeId?.id).toBe('@local');
    });

    it('should return null when path has no TypeId', () => {
      const vpath = VFSPath.parse('/relative/path');

      expect(vpath.typeId).toBeNull();
    });
  });

  describe('filename property', () => {
    it.each<[string, string, Parsed]>([
      ['should extract filename from path', 'agent-@local/skills/my-skill/SKILL.md', { filename: 'SKILL.md' }],
      ['should return empty string for directory path', 'agent-@local/skills/', { filename: '' }],
      ['should handle root path', 'agent-@local', { filename: '' }],
    ])('%s', (_title, input, expected) => expectParsed(input, expected));
  });

  describe('parent property', () => {
    it('should return parent directory VFSPath', () => {
      const vpath = VFSPath.parse('agent-@local/skills/test/file.md');
      const parent = vpath.parent;

      expect(parent.entitySubPath).toBe('skills/test');
      expect(parent.type).toBe('agent');
      expect(parent.id).toBe('@local');
    });

    it('should return root when at first level', () => {
      const vpath = VFSPath.parse('agent-@local/file.md');
      const parent = vpath.parent;

      expect(parent.entitySubPath).toBe('');
      expect(parent.type).toBe('agent');
    });

    it('should return self when already at root', () => {
      const vpath = VFSPath.parse('agent-@local');
      const parent = vpath.parent;

      expect(parent.absVfsPath).toBe(vpath.absVfsPath);
    });
  });

  describe('fromTypeId static method', () => {
    it('should create VFSPath from TypeId and path', () => {
      const typeId = new TypeId('agent', '@local');
      const vpath = VFSPath.fromTypeId(typeId, 'skills/test.md');

      expect(vpath.type).toBe('agent');
      expect(vpath.id).toBe('@local');
      expect(vpath.entitySubPath).toBe('skills/test.md');
      expect(vpath.absVfsPath).toBe('agent-@local/skills/test.md');
    });

    it('should handle leading slash in path', () => {
      const typeId = new TypeId('agent', '@local');
      const vpath = VFSPath.fromTypeId(typeId, '/skills/test.md');

      expect(vpath.entitySubPath).toBe('skills/test.md');
      expect(vpath.absVfsPath).toBe('agent-@local/skills/test.md');
    });

    it('should handle empty path', () => {
      const typeId = new TypeId('agent', '@local');
      const vpath = VFSPath.fromTypeId(typeId);

      expect(vpath.entitySubPath).toBe('');
      expect(vpath.absVfsPath).toBe('agent-@local/');
    });
  });

  describe('startsWith method', () => {
    it('should return true when path starts with another path', () => {
      const vpath = VFSPath.parse('agent-@local/skills/test/file.md');

      expect(vpath.startsWith('agent-@local/skills')).toBe(true);
      expect(vpath.startsWith('agent-@local')).toBe(true);
    });

    it('should return false when path does not start with another path', () => {
      const vpath = VFSPath.parse('agent-@local/skills/test/file.md');

      expect(vpath.startsWith('agent-@local/other')).toBe(false);
      expect(vpath.startsWith('project-@local')).toBe(false);
    });

    it('should work with VFSPath argument', () => {
      const vpath = VFSPath.parse('agent-@local/skills/test/file.md');
      const prefix = VFSPath.parse('agent-@local/skills');

      expect(vpath.startsWith(prefix)).toBe(true);
    });

    it('should normalize protocol when comparing', () => {
      const vpath = VFSPath.parse('vfs://agent-@local/skills/test.md');

      expect(vpath.startsWith('agent-@local')).toBe(true);
      expect(vpath.startsWith('vfs://agent-@local')).toBe(true);
    });
  });

  describe('equals method', () => {
    it('should return true for equal paths', () => {
      const vpath1 = VFSPath.parse('agent-@local/skills/test.md');
      const vpath2 = VFSPath.parse('agent-@local/skills/test.md');

      expect(vpath1.equals(vpath2)).toBe(true);
    });

    it('should return true regardless of protocol', () => {
      const vpath1 = VFSPath.parse('vfs://agent-@local/skills/test.md');
      const vpath2 = VFSPath.parse('agent-@local/skills/test.md');

      expect(vpath1.equals(vpath2)).toBe(true);
    });

    it('should return false for different paths', () => {
      const vpath1 = VFSPath.parse('agent-@local/skills/test.md');
      const vpath2 = VFSPath.parse('agent-@local/skills/other.md');

      expect(vpath1.equals(vpath2)).toBe(false);
    });

    it('should return false for null', () => {
      const vpath = VFSPath.parse('agent-@local/skills/test.md');

      expect(vpath.equals(null)).toBe(false);
      expect(vpath.equals(undefined)).toBe(false);
    });
  });

  describe('toString and toJSON', () => {
    it('should return absVfsPath for toString', () => {
      const vpath = VFSPath.parse('vfs://agent-@local/skills/test.md');

      expect(vpath.toString()).toBe('agent-@local/skills/test.md');
    });

    it('should return absVfsPath for toJSON', () => {
      const vpath = VFSPath.parse('vfs://agent-@local/skills/test.md');

      expect(vpath.toJSON()).toBe('agent-@local/skills/test.md');
    });

    it('should serialize correctly in JSON.stringify', () => {
      const vpath = VFSPath.parse('agent-@local/skills/test.md');
      const json = JSON.stringify({ path: vpath });

      expect(json).toBe('{"path":"agent-@local/skills/test.md"}');
    });
  });

  describe('VFS_PROTOCOL constant', () => {
    it('should export VFS_PROTOCOL constant', () => {
      expect(VFS_PROTOCOL).toBe('vfs');
    });

    it('should match VFSPath.PROTOCOL', () => {
      expect(VFS_PROTOCOL).toBe(VFSPath.PROTOCOL);
    });
  });

  describe('real-world scenarios', () => {
    it('should handle execute-flow URL path', () => {
      // This is the actual path from the compile bug
      const urlPath =
        'vfs://compute_node-6bc04758-6594-47bc-9545-1383eff24446/Users/alice/Flowpad workspace/.claude/skills/walla-test.md';
      const vpath = VFSPath.parse(urlPath);

      expect(vpath.type).toBe('compute_node');
      expect(vpath.id).toBe('6bc04758-6594-47bc-9545-1383eff24446');
      expect(vpath.entitySubPath).toBe('Users/alice/Flowpad workspace/.claude/skills/walla-test.md');
      expect(vpath.filename).toBe('walla-test.md');
      expect(vpath.absVfsPath).not.toContain('vfs://');
    });

    it('should match paths with and without protocol for directory tree selection', () => {
      // Root folder path (no protocol, created programmatically)
      const rootPath = 'compute_node-6bc04758-6594-47bc-9545-1383eff24446/Users/alice/Flowpad workspace/.claude/skills';

      // Selected path from URL (with protocol)
      const selectedPath =
        'vfs://compute_node-6bc04758-6594-47bc-9545-1383eff24446/Users/alice/Flowpad workspace/.claude/skills/test.md';

      const rootVpath = VFSPath.parse(rootPath);
      const selectedVpath = VFSPath.parse(selectedPath);

      // The selected path should start with the root path
      expect(selectedVpath.startsWith(rootVpath)).toBe(true);
      expect(selectedVpath.absVfsPath.startsWith(rootVpath.absVfsPath)).toBe(true);
    });
  });
});
