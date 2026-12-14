import { useLayoutEffect } from 'react';

/** 目录栏的吸顶边界跟随首页筛选浮层的实际高度；自定义属性只写入目录树宿主，避免触发布局全树样式重算。 */
export function useFolderStickyOffset(active: boolean, target?: HTMLElement) {
  useLayoutEffect(() => {
    if (!active) return;
    const host = target ? document.getElementById('index') : document.getElementById('catalogFilter');
    let observed: Element | null = null;
    let frame = 0;
    let lastTree: HTMLElement | null = null;
    let lastOffset = NaN;
    let lastAvailable = NaN;
    let cachedBottomPadding = 0;
    const readBottomPadding = () => {
      const main = document.getElementById('main');
      cachedBottomPadding = main ? parseFloat(getComputedStyle(main).paddingBottom) || 0 : 0;
    };
    const clearTreeVars = (tree: HTMLElement | null) => {
      if (!tree) return;
      tree.style.removeProperty('--folder-sticky-top');
      tree.style.removeProperty('--folder-available-height');
    };
    const resize = new ResizeObserver(() => schedule());
    const measure = () => {
      frame = 0;
      const filter = host?.querySelector<HTMLElement>('[data-catalog-frame],[data-entity-filter-glass]') ?? null;
      if (filter !== observed) {
        resize.disconnect();
        observed = filter;
        if (filter) resize.observe(filter);
      }
      const tree = target ?? document.getElementById('catalogFoldersTree');
      // 阶段 1（纯读）：集中完成所有几何与样式读取，消除滚动帧内写后读同步回流。
      const top = filter ? parseFloat(getComputedStyle(filter).top) :
        parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--topH'));
      const filterHeight = filter?.getBoundingClientRect().height ?? 0;
      const offset = Math.round((Number.isFinite(top) ? top : 0) + filterHeight + 16);
      const treeTop = tree?.getBoundingClientRect().top ?? offset;
      const viewport = window.visualViewport;
      const bottom = viewport ? viewport.offsetTop + viewport.height : innerHeight;
      const noticeTop = document.querySelector('[data-demo-notice]')?.getBoundingClientRect().top;
      const edge = Math.min(bottom - cachedBottomPadding, noticeTop ?? bottom);
      const available = Math.round(Math.max(0, edge - Math.max(treeTop, offset) - 16));
      // 阶段 2（纯写）：仅在整数像素值变化或宿主切换时写局部目录树宿主。
      if (tree !== lastTree) {
        clearTreeVars(lastTree);
        lastTree = tree;
        lastOffset = NaN;
        lastAvailable = NaN;
      }
      if (!tree) return;
      if (offset !== lastOffset) {
        lastOffset = offset;
        tree.style.setProperty('--folder-sticky-top', `${offset}px`);
      }
      if (available !== lastAvailable) {
        lastAvailable = available;
        tree.style.setProperty('--folder-available-height', `${available}px`);
      }
    };
    const schedule = () => { if (!frame) frame = requestAnimationFrame(measure) };
    const onResize = () => { readBottomPadding(); schedule(); };
    const mutation = new MutationObserver(schedule);
    if (host) mutation.observe(host, { childList: true, subtree: true });
    addEventListener('resize', onResize);
    addEventListener('scroll', schedule, { passive: true });
    window.visualViewport?.addEventListener('resize', onResize);
    window.visualViewport?.addEventListener('scroll', schedule);
    readBottomPadding();
    measure();
    return () => {
      resize.disconnect();
      mutation.disconnect();
      cancelAnimationFrame(frame);
      removeEventListener('resize', onResize);
      removeEventListener('scroll', schedule);
      window.visualViewport?.removeEventListener('resize', onResize);
      window.visualViewport?.removeEventListener('scroll', schedule);
      clearTreeVars(lastTree);
      lastTree = null;
    };
  }, [active, target]);
}
