/* 细粒度多选外部 store：单张卡片按 id 订阅选中态，勾选一张卡只唤醒这一张卡与批量浮条，
 * 不重渲染整面目录网格，也不触发整表重建。同时保存逻辑卡片顺序供虚拟滚动下 Shift 连选使用。 */
import { useCallback, useSyncExternalStore } from 'react';

export type SelectionKind = 'catalog' | 'follow';

/** 壳推给 React 网格的哨兵集合：卡片据此改走细粒度 store，独立单测直接传 Set 时沿用 props.selected。 */
export const SELECTION_STORE_SET: ReadonlySet<number> = Object.freeze(new Set<number>());

interface SelectionSnapshot {
  catalog: ReadonlySet<number>;
  follow: ReadonlySet<number>;
  selectMode: boolean;
  dockCount: number;
  catalogVersion: number;
  followVersion: number;
}

let snapshot: SelectionSnapshot = {
  catalog: new Set<number>(),
  follow: new Set<number>(),
  selectMode: false,
  dockCount: 0,
  catalogVersion: 0,
  followVersion: 0,
};

const cardListeners: Record<SelectionKind, Map<number, Set<() => void>>> = {
  catalog: new Map(),
  follow: new Map(),
};
const setListeners: Record<SelectionKind, Set<() => void>> = {
  catalog: new Set(),
  follow: new Set(),
};
const modeListeners = new Set<() => void>();
const logicalOrder: Record<SelectionKind, readonly number[]> = {
  catalog: [],
  follow: [],
};

function notifyIds(kind: SelectionKind, changed: readonly number[]): void {
  const bucket = cardListeners[kind];
  for (const id of changed) {
    const listeners = bucket.get(id);
    if (!listeners) continue;
    for (const listener of [...listeners]) listener();
  }
}

function diffSets(before: ReadonlySet<number>, after: ReadonlySet<number>): number[] {
  const changed: number[] = [];
  for (const id of before) if (!after.has(id)) changed.push(id);
  for (const id of after) if (!before.has(id)) changed.push(id);
  return changed;
}

/** 由 selection 控制器同步最新快照，仅通知发生变化的卡片 id 与必要监听者。 */
export function syncSelectionSnapshot(next: {
  selected: ReadonlySet<number>;
  followSelected: ReadonlySet<number>;
  selectMode: boolean;
  dockCount: number;
}): void {
  const catalogCopy = new Set(next.selected);
  const followCopy = new Set(next.followSelected);
  const catalogChanged = diffSets(snapshot.catalog, catalogCopy);
  const followChanged = diffSets(snapshot.follow, followCopy);
  const modeChanged = snapshot.selectMode !== next.selectMode || snapshot.dockCount !== next.dockCount;

  snapshot = {
    catalog: catalogCopy,
    follow: followCopy,
    selectMode: next.selectMode,
    dockCount: next.dockCount,
    catalogVersion: catalogChanged.length ? snapshot.catalogVersion + 1 : snapshot.catalogVersion,
    followVersion: followChanged.length ? snapshot.followVersion + 1 : snapshot.followVersion,
  };

  if (catalogChanged.length) {
    notifyIds('catalog', catalogChanged);
    for (const listener of [...setListeners.catalog]) listener();
  }
  if (followChanged.length) {
    notifyIds('follow', followChanged);
    for (const listener of [...setListeners.follow]) listener();
  }
  if (modeChanged) {
    for (const listener of [...modeListeners]) listener();
  }
}

/** 仅同步当前选中集合与多选模式（页面初始挂载使用 `SELECTION_STORE_SET` 前保证 store 与壳状态一致）。 */
export function syncSelectionSets(next: {
  selected: ReadonlySet<number>;
  followSelected: ReadonlySet<number>;
  selectMode: boolean;
}): void {
  syncSelectionSnapshot({ ...next, dockCount: snapshot.dockCount });
}

/** 登记当前视图的逻辑条目顺序（用于虚拟化后跨未挂载行的 Shift 连选）。 */
export function setLogicalCardOrder(kind: SelectionKind, ids: readonly number[]): void {
  logicalOrder[kind] = ids;
}

/** 读取已登记的逻辑条目顺序；无登记时返回 null 让调用方回退 DOM 扫描。 */
export function getLogicalCardOrder(kind: SelectionKind): readonly number[] | null {
  return logicalOrder[kind].length ? logicalOrder[kind] : null;
}

export function isSelectedInStore(id: number, kind: SelectionKind = 'catalog'): boolean {
  return snapshot[kind].has(id);
}

export function getSelectionSet(kind: SelectionKind = 'catalog'): ReadonlySet<number> {
  return snapshot[kind];
}

export function resetSelectionStoreForTests(): void {
  snapshot = {
    catalog: new Set<number>(),
    follow: new Set<number>(),
    selectMode: false,
    dockCount: 0,
    catalogVersion: 0,
    followVersion: 0,
  };
  logicalOrder.catalog = [];
  logicalOrder.follow = [];
}

/** 单张卡片按 id 订阅选中态。未传 controlledFallback（即走 store 模式）时只在本 id 翻转时重渲染。 */
export function useCardSelected(id: number, controlledFallback?: boolean, kind: SelectionKind = 'catalog'): boolean {
  const controlled = controlledFallback !== undefined;
  const subscribe = useCallback((listener: () => void) => {
    if (controlled) return () => {};
    const bucket = cardListeners[kind];
    let set = bucket.get(id);
    if (!set) {
      set = new Set();
      bucket.set(id, set);
    }
    set.add(listener);
    return () => {
      set?.delete(listener);
      if (set && !set.size) bucket.delete(id);
    };
  }, [controlled, id, kind]);
  const getSnapshot = () => (controlled ? Boolean(controlledFallback) : snapshot[kind].has(id));
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
}

/** 列表/表格页在 store 模式下订阅集合引用，普通单测直接沿用传入的 props.selected。 */
export function useSelectionSet(
  propSet: ReadonlySet<number>,
  kind: SelectionKind = 'catalog',
): ReadonlySet<number> {
  const fromStore = propSet === SELECTION_STORE_SET;
  const subscribe = useCallback((listener: () => void) => {
    if (!fromStore) return () => {};
    setListeners[kind].add(listener);
    return () => { setListeners[kind].delete(listener) };
  }, [fromStore, kind]);
  const getSnapshot = () => (fromStore ? snapshot[kind] : propSet);
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
}

const subscribeMode = (listener: () => void) => {
  modeListeners.add(listener);
  return () => { modeListeners.delete(listener) };
};

export function useSelectMode(): boolean {
  return useSyncExternalStore(subscribeMode, () => snapshot.selectMode, () => false);
}

export function useSelectionCount(): number {
  return useSyncExternalStore(subscribeMode, () => snapshot.dockCount, () => 0);
}
