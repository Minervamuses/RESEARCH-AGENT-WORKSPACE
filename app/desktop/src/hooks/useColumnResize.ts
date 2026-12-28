import { useMemo, useRef, useState, type CSSProperties } from "react";
import type { ColumnResizerProps, DragStartMetrics, ResizerKeyboardAction } from "../components/ColumnResizer.tsx";
import {
  ACTIVITY_BAR_WIDTH, DEFAULT_DOCUMENT_RATIO, DEFAULT_SIDEBAR_WIDTH, RESIZER_WIDTH,
  clearDocumentRatio, clearSidebarWidth, computeDraggedDocumentRatio, computeDraggedSidebarWidth,
  computeKeyboardDocumentRatio, computeKeyboardSidebarWidth, documentSplitFrValues,
  readDocumentRatio, readSidebarWidth, writeDocumentRatio, writeSidebarWidth,
} from "../lib/layout.ts";

/** One remembered column size: how it is stored, computed and turned into CSS. */
export interface ResizableColumn {
  /** The column whose width a drag starts from. */
  selector: string;
  /** Its width while it is not drawn. */
  defaultPx: (containerPx: number) => number;
  css: (value: number) => Record<string, string>;
  dragged: (start: DragStartMetrics, deltaX: number, container: HTMLElement) => number;
  stepped: (currentPx: number, action: ResizerKeyboardAction, containerPx: number, container: HTMLElement) => number;
  read: () => number | null;
  write: (value: number) => void;
  clear: () => void;
}

function sidebarSpace(shell: HTMLElement) {
  const width = parseFloat(getComputedStyle(shell).getPropertyValue("--activity-bar-width"));
  return { activityBarWidth: Number.isFinite(width) ? width : ACTIVITY_BAR_WIDTH, resizerWidth: RESIZER_WIDTH };
}

export const SIDEBAR_COLUMN: ResizableColumn = {
  selector: ":scope > .sidebar",
  defaultPx: () => DEFAULT_SIDEBAR_WIDTH,
  css: (width) => ({
    "--sidebar-width": `${width}px`,
    "--sidebar-track": "clamp(160px, min(var(--sidebar-width), var(--sidebar-viewport-max)), 420px)",
  }),
  dragged: (start, deltaX, shell) => computeDraggedSidebarWidth(start.startPx, deltaX, start.containerPx, sidebarSpace(shell)),
  stepped: (current, action, containerPx, shell) => computeKeyboardSidebarWidth(current, action, containerPx, sidebarSpace(shell)),
  read: () => readSidebarWidth(), write: (width) => writeSidebarWidth(width), clear: () => clearSidebarWidth(),
};

export const DOCUMENT_COLUMN: ResizableColumn = {
  selector: ":scope > .document-pane",
  defaultPx: (containerPx) => (containerPx - RESIZER_WIDTH) * DEFAULT_DOCUMENT_RATIO,
  css: (ratio) => {
    const { documentFr, conversationFr } = documentSplitFrValues(ratio);
    return { "--document-fr": documentFr, "--conversation-fr": conversationFr };
  },
  dragged: (start, deltaX) => computeDraggedDocumentRatio(start.startPx, deltaX, start.containerPx, RESIZER_WIDTH),
  stepped: (current, action, containerPx) => computeKeyboardDocumentRatio(current, action, containerPx, RESIZER_WIDTH),
  read: () => readDocumentRatio(), write: (ratio) => writeDocumentRatio(ratio), clear: () => clearDocumentRatio(),
};

/** The state behind one ColumnResizer; `ref` and `style` go on the element that holds the columns. */
export function useColumnResize(column: ResizableColumn) {
  const ref = useRef<HTMLDivElement>(null);
  const [value, setValue] = useState(column.read);
  const style = useMemo(() => (value === null ? {} : column.css(value)) as CSSProperties, [column, value]);
  const handlers = useMemo(() => {
    const measure = (container: HTMLElement): DragStartMetrics => {
      const containerPx = container.getBoundingClientRect().width;
      return { containerPx, startPx: container.querySelector(column.selector)?.getBoundingClientRect().width ?? column.defaultPx(containerPx) };
    };
    // A drag moves the CSS only; React hears about the final size.
    const show = (container: HTMLElement, next: number) => {
      for (const [name, text] of Object.entries(column.css(next))) container.style.setProperty(name, text);
      return next;
    };
    const keep = (container: HTMLElement, next: number) => {
      column.write(show(container, next));
      setValue(next);
    };
    return {
      onDragStart: () => ref.current && measure(ref.current),
      onDragMove: (start, deltaX) => { if (ref.current) show(ref.current, column.dragged(start, deltaX, ref.current)); },
      onDragEnd: (start, deltaX) => { if (ref.current) keep(ref.current, column.dragged(start, deltaX, ref.current)); },
      onKeyboardStep: (action) => {
        if (ref.current === null) return;
        const { startPx, containerPx } = measure(ref.current);
        keep(ref.current, column.stepped(startPx, action, containerPx, ref.current));
      },
      onReset: () => {
        column.clear();
        for (const name of Object.keys(column.css(0))) ref.current?.style.removeProperty(name);
        setValue(null);
      },
    } satisfies Partial<ColumnResizerProps>;
  }, [column]);
  return { ref, value, style, handlers };
}
