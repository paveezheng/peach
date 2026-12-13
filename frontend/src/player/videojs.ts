/* Video.js 10 浏览器模块由本地 vendor 预打包为按需懒加载 chunk：
 * - 首播 MP4/WebM 仅请求 1 个核心 UI chunk（不拉取 90 个散碎 ESM 文件，也不拉取 HLS/DASH 引擎）；
 * - 仅在播放 HLS（.m3u8）或 DASH（.mpd）片源时再按需加载对应引擎 chunk。 */
import type { VideojsFactory } from './types';
import { createV10Player } from './v10-player';
export { ensureDashVideo, ensureHlsVideo } from './videojs-engines';

/** 与 `package.json` 及 `web/vendor/videojs/` 版本同步，供依赖一致性检查与更新脚本核对。 */
export const VIDEOJS = '/vendor/videojs/10.8.0/';

let loader: Promise<VideojsFactory> | null = null;

export function ensureVideojs(): Promise<VideojsFactory> {
  loader ??= import('./videojs-core')
    .then(() => createV10Player)
    .catch((error: unknown) => { loader = null; throw error });
  return loader;
}
