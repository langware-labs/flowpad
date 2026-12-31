/**
 * The smart image editor: paint a selection, describe a change, pick one of the drawn options, keep it as
 * the next version. Every edit runs through the local `image-edit` action; a masked option is pasted back
 * onto the base through the mask in the browser, so pixels outside the selection never change.
 */
import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import {
  AlertCircle,
  Brush,
  Check,
  Download,
  Eraser,
  Expand,
  Image as ImageIcon,
  Loader2,
  Menu,
  Palette,
  Redo2,
  Sparkles,
  SquareDashedMousePointer,
  Type,
  Undo2,
  X,
} from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router';

import type { Stroke } from '@src/components/image-annotator/types';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { Slider } from '@src/components/ui/slider';
import { useDownloadUrl } from '@src/hooks/use-download-url';
import { useFS } from '@src/hooks/useFS';
import { withStateKey } from '@sdk/apps/page-key';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications';

import { loadPixels, maskDataUrl, paintStrokes, pasteBack } from './canvas-io';
import { CompareSplit, FittedStage, MaskOverlay } from './EditorStage';
import {
  keepOption,
  listVersions,
  deleteVersion,
  runEdit,
  saveVersion,
  uploadPng,
  type EditRequest,
  type ImageVersion,
} from './image-edit-api';
import { editsFolder, featherWeights, maskCoverage, OPTION_COUNT, versionLabel } from './image-edit-math';

type ToolKey = 'select' | 'brush' | 'erase' | 'bg' | 'expand' | 'restyle' | 'text';

const TOOLS: { key: ToolKey; icon: typeof Brush; label: () => string }[] = [
  { key: 'select', icon: SquareDashedMousePointer, label: () => t`Select` },
  { key: 'brush', icon: Brush, label: () => t`Brush` },
  { key: 'erase', icon: Eraser, label: () => t`Erase` },
  { key: 'bg', icon: ImageIcon, label: () => t`Background` },
  { key: 'expand', icon: Expand, label: () => t`Expand` },
  { key: 'restyle', icon: Palette, label: () => t`Restyle` },
  { key: 'text', icon: Type, label: () => t`Text` },
];

interface Option {
  /** What is shown and kept: the pasted-back composite (blob URL) or the drawn file's download URL. */
  url: string;
  /** The drawn file on the machine (in the image's edits folder). */
  file: string;
  /** The composite, uploaded on Keep; absent when nothing was pasted back. */
  blob?: Blob;
  noChange: boolean;
}

interface Failure {
  reason: string;
  error: string;
}

type Phase = 'idle' | 'loading' | 'options' | 'background';

const BTN =
  'inline-flex h-7 items-center gap-1.5 whitespace-nowrap rounded-md border border-border bg-secondary px-2.5 text-xs text-foreground hover:bg-accent disabled:pointer-events-none disabled:opacity-50';
const BTN_PRIMARY =
  'inline-flex h-7 items-center gap-1.5 whitespace-nowrap rounded-md border border-brand bg-brand px-2.5 text-xs text-brand-foreground hover:opacity-90 disabled:pointer-events-none disabled:opacity-50';
const BTN_GHOST =
  'inline-flex h-7 items-center rounded-md px-2 text-muted-foreground hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-40';
const CHIP =
  'inline-flex h-6 items-center gap-1 whitespace-nowrap rounded-full bg-secondary px-2 text-[11.5px] text-muted-foreground hover:text-foreground';

function Notice({ tone, children }: { tone: 'warn' | 'ok' | 'info'; children: ReactNode }) {
  return (
    <div
      data-testid="image-editor-notice"
      className={cn(
        'mx-3 mb-2 flex items-center gap-2 rounded-lg border px-2.5 py-2 text-[12.5px]',
        tone === 'warn' && 'border-red-500/35 bg-red-500/10 text-destructive',
        tone === 'ok' && 'border-green-500/35 bg-green-500/10 text-green-700 dark:text-green-400',
        tone === 'info' && 'border-border bg-secondary text-foreground',
      )}
    >
      {children}
    </div>
  );
}

export function SmartImageEditor({ path, onExit }: { path: string; onExit?: () => void }) {
  const { navigation } = useDockNavigation();
  const navigate = useNavigate();
  const { url: originalUrl, subPath, typeId } = useDownloadUrl(path);
  const fs = useFS(typeId);
  const image = subPath;
  const name = image.split('/').pop() ?? image;
  const fileUrl = useCallback((file: string) => fs?.getDownloadUrl(file) ?? '', [fs]);

  const [versions, setVersions] = useState<ImageVersion[]>([{ v: 1, file: image, label: 'original', parent: 0 }]);
  const [viewV, setViewV] = useState(1);
  const [natural, setNatural] = useState({ w: 0, h: 0 });
  const [tool, setTool] = useState<ToolKey>('select');
  const [strokes, setStrokes] = useState<Stroke[]>([]);
  const [redoStack, setRedoStack] = useState<Stroke[]>([]);
  const [brushSize, setBrushSize] = useState(40);
  const [prompt, setPrompt] = useState('');
  const [phase, setPhase] = useState<Phase>('idle');
  const [options, setOptions] = useState<Option[]>([]);
  const [picked, setPicked] = useState(0);
  const [lastRequest, setLastRequest] = useState<EditRequest | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [busy, setBusy] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const node = typeId;
  const latest = versions[versions.length - 1];
  const viewed = versions.find((v) => v.v === viewV) ?? latest;
  const parentOfViewed = versions.find((v) => v.v === viewed.parent);
  const urlOf = (v: ImageVersion) => (v.v === 1 && v.file === image ? (originalUrl ?? '') : fileUrl(v.file));
  const viewedUrl = urlOf(viewed);
  const hasMask = strokes.length > 0;

  useEffect(() => {
    if (!node || !image) return;
    listVersions(node, image)
      .then((list) => {
        if (!list.length) return;
        setVersions(list);
        setViewV(list[list.length - 1].v);
      })
      .catch(() => undefined);
  }, [node, image]);

  useEffect(() => {
    if (!viewedUrl) return;
    const img = new Image();
    img.onload = () => setNatural({ w: img.naturalWidth, h: img.naturalHeight });
    img.src = viewedUrl;
  }, [viewedUrl]);


  // The painted selection at natural size, rasterized once per stroke change: coverage, mask and paste-back read it.
  const painted = useMemo(
    () => (hasMask && natural.w ? paintStrokes(strokes, natural.w, natural.h) : null),
    [strokes, hasMask, natural],
  );
  const coverage = useMemo(() => (painted ? maskCoverage(painted) : 0), [painted]);

  const resetOptions = useCallback(() => {
    for (const o of options) if (o.blob) URL.revokeObjectURL(o.url);
    setOptions([]);
    setPicked(0);
  }, [options]);

  const generate = useCallback(
    async (request: EditRequest) => {
      if (!node) return;
      resetOptions();
      setFailure(null);
      setLastRequest(request);
      setPhase('loading');
      const selection = request.mask_png ? painted : null;
      try {
        const result = await runEdit(node, image, request);
        if (!result.ok) {
          setFailure({ reason: result.reason, error: result.error });
          setPhase('idle');
          return;
        }
        let drawn: Option[];
        if (selection) {
          const weights = featherWeights(selection, natural.w, natural.h);
          const base = await loadPixels(fileUrl(result.base), natural.w, natural.h);
          drawn = await Promise.all(
            result.files.map(async (file) => {
              const pasted = await pasteBack(base, fileUrl(file), selection, weights);
              return { url: pasted.url, file, blob: pasted.blob, noChange: pasted.noChange };
            }),
          );
        } else {
          drawn = result.files.map((file) => ({ url: fileUrl(file), file, noChange: false }));
        }
        setOptions(drawn);
        setPicked(0);
        setPhase(request.operation === 'remove_background' ? 'background' : 'options');
      } catch (err) {
        setFailure({ reason: err instanceof Error ? err.message : String(err), error: '' });
        setPhase('idle');
      }
    },
    [node, image, natural, painted, fileUrl, resetOptions],
  );

  const onGenerate = () => {
    const instruction = prompt.trim();
    const mask_png =
      painted ? maskDataUrl(painted, natural.w, natural.h) : undefined;
    const operation = tool === 'erase' && hasMask ? 'erase' : 'edit';
    if (operation === 'edit' && !instruction) return;
    void generate({ operation, instruction, mask_png, n: OPTION_COUNT, image_size: '1K' });
  };

  const quick = (request: EditRequest) => {
    if (request.operation === 'remove_background') setTool('bg');
    void generate(request);
  };

  const removeBackground = () =>
    quick({ operation: 'remove_background', instruction: '', n: 1, background: 'transparent' });

  const keep = async () => {
    const option = options[picked];
    if (!node || !option || !lastRequest) return;
    setBusy(true);
    try {
      const file = option.blob
        ? await uploadPng(node, editsFolder(image), `paste-${Date.now()}-${picked + 1}.png`, option.blob)
        : option.file;
      const list = await keepOption(node, image, file, versionLabel(lastRequest.operation, lastRequest.instruction));
      setVersions(list);
      setViewV(list[list.length - 1].v);
      resetOptions();
      setStrokes([]);
      setRedoStack([]);
      setPrompt('');
      setPhase('idle');
      setTool('select');
    } catch (err) {
      notify.error({ title: t`Could not keep this option`, message: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const discard = () => {
    resetOptions();
    setPhase('idle');
    setTool('select');
  };

  const save = async (mode: 'new' | 'replace') => {
    if (!node) return;
    setBusy(true);
    try {
      const file = await saveVersion(node, image, viewed.v, mode);
      const saved = file.split('/').pop() ?? file;
      notify.success({ title: mode === 'new' ? t`Saved as ${saved}` : t`Replaced ${saved}` });
    } catch (err) {
      notify.error({ title: t`Save failed`, message: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const remove = async (version: number) => {
    if (!node) return;
    setBusy(true);
    try {
      const list = await deleteVersion(node, image, version);
      setVersions(list);
      if (!list.some((v) => v.v === viewV)) setViewV(list[list.length - 1].v);
    } catch (err) {
      notify.error({ title: t`Could not delete v${version}`, message: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const download = async () => {
    const url = urlOf(viewed);
    if (!url) return;
    const blob = await (await fetch(withStateKey(url), { credentials: 'include' })).blob();
    const ext = viewed.file.slice(viewed.file.lastIndexOf('.'));
    const stem = name.includes('.') ? name.slice(0, name.lastIndexOf('.')) : name;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = viewed.v === 1 ? name : `${stem}-v${viewed.v}${ext}`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  const undo = () => {
    const last = strokes[strokes.length - 1];
    if (!last) return;
    setStrokes(strokes.slice(0, -1));
    setRedoStack([...redoStack, last]);
  };
  const redo = () => {
    const next = redoStack[redoStack.length - 1];
    if (!next) return;
    setRedoStack(redoStack.slice(0, -1));
    setStrokes([...strokes, next]);
  };

  const painting = tool === 'brush' || tool === 'erase';
  const current = options[picked];
  const showOptions = phase === 'options' && options.length > 0;

  let versionText: ReactNode = <b>v{viewed.v}</b>;
  if (showOptions) versionText = <b>{t`v${latest.v} → option ${picked + 1}`}</b>;
  if (phase === 'background') versionText = <b>{t`v${latest.v + 1} (not kept)`}</b>;

  const historyCards: ImageVersion[] =
    phase === 'background' && current
      ? [...versions, { v: latest.v + 1, file: current.file, label: 'no background', parent: latest.v }]
      : versions;
  const cardUrl = (v: ImageVersion) =>
    phase === 'background' && v.v > latest.v
      ? current?.url
      : urlOf(v);
  const cardOn = (v: ImageVersion) => (phase === 'background' ? v.v > latest.v : v.v === viewed.v);

  const keepButton = (
    <button type="button" className={BTN_PRIMARY} data-testid="image-editor-keep" disabled={busy} onClick={() => void keep()}>
      <Trans>Keep</Trans>
    </button>
  );

  let canvas: ReactNode;
  if (phase === 'background' && current) {
    canvas = (
      <FittedStage width={natural.w} height={natural.h} className="image-editor-checker rounded">
        <img src={current.url} alt="" className="absolute inset-0 h-full w-full object-contain" />
      </FittedStage>
    );
  } else if (showOptions && current) {
    canvas = (
      <FittedStage width={natural.w} height={natural.h}>
        <img src={current.url} alt="" className="absolute inset-0 h-full w-full rounded object-contain" />
        {options.some((o) => o.blob) && (
          <div className="absolute left-1/2 top-1.5 flex -translate-x-1/2 items-center gap-1 whitespace-nowrap rounded-full bg-black/65 px-2.5 py-0.5 text-[11.5px] text-emerald-100">
            {current.noChange ? (
              <Trans>This option changed nothing</Trans>
            ) : (
              <>
                <Check className="h-4 w-4" />
                <Trans>Changed only the selection</Trans>
              </>
            )}
          </div>
        )}
      </FittedStage>
    );
  } else if (viewed.v > 1 && parentOfViewed && phase !== 'loading' && !painting) {
    canvas = (
      <CompareSplit
        width={natural.w}
        height={natural.h}
        before={
          urlOf(parentOfViewed)
        }
        after={viewedUrl}
      />
    );
  } else {
    canvas = (
      <FittedStage width={natural.w} height={natural.h}>
        <img
          src={viewedUrl}
          alt=""
          draggable={false}
          className="absolute inset-0 h-full w-full rounded object-contain"
        />
        {natural.w > 0 && (
          <MaskOverlay
            width={natural.w}
            height={natural.h}
            strokes={strokes}
            brushSize={brushSize}
            enabled={painting && phase === 'idle'}
            onStroke={(s) => {
              setStrokes((prev) => [...prev, s]);
              setRedoStack([]);
            }}
          />
        )}
      </FittedStage>
    );
  }

  const failureText = (f: Failure) => {
    // The backend's message already reads "Google refused this edit (<why>)".
    if (f.reason === 'refused') return f.error ? `${f.error}.` : t`Google refused this edit.`;
    if (f.reason === 'budget_used') return t`Your image budget is used.`;
    return t`Could not edit the image (${f.reason}).`;
  };

  return (
    <div className="flex h-full w-full flex-col bg-background text-[13px] text-foreground" data-testid="image-editor">
      <style>{`.image-editor-checker{background-color:#2a2a2a;background-image:linear-gradient(45deg,#3a3a3a 25%,transparent 25%),linear-gradient(-45deg,#3a3a3a 25%,transparent 25%),linear-gradient(45deg,transparent 75%,#3a3a3a 75%),linear-gradient(-45deg,transparent 75%,#3a3a3a 75%);background-size:16px 16px;background-position:0 0,0 8px,8px -8px,-8px 0}`}</style>
      <div className="flex items-center gap-2 border-b border-border px-3 py-1.5">
        <button type="button" className={BTN_GHOST} title={t`Undo`} onClick={undo} disabled={!strokes.length}>
          <Undo2 className="h-4 w-4" />
        </button>
        <button type="button" className={BTN_GHOST} title={t`Redo`} onClick={redo} disabled={!redoStack.length}>
          <Redo2 className="h-4 w-4" />
        </button>
        <div className="flex-1 truncate text-center text-sm" data-testid="media-viewer-name">
          {name} · {versionText}
        </div>
        {viewed.v > 1 && phase === 'idle' && (
          <>
            <button
              type="button"
              className={BTN}
              data-testid="image-editor-replace"
              disabled={busy}
              onClick={() => void save('replace')}
            >
              <Trans>Replace</Trans>
            </button>
            <button
              type="button"
              className={BTN_PRIMARY}
              data-testid="image-editor-save-new"
              disabled={busy}
              onClick={() => void save('new')}
            >
              <Trans>Save as new file</Trans>
            </button>
          </>
        )}
        <button
          type="button"
          className={BTN}
          data-testid="image-editor-download"
          title={t`Download this version`}
          onClick={() => void download()}
        >
          <Download className="h-3.5 w-3.5" />
          <Trans>Download</Trans>
        </button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" className={BTN_GHOST} title={t`More`} data-testid="image-editor-menu">
              <Menu className="h-4 w-4" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem data-testid="image-editor-open-folder" onSelect={() => navigation.openFolder(editsFolder(image))}>
              <Trans>Open generation folder</Trans>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        {onExit && (
          <button type="button" className={BTN} data-testid="image-editor-exit" title={t`Exit edit mode`} onClick={onExit}>
            <X className="h-3.5 w-3.5" />
            <Trans>Exit edit mode</Trans>
          </button>
        )}
      </div>

      <div className="flex items-center gap-1.5 overflow-x-auto border-b border-border px-3 py-1.5 text-[11.5px] text-muted-foreground">
        <span>
          <Trans>History</Trans>
        </span>
        {historyCards.map((v) => (
          <button
            type="button"
            key={v.v}
            data-testid={`image-editor-version-${v.v}`}
            disabled={phase !== 'idle'}
            onClick={() => setViewV(v.v)}
            className={cn(
              'flex shrink-0 items-center gap-1.5 rounded-md border py-0.5 pl-0.5 pr-1.5',
              cardOn(v) ? 'border-brand text-foreground' : 'border-border',
            )}
          >
            <img src={cardUrl(v) ?? ''} alt="" className="h-[25px] w-11 rounded-sm object-cover" />
            <span>
              v{v.v} · {v.label}
            </span>
            {v.v > 1 && v.v <= latest.v && phase === 'idle' && (
              <span
                role="button"
                tabIndex={0}
                aria-label={t`Delete v${v.v}`}
                title={t`Delete v${v.v}`}
                data-testid={`image-editor-delete-${v.v}`}
                className="ml-0.5 rounded-sm p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                onClick={(e) => {
                  e.stopPropagation();
                  void remove(v.v);
                }}
              >
                <X className="h-3 w-3" />
              </span>
            )}
          </button>
        ))}
      </div>

      <div className="flex min-h-0 flex-1">
        <div className="flex flex-col gap-0.5 border-r border-border px-1.5 py-2">
          {TOOLS.map(({ key, icon: Icon, label }) => (
            <button
              type="button"
              key={key}
              data-testid={`image-editor-tool-${key}`}
              onClick={() => (key === 'bg' ? removeBackground() : setTool(key))}
              disabled={phase === 'loading'}
              className={cn(
                'flex w-14 flex-col items-center gap-0.5 rounded-md py-1.5 text-[10.5px] text-muted-foreground hover:text-foreground',
                tool === key && 'bg-accent text-foreground shadow-[inset_2px_0_0_hsl(var(--brand))]',
              )}
            >
              <Icon className="h-4 w-4" />
              <span>{label()}</span>
            </button>
          ))}
        </div>

        <div className="flex min-w-0 flex-1 flex-col">
          <div className="relative flex min-h-0 flex-1 items-center justify-center p-3">
            {canvas}
            {phase === 'loading' && (
              <div className="absolute inset-0 flex items-center justify-center bg-background/50">
                <div className="flex items-center gap-2 rounded-full bg-black/65 px-3 py-1 text-xs text-white">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {(lastRequest?.n ?? OPTION_COUNT) > 1 ? t`Drawing ${lastRequest?.n ?? OPTION_COUNT} options…` : t`Drawing…`}
                </div>
              </div>
            )}
          </div>

          {showOptions && (
            <div className="flex justify-center gap-2 px-3 pb-2">
              {options.map((o, i) => (
                <button
                  type="button"
                  key={o.file}
                  data-testid={`image-editor-option-${i}`}
                  onClick={() => setPicked(i)}
                  className={cn(
                    'relative w-[120px] overflow-hidden rounded-md border-2',
                    i === picked ? 'border-brand' : 'border-transparent',
                  )}
                >
                  <img src={o.url} alt="" className="block w-full" />
                  <span className="absolute bottom-0.5 left-1 rounded-sm bg-black/60 px-1 text-[10px] text-white">
                    {i + 1}
                  </span>
                </button>
              ))}
            </div>
          )}

          {showOptions && (
            <Notice tone="info">
              <span className="flex-1">
                {options.length > 1
                  ? t`${options.length} options · pick one`
                  : t`1 option`}
              </span>
              <button
                type="button"
                className={BTN_GHOST + ' text-xs'}
                onClick={() => lastRequest && void generate(lastRequest)}
              >
                <Trans>Try again</Trans>
              </button>
              {keepButton}
            </Notice>
          )}

          {phase === 'background' && (
            <Notice tone="ok">
              <Check className="h-4 w-4" />
              <span className="flex-1">{t`Background removed · transparent PNG`}</span>
              <button type="button" className={BTN} data-testid="image-editor-discard" onClick={discard}>
                <Trans>Discard</Trans>
              </button>
              {keepButton}
            </Notice>
          )}

          {failure && (
            <Notice tone="warn">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span className="flex-1">{failureText(failure)}</span>
              {failure.reason === 'refused' && (
                <button
                  type="button"
                  className={BTN}
                  onClick={() => {
                    setFailure(null);
                    inputRef.current?.focus();
                  }}
                >
                  <Trans>Rephrase</Trans>
                </button>
              )}
              {failure.reason === 'budget_used' && (
                <>
                  <button type="button" className={BTN} onClick={() => setFailure(null)}>
                    <Trans>Back</Trans>
                  </button>
                  <button
                    type="button"
                    className={BTN_PRIMARY}
                    onClick={() => void navigate('/dock/hub/llm-endpoints')}
                  >
                    <Trans>Ask for more</Trans>
                  </button>
                </>
              )}
            </Notice>
          )}

          {painting && phase === 'idle' && (
            <div className="mx-3 mb-2 flex items-center justify-end gap-2 text-[11px] text-muted-foreground">
              <Trans>Brush size</Trans>
              <Slider
                className="w-24"
                min={4}
                max={200}
                step={1}
                value={[brushSize]}
                onValueChange={([value]) => setBrushSize(value)}
              />
              <button
                type="button"
                className="hover:text-foreground disabled:opacity-50"
                disabled={!hasMask}
                onClick={() => {
                  setStrokes([]);
                  setRedoStack([]);
                }}
              >
                <Trans>Clear</Trans>
              </button>
            </div>
          )}

          {phase !== 'background' && !showOptions && (
            <div className="mx-3 mb-2.5 rounded-[10px] border border-border bg-card p-2">
              <div className="flex items-center gap-2">
                <span
                  className={cn(
                    CHIP,
                    hasMask &&
                      'bg-[hsl(var(--brand)/0.18)] text-foreground shadow-[inset_0_0_0_1px_hsl(var(--brand)/0.6)]',
                  )}
                >
                  {hasMask ? t`Selection · ${Math.max(1, Math.round(coverage * 100))}% of image` : t`Whole image`}
                </span>
                <input
                  ref={inputRef}
                  data-testid="image-editor-prompt"
                  className="h-[30px] min-w-0 flex-1 bg-transparent text-foreground outline-none placeholder:text-muted-foreground"
                  placeholder={t`Describe a change… e.g. “add a boat on the sea”`}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') onGenerate();
                  }}
                />
                <button
                  type="button"
                  className={BTN_PRIMARY}
                  data-testid="image-editor-generate"
                  disabled={phase === 'loading' || (!prompt.trim() && !(tool === 'erase' && hasMask))}
                  onClick={onGenerate}
                >
                  {phase === 'loading' ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Sparkles className="h-4 w-4" />
                  )}
                  <Trans>Generate</Trans>
                </button>
              </div>
              {!hasMask && phase === 'idle' && (
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  <button type="button" className={CHIP} onClick={removeBackground}>
                    <Trans>Remove background</Trans>
                  </button>
                  <button
                    type="button"
                    className={CHIP}
                    onClick={() => quick({ operation: 'edit', instruction: 'warm sunset light', n: OPTION_COUNT })}
                  >
                    <Trans>Sunset light</Trans>
                  </button>
                  <button
                    type="button"
                    className={CHIP}
                    onClick={() => quick({ operation: 'edit', instruction: 'remove the people', n: OPTION_COUNT })}
                  >
                    <Trans>Remove people</Trans>
                  </button>
                  <button
                    type="button"
                    className={CHIP}
                    onClick={() => quick({ operation: 'upscale', instruction: '', image_size: '2K', n: 1 })}
                  >
                    <Trans>Make it 2K</Trans>
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default SmartImageEditor;
