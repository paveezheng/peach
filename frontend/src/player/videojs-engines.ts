/* Video.js 10 媒体引擎按需加载器：独立叶子模块，避免与 v10-player.ts 产生循环依赖。 */

let hlsLoader: Promise<void> | null = null;
let dashLoader: Promise<void> | null = null;

export function ensureHlsVideo(): Promise<void> {
  if (typeof customElements !== 'undefined' && customElements.get('hlsjs-video')) return Promise.resolve();
  hlsLoader ??= import('./videojs-hls')
    .then(() => undefined)
    .catch((error: unknown) => { hlsLoader = null; throw error });
  return hlsLoader;
}

export function ensureDashVideo(): Promise<void> {
  if (typeof customElements !== 'undefined' && customElements.get('dash-video')) return Promise.resolve();
  dashLoader ??= import('./videojs-dash')
    .then(() => undefined)
    .catch((error: unknown) => { dashLoader = null; throw error });
  return dashLoader;
}
