/* 每一棵 React 根外面的那两层：共享 QueryClient 与弹出层容器。
 *
 * 路由树的根（`router/router.tsx`）包这一份，页面、页面内组件与常驻组件（舞台在内）都画在这棵树里：舞台里的两座
 * 详情和目录网格读同一个缓存，从列表点进详情时卡片已经在缓存里。
 * `MotionConfig reducedMotion="user"` 下沉到实际使用 `motion/react` 的惰性图表、视频墙与批量条模块，
 * 避免把 `motion/react` 运行时静态打进首页主入口。 */
import type { ReactNode } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { UNSAFE_PortalProvider } from 'react-aria';

import { queryClient } from './query';

/* Popover 这类弹出层由 React Aria 渲染到挂载容器外面。落在 `body` 上就出了 `.peach-react`
 * 的作用域：token 读到的是 `board.css` 的值，Preflight 也管不到。所有 React 根的弹出层都进
 * `body` 末尾这一个同样带 `.peach-react` 的容器。 */
let overlays: HTMLElement | null = null;
function overlayContainer(): HTMLElement {
  if (!overlays?.isConnected) {
    overlays = document.createElement('div');
    overlays.className = 'peach-react';
    overlays.dataset.reactOverlays = '';
    document.body.append(overlays);
  }
  return overlays;
}

/* 所有 React 根共用一个 QueryClient（ADR-0031）：页面级 `prefetch` 写进去的首屏，
 * 组件挂上去就直接读到，同一份数据不会因为挂在哪棵根上而各取一次。 */
export function Providers({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={queryClient}>
      <UNSAFE_PortalProvider getContainer={overlayContainer}>{children}</UNSAFE_PortalProvider>
    </QueryClientProvider>
  );
}
