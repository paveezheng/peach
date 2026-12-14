/* 重型常驻表面按需拆包：播放器舞台、沉浸连播、设置面板与多选批量条不打进首页主入口。 */
import { ensureNamespaces } from '../../i18n';
import { routeChunk } from './route-chunk';

export const stageChunk = routeChunk(async () => {
  await ensureNamespaces(['server']);
  return import('../stage/stage');
});

export const immerseChunk = routeChunk(() => import('../immerse/immerse-island'));

export const settingsPanelChunk = routeChunk(async () => {
  await ensureNamespaces(['server']);
  return import('../settings-panel/settings-panel');
});

export const batchDockChunk = routeChunk(() => import('../batch-dock/batch-dock-island'));

export function preloadStageChunk(): void {
  if (!stageChunk.loaded()) void stageChunk.preload().catch(() => {});
}
