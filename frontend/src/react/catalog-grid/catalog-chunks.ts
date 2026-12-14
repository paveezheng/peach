/* 目录网格里的重视图（全屏视频墙与数据表列表）按需拆包：卡片视图不拖入 `motion/react` 与 `@tanstack/react-table`。 */
import { routeChunk } from '../router/route-chunk';

export const videoWallChunk = routeChunk(() => import('../video-wall/video-wall'));
export const catalogListChunk = routeChunk(() => import('./catalog-list-page'));
