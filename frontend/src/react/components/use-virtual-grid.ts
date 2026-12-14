/* 零依赖窗口行虚拟化：保留真实 CSS Grid 列轨、间距与悬停外扩，仅挂载视口及上下预渲染行，
 * 顶部/底部由 padding-top/padding-bottom 精确撑起滚动高度，并输出确定性行列几何供框选与分页刷新使用。 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from 'react';

export interface VirtualGridOptions {
  count: number;
  /** 仅在尚未测得真实卡片高度前用于估算离屏区块高度。 */
  estimatedRowHeight?: number;
  /** 默认行距（px），实际优先从容器计算样式 `rowGap` 读取。 */
  estimatedGap?: number;
  /** 上下预渲染行数，保证快速滚动和键盘聚焦无白帧。 */
  overscanRows?: number;
  /** 少于该条目数且容器位于视口附近时直接全量渲染，零额外开销。 */
  minVirtualizeCount?: number;
  /** 关闭虚拟化（例如瀑布流分列模式或列表模式）。 */
  disabled?: boolean;
  /** 跨区块共享测量结果（如目录中被竖屏带拆开的多个网格段）。 */
  sharedMetrics?: { columns: number; rowHeight: number; rowGap: number; colWidth: number; colGap: number } | null;
  onMetrics?(metrics: { columns: number; rowHeight: number; rowGap: number; colWidth: number; colGap: number }): void;
  /** 可见逻辑索引范围变动通知（用于 R4 仅重取可见页）。 */
  onVisibleRangeChange?(startIndex: number, endIndex: number): void;
}

export interface VirtualGridMetrics {
  columns: number;
  rowHeight: number;
  rowGap: number;
  colWidth: number;
  colGap: number;
}

export interface VirtualGridBox {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface VirtualGridResult {
  ref: RefObject<HTMLDivElement | null>;
  startIndex: number;
  endIndex: number;
  paddingTop: number;
  paddingBottom: number;
  columns: number;
  singleColumn: boolean;
  isVirtualized: boolean;
  style: CSSProperties | undefined;
  /** 根据容器局部坐标框直接命中逻辑索引（含已滚出 DOM 的离屏行）。 */
  hitIndicesInBox(box: VirtualGridBox): number[];
  /** 将指定逻辑索引滚动入视口，返回目标行相对文档顶部的大致位置。 */
  scrollToIndex(index: number): void;
}

function parseTrackCount(template: string): number {
  if (!template || template === 'none') return 0;
  return template.trim().split(/\s+/).filter(Boolean).length;
}

function parsePx(value: string, fallback: number): number {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : fallback;
}

export function useVirtualGrid(options: VirtualGridOptions): VirtualGridResult {
  const {
    count,
    estimatedRowHeight = 290,
    estimatedGap = 24,
    overscanRows = 2,
    minVirtualizeCount = 36,
    disabled = false,
    sharedMetrics = null,
    onMetrics,
    onVisibleRangeChange,
  } = options;

  const ref = useRef<HTMLDivElement | null>(null);
  const metricsRef = useRef<VirtualGridMetrics>({
    columns: sharedMetrics?.columns || 1,
    rowHeight: sharedMetrics?.rowHeight || 0,
    rowGap: sharedMetrics?.rowGap ?? estimatedGap,
    colWidth: sharedMetrics?.colWidth || 0,
    colGap: sharedMetrics?.colGap ?? estimatedGap,
  });
  const onMetricsRef = useRef(onMetrics);
  onMetricsRef.current = onMetrics;
  const onVisibleRef = useRef(onVisibleRangeChange);
  onVisibleRef.current = onVisibleRangeChange;

  const [state, setState] = useState<{
    startRow: number;
    endRow: number;
    columns: number;
    rowHeight: number;
    rowGap: number;
    active: boolean;
  }>(() => ({
    startRow: 0,
    endRow: Math.max(0, count - 1),
    columns: sharedMetrics?.columns || 1,
    rowHeight: sharedMetrics?.rowHeight || estimatedRowHeight,
    rowGap: sharedMetrics?.rowGap ?? estimatedGap,
    active: false,
  }));

  useLayoutEffect(() => {
    const node = ref.current;
    if (!node || disabled || count === 0) {
      setState(prev => (prev.active || prev.startRow !== 0 || prev.endRow !== Math.max(0, count - 1)
        ? { ...prev, startRow: 0, endRow: Math.max(0, count - 1), active: false }
        : prev));
      return;
    }

    let rafId = 0;
    const measureAndCompute = () => {
      rafId = 0;
      if (!node.isConnected) return;
      const rect = node.getBoundingClientRect();
      const viewportHeight = window.innerHeight || 0;
      const style = getComputedStyle(node);
      const trackCols = parseTrackCount(style.gridTemplateColumns);
      const rowGap = parsePx(style.rowGap, sharedMetrics?.rowGap ?? estimatedGap);
      const colGap = parsePx(style.columnGap, sharedMetrics?.colGap ?? rowGap);

      let columns = trackCols || sharedMetrics?.columns || metricsRef.current.columns || 1;
      let rowHeight = metricsRef.current.rowHeight || sharedMetrics?.rowHeight || 0;
      let colWidth = metricsRef.current.colWidth || sharedMetrics?.colWidth || 0;

      const firstCard = node.firstElementChild as HTMLElement | null;
      if (firstCard) {
        const cardRect = firstCard.getBoundingClientRect();
        if (cardRect.height > 0) rowHeight = Math.ceil(cardRect.height);
        if (cardRect.width > 0) {
          colWidth = cardRect.width;
          if (!trackCols && rect.width > 0) {
            columns = Math.max(1, Math.floor((rect.width + colGap + 1) / (cardRect.width + colGap)));
          }
        }
      } else if (rect.width > 0 && columns > 0) {
        colWidth = Math.max(0, (rect.width - colGap * (columns - 1)) / columns);
      }

      const hasRealLayout = rect.width > 0 && viewportHeight > 0 && (rowHeight > 0 || (sharedMetrics?.rowHeight ?? 0) > 0);
      const effectiveRowHeight = rowHeight > 0 ? rowHeight : (sharedMetrics?.rowHeight || estimatedRowHeight);
      const nextMetrics: VirtualGridMetrics = { columns, rowHeight: rowHeight > 0 ? rowHeight : (sharedMetrics?.rowHeight || 0), rowGap, colWidth, colGap };
      if (
        nextMetrics.columns !== metricsRef.current.columns
        || nextMetrics.rowHeight !== metricsRef.current.rowHeight
        || nextMetrics.rowGap !== metricsRef.current.rowGap
        || Math.abs(nextMetrics.colWidth - metricsRef.current.colWidth) > 1
      ) {
        metricsRef.current = nextMetrics;
        if (nextMetrics.rowHeight > 0) onMetricsRef.current?.(nextMetrics);
      }

      const totalRows = Math.ceil(count / columns);
      if (!hasRealLayout || totalRows === 0) {
        setState(prev => (prev.active || prev.columns !== columns || prev.endRow !== Math.max(0, totalRows - 1)
          ? { startRow: 0, endRow: Math.max(0, totalRows - 1), columns, rowHeight: effectiveRowHeight, rowGap, active: false }
          : prev));
        return;
      }

      const rowStride = effectiveRowHeight + rowGap;
      const overscanPx = overscanRows * rowStride;
      const totalHeight = totalRows * rowStride - rowGap;

      // 当条目数很少且区块与视口相交时直接全量挂载；远在视口外的区块仍整块卸载以节省 DOM。
      const fullyAbove = rect.top + totalHeight < -overscanPx;
      const fullyBelow = rect.top > viewportHeight + overscanPx;
      if (fullyAbove || fullyBelow) {
        setState(prev => (prev.active && prev.startRow === 0 && prev.endRow === -1 && prev.columns === columns && prev.rowHeight === effectiveRowHeight
          ? prev
          : { startRow: 0, endRow: -1, columns, rowHeight: effectiveRowHeight, rowGap, active: true }));
        return;
      }

      if (count <= minVirtualizeCount && !sharedMetrics) {
        setState(prev => (!prev.active && prev.columns === columns && prev.endRow === totalRows - 1
          ? prev
          : { startRow: 0, endRow: totalRows - 1, columns, rowHeight: effectiveRowHeight, rowGap, active: false }));
        return;
      }

      const visibleTop = Math.max(0, -rect.top);
      const visibleBottom = Math.min(totalHeight, viewportHeight - rect.top);
      const startRow = Math.max(0, Math.floor(visibleTop / rowStride) - overscanRows);
      const endRow = Math.min(totalRows - 1, Math.ceil(visibleBottom / rowStride) + overscanRows);

      setState(prev => (
        prev.active
        && prev.startRow === startRow
        && prev.endRow === endRow
        && prev.columns === columns
        && prev.rowHeight === effectiveRowHeight
        && prev.rowGap === rowGap
          ? prev
          : { startRow, endRow, columns, rowHeight: effectiveRowHeight, rowGap, active: true }
      ));
    };

    const schedule = () => {
      if (!rafId) rafId = requestAnimationFrame(measureAndCompute);
    };

    const observer = new ResizeObserver(schedule);
    observer.observe(node);
    window.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', schedule, { passive: true });
    measureAndCompute();

    return () => {
      cancelAnimationFrame(rafId);
      observer.disconnect();
      window.removeEventListener('scroll', schedule);
      window.removeEventListener('resize', schedule);
    };
  }, [count, disabled, estimatedGap, estimatedRowHeight, minVirtualizeCount, overscanRows, sharedMetrics?.columns, sharedMetrics?.rowHeight, sharedMetrics?.rowGap]);

  const columns = Math.max(1, state.columns);
  const totalRows = Math.ceil(count / columns);
  const rowStride = state.rowHeight + state.rowGap;

  let startIndex = 0;
  let endIndex = count;
  let paddingTop = 0;
  let paddingBottom = 0;

  if (state.active && !disabled && totalRows > 0) {
    if (state.endRow < state.startRow) {
      startIndex = 0;
      endIndex = 0;
      paddingTop = Math.max(0, totalRows * rowStride - state.rowGap);
      paddingBottom = 0;
    } else {
      const clampedStart = Math.max(0, Math.min(state.startRow, totalRows - 1));
      const clampedEnd = Math.max(clampedStart, Math.min(state.endRow, totalRows - 1));
      startIndex = clampedStart * columns;
      endIndex = Math.min(count, (clampedEnd + 1) * columns);
      paddingTop = clampedStart * rowStride;
      paddingBottom = Math.max(0, (totalRows - 1 - clampedEnd) * rowStride);
    }
  }

  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return;
    if (disabled || (!paddingTop && !paddingBottom)) {
      node.style.paddingTop = '';
      node.style.paddingBottom = '';
      return;
    }
    node.style.paddingTop = paddingTop ? `${paddingTop}px` : '';
    node.style.paddingBottom = paddingBottom ? `${paddingBottom}px` : '';
    return () => {
      node.style.paddingTop = '';
      node.style.paddingBottom = '';
    };
  }, [disabled, paddingTop, paddingBottom]);

  useEffect(() => {
    if (endIndex > startIndex) onVisibleRef.current?.(startIndex, endIndex);
  }, [startIndex, endIndex]);

  const hitIndicesInBox = useCallback((box: VirtualGridBox): number[] => {
    const m = metricsRef.current;
    const cols = Math.max(1, m.columns);
    const height = m.rowHeight || state.rowHeight;
    const strideY = height + m.rowGap;
    if (strideY <= 0 || count === 0) return [];
    const nodeWidth = ref.current?.getBoundingClientRect().width || 0;
    const colW = m.colWidth || (nodeWidth > 0 ? (nodeWidth - m.colGap * (cols - 1)) / cols : 0);
    const strideX = colW + m.colGap;
    if (strideX <= 0) return [];
    const rows = Math.ceil(count / cols);
    const firstRow = Math.max(0, Math.floor(box.top / strideY));
    const lastRow = Math.min(rows - 1, Math.floor(box.bottom / strideY));
    const firstCol = Math.max(0, Math.floor(box.left / strideX));
    const lastCol = Math.min(cols - 1, Math.floor(box.right / strideX));
    const hits: number[] = [];
    for (let r = firstRow; r <= lastRow; r++) {
      const itemTop = r * strideY;
      const itemBottom = itemTop + height;
      if (itemBottom <= box.top || itemTop >= box.bottom) continue;
      for (let c = firstCol; c <= lastCol; c++) {
        const index = r * cols + c;
        if (index >= count) break;
        const itemLeft = c * strideX;
        const itemRight = itemLeft + colW;
        if (itemRight > box.left && itemLeft < box.right) hits.push(index);
      }
    }
    return hits;
  }, [count, state.rowHeight]);

  const scrollToIndex = useCallback((index: number) => {
    const node = ref.current;
    if (!node || index < 0 || index >= count) return;
    const cols = Math.max(1, metricsRef.current.columns);
    const row = Math.floor(index / cols);
    const stride = (metricsRef.current.rowHeight || state.rowHeight) + metricsRef.current.rowGap;
    const docTop = window.scrollY + node.getBoundingClientRect().top + row * stride;
    window.scrollTo({ top: Math.max(0, docTop - 120), behavior: 'instant' });
  }, [count, state.rowHeight]);

  const style: CSSProperties | undefined = paddingTop || paddingBottom
    ? { paddingTop: paddingTop ? `${paddingTop}px` : undefined, paddingBottom: paddingBottom ? `${paddingBottom}px` : undefined }
    : undefined;

  return {
    ref,
    startIndex,
    endIndex,
    paddingTop,
    paddingBottom,
    columns,
    singleColumn: columns === 1,
    isVirtualized: state.active,
    style,
    hitIndicesInBox,
    scrollToIndex,
  };
}
