export const detectLanguage = (path: string) => {
  const extension = path.split('.').pop()?.toLowerCase();

  if (!extension) return 'plaintext';

  // Web Technologies
  if (extension === 'js' || extension === 'mjs') return 'javascript';
  if (extension === 'ts') return 'typescript';
  if (extension === 'tsx') return 'tsx';
  if (extension === 'jsx') return 'javascript';
  if (extension === 'html' || extension === 'htm') return 'html';
  if (extension === 'css') return 'css';
  if (extension === 'scss') return 'scss';
  if (extension === 'sass') return 'sass';
  if (extension === 'less') return 'less';
  if (extension === 'json') return 'json';
  if (extension === 'xml') return 'xml';

  // System Programming
  if (extension === 'c') return 'c';
  if (
    extension === 'cpp' ||
    extension === 'cc' ||
    extension === 'cxx' ||
    extension === 'c++' ||
    extension === 'hpp' ||
    extension === 'h'
  )
    return 'cpp';
  if (extension === 'rs') return 'rust';
  if (extension === 'go') return 'go';
  if (extension === 'swift') return 'swift';
  if (extension === 'm' || extension === 'mm') return 'objective-c';

  // JVM Ecosystem
  if (extension === 'java') return 'java';
  if (extension === 'scala' || extension === 'sc') return 'scala';
  if (extension === 'kt' || extension === 'kts') return 'kotlin';
  if (extension === 'clj' || extension === 'cljs' || extension === 'cljc') return 'clojure';

  // .NET Languages
  if (extension === 'cs') return 'csharp';
  if (extension === 'fs' || extension === 'fsx' || extension === 'fsi') return 'fsharp';
  if (extension === 'vb') return 'vb';

  // Scripting & Dynamic
  if (extension === 'py' || extension === 'pyw' || extension === 'pyi') return 'python';
  if (extension === 'rb') return 'ruby';
  if (extension === 'php' || extension === 'phtml') return 'php';
  if (extension === 'pl' || extension === 'pm') return 'perl';
  if (extension === 'lua') return 'lua';

  // Functional Languages
  if (extension === 'hs' || extension === 'lhs') return 'haskell';
  if (extension === 'scm' || extension === 'ss') return 'scheme';
  if (extension === 'r' || extension === 'rdata' || extension === 'rds') return 'r';

  // Data & Config
  if (extension === 'sql') return 'sql';
  if (extension === 'yaml' || extension === 'yml') return 'yaml';
  if (extension === 'toml') return 'ini'; // Monaco uses 'ini' for TOML-like syntax
  if (extension === 'dockerfile') return 'dockerfile';
  if (path.toLowerCase().includes('dockerfile')) return 'dockerfile';

  // Shell & Scripting
  if (extension === 'sh' || extension === 'bash' || extension === 'zsh' || extension === 'profile') return 'shell';
  if (extension.toLowerCase().startsWith('bash')) return 'shell';
  if (extension === 'ps1' || extension === 'psm1' || extension === 'psd1') return 'powershell';
  if (extension === 'bat' || extension === 'cmd') return 'bat';

  // Other Notable Languages
  if (extension === 'md' || extension === 'markdown' || extension === 'mdo') return 'markdown';
  if (extension === 'graphql' || extension === 'gql') return 'graphql';
  if (extension === 'sparql') return 'sparql';
  // if (extension === 'redis') return 'redis'; Not supported by shiki

  // Additional common formats
  if (extension === 'ini' || extension === 'cfg' || extension === 'conf') return 'ini';
  if (extension === 'log') return 'log';
  if (extension === 'txt') return 'plaintext';

  return 'plaintext';
};

export type EditorLanguage = ReturnType<typeof detectLanguage>;

/**
 * Image file extensions the UI can render inline (as an `<img>`) rather than
 * decoding the bytes as text. `detectLanguage` returns `plaintext` for these,
 * so editors/viewers must special-case them via this predicate to avoid
 * showing raw binary.
 */
export const IMAGE_EXTENSIONS = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'avif', 'bmp', 'ico']);

export const isImagePath = (path: string): boolean => {
  const extension = path.split('.').pop()?.toLowerCase();
  return !!extension && IMAGE_EXTENSIONS.has(extension);
};

export const downloadFile = (file: { name: string; content: Blob }) => {
  const url = URL.createObjectURL(file.content);
  const a = document.createElement('a');
  a.href = url;
  console.log('downloading file', file.name);
  a.download = file.name;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => {
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }, 0);
};

/** Whether the text reached the clipboard; a refusal has already been shown to the user. */
export const copyToClipboard = async (content: string): Promise<boolean> => {
  try {
    await navigator.clipboard.writeText(content);
    return true;
  } catch {
    // fallback or error handling
    // Import alert from the SDK alert module dynamically to avoid circular dependencies
    const { alert } = await import('../alert');
    alert('Copy Failed', 'Failed to copy to clipboard', 'danger');
    return false;
  }
};

export const timeAgo = (isoDate: Date): string => {
  const now = new Date();
  const past = new Date(isoDate);
  const diff = Math.floor((now.getTime() - past.getTime()) / 1000); // in seconds

  const units = [
    { name: 'year', seconds: 60 * 60 * 24 * 365 },
    { name: 'month', seconds: 60 * 60 * 24 * 30 },
    { name: 'week', seconds: 60 * 60 * 24 * 7 },
    { name: 'day', seconds: 60 * 60 * 24 },
    { name: 'hour', seconds: 60 * 60 },
    { name: 'minute', seconds: 60 },
    { name: 'second', seconds: 1 },
  ];

  for (const unit of units) {
    const value = Math.floor(diff / unit.seconds);
    if (value > 0) {
      return `${value} ${unit.name}${value > 1 ? 's' : ''} ago`;
    }
  }

  return 'just now';
};

/**
 * Canonical form for any email we adopt, store, compare, or send: trim +
 * lowercase, empty → null. Mirrors the backend `normalize_email`
 * (flow_sdk/builtin/user.py) so a mixed-case recipient (e.g. `Dave@…`)
 * never breaks exact-match invitation/contact lookups.
 */
export const normalizeEmail = (email: string | null | undefined): string | null => {
  const normalized = (email ?? '').trim().toLowerCase();
  return normalized || null;
};
