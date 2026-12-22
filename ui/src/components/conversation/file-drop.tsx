import {
  createContext,
  useContext,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ComponentProps,
  type DragEvent,
  type MutableRefObject,
} from 'react';
import { hasExternalFilesDrag } from '@src/components/browseable-tree/drag';

type TakeFiles = (files: File[]) => void;

interface DropZone {
  /** Files are being dragged over the zone and its input box will take them. */
  dragging: boolean;
  /** The input box's handler; null while no box can take files. */
  target: MutableRefObject<TakeFiles | null>;
}

const FileDropZoneContext = createContext<DropZone | null>(null);

/**
 * The drag handlers of one drop area. They act on dragged FILES only, and leave alone a drop that
 * something inside already took, or that happened in a dialog opened from here (React bubbles those too).
 * With nobody to take the files the drop is refused, so the browser never opens the file over the page.
 */
function useDropHandlers(target: MutableRefObject<TakeFiles | null>) {
  const [dragging, setDragging] = useState(false);
  const handlers = useMemo(
    () => ({
      onDragOver: (e: DragEvent) => {
        if (!hasExternalFilesDrag(e)) return;
        if (e.defaultPrevented || !e.currentTarget.contains(e.target as Node)) {
          setDragging(false);
          return;
        }
        e.preventDefault();
        if (target.current) setDragging(true);
        else e.dataTransfer.dropEffect = 'none';
      },
      onDragLeave: (e: DragEvent) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      },
      onDrop: (e: DragEvent) => {
        setDragging(false);
        const files = Array.from(e.dataTransfer.files);
        if (!files.length || e.defaultPrevented || !e.currentTarget.contains(e.target as Node)) return;
        e.preventDefault();
        target.current?.(files);
      },
    }),
    [target],
  );
  return { dragging, handlers };
}

/**
 * A chat pane (a `<div>`): files dropped anywhere on it go to the input box inside it, the one that
 * calls `useFileDrop`. One input box per zone; a second one in the same pane passes `ownBox`.
 */
export function FileDropZone(props: ComponentProps<'div'>) {
  const target = useRef<TakeFiles | null>(null);
  const { dragging, handlers } = useDropHandlers(target);
  const zone = useMemo(() => ({ dragging, target }), [dragging]);
  return (
    <FileDropZoneContext.Provider value={zone}>
      <div {...props} {...handlers} />
    </FileDropZoneContext.Provider>
  );
}

/**
 * How an input box takes dropped files: from the whole `FileDropZone` around it, or from its own
 * box (spread `dropProps` on it) when there is none or `ownBox` is set.
 */
export function useFileDrop(onFiles: TakeFiles, { enabled, ownBox = false }: { enabled: boolean; ownBox?: boolean }) {
  const around = useContext(FileDropZoneContext);
  const zone = ownBox ? null : around;
  const ownTarget = useRef<TakeFiles | null>(null);
  const own = useDropHandlers(ownTarget);
  const target = zone?.target ?? ownTarget;
  useLayoutEffect(() => {
    target.current = enabled ? onFiles : null;
    return () => {
      target.current = null;
    };
  }, [target, enabled, onFiles]);
  return zone ? { dragging: zone.dragging, dropProps: undefined } : { dragging: own.dragging, dropProps: own.handlers };
}
