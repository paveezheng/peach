import { useSyncExternalStore } from 'react';

/* 卡片密度由外观层写在 `<body data-density>` 上（`appearance/density.ts`），顶栏那颗键一按就换。
 * 模块级单例观察者供所有订阅方共享，避免每张回收站卡片各自创建一条 MutationObserver。 */
const listeners = new Set<() => void>();
let observer: MutationObserver | null = null;

function subscribe(notify: () => void) {
  listeners.add(notify);
  if (!observer && typeof MutationObserver !== 'undefined') {
    observer = new MutationObserver(() => {
      for (const listener of [...listeners]) listener();
    });
    observer.observe(document.body, { attributes: true, attributeFilter: ['data-density'] });
  }
  return () => {
    listeners.delete(notify);
    if (!listeners.size && observer) {
      observer.disconnect();
      observer = null;
    }
  };
}
const dense = () => document.body.dataset.density === 'dense';

/** 现在是不是紧凑档：卡上的动作键跟着换小一档。 */
export const useDense = () => useSyncExternalStore(subscribe, dense, () => false);
