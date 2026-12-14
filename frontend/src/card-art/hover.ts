/* 卡片悬停预览：只有本地文件拉真视频。115 / PikPak 等远端源只扫本地接触印相，避免页面移除后
 * 继续下载或填满缓存。
 *
 * 卡片有两种：壳拼的 `.card`，和 React 网格里的 `[data-media-card]`／`[data-mix-card]`。
 * 悬停态写在卡上的 `data-previewing`／`data-longhover`：卡的类名归 React 管，壳不往上加。
 *
 * 要不要起预览，判据在壳里（预览开关、多选、遮挡、悬停延时设置），由 `configureHoverPreview` 以取值函数
 * 交进来：延时在计时器里还要再读一次，设置中途改了，下一拍读到的就是新值，所以不能抄一份
 * 快照。没配置时按「不拦、不延时」处理。 */

/** 起预览前要问壳的几件事。都是取值函数，每次用时现读。 */
export interface HoverPreviewConfig {
  /** 设置「卡片悬停时播放视频预览」（#170）：关掉后悬停只显示静态图，不发 `/stream`，也不扫接触印相。 */
  enabled?(): boolean;
  /** 多选模式开着：这时不起预览。 */
  selecting(): boolean;
  /** 遮挡开着：这时不起预览，已经排上的那一段到点也不放。 */
  censored(): boolean;
  /** 停够多少秒进入「长悬停」（倒计时走完、三颗快退快进出现）；0 是关掉。 */
  delaySeconds(): number;
}

/** 卡片上那几个要用到的字段。 */
export interface HoverItem { id: number; location?: string; cost?: string; has_thumb?: boolean }

type HoverCard = HTMLElement & { _stopHover?: () => void; _hoverEvents?: AbortController };
type HoverVideo = HTMLVideoElement & { _hop?: ReturnType<typeof setInterval> };

const HOVER_CARDS = '.card,[data-media-card],[data-mix-card]';
const activeHoverCards = new Set<HoverCard>();

let config: HoverPreviewConfig = { selecting: () => false, censored: () => false, delaySeconds: () => 0 };
const disabled = () => config.enabled?.() === false;

export function configureHoverPreview(next: HoverPreviewConfig): void {
  config = next;
}

const scrolling = () => !!(window as Window & { __scrolling?: unknown }).__scrolling;

/** 收掉 `root` 下所有悬停预览，`except` 那张卡留着。无活动预览时按实时类索引 O(1) 返回，避免滚动全树扫描。 */
export function releaseHoverPreviews(root: ParentNode | null = document, except: Element | null = null): void {
  if (!root) return;
  if (activeHoverCards.size) {
    for (const card of [...activeHoverCards]) {
      if (card === except) continue;
      if (root === document || (root instanceof Node && root.contains(card))) {
        card._stopHover?.();
      }
    }
  }
  const withByClass = root as ParentNode & { getElementsByClassName?: (name: string) => HTMLCollectionOf<Element> };
  const videos = withByClass.getElementsByClassName
    ? withByClass.getElementsByClassName('hv')
    : root.querySelectorAll?.('video.hv');
  if (videos?.length) {
    for (const node of [...videos]) {
      if (node.tagName !== 'VIDEO') continue;
      const v = node as HoverVideo;
      if (v.closest(HOVER_CARDS) === except) continue;
      if (v._hop) clearInterval(v._hop); v.pause(); v.removeAttribute('src'); v.load(); v.remove();
    }
  }
  // 远端源那一层和视频同样要兜一遍：卡片被重画过的话，旧元素上的 `_stopHover`
  // 已经跟着旧 DOM 走了，只靠上面那轮回调收不到它留在画面上的扫视图。
  const frames = withByClass.getElementsByClassName
    ? withByClass.getElementsByClassName('ui-hvframes')
    : root.querySelectorAll?.('img.ui-hvframes');
  if (frames?.length) {
    for (const im of [...frames]) {
      if (im.tagName !== 'IMG') continue;
      if (im.closest(HOVER_CARDS) === except) continue;
      im.removeAttribute('src'); im.remove();
    }
  }
}

/** 一张卡要拆下来之前：它自己正在放的那一段和它里面所有预览一起收掉。 */
export function releaseHover(card: HTMLElement): void {
  (card as HoverCard)._stopHover?.();
  releaseHoverPreviews(card);
}

export function setHoverState(el: HTMLElement, name: 'previewing' | 'longhover', on: boolean): void {
  if (on) el.dataset[name] = ''; else delete el.dataset[name];
}

const isCardPreviewTarget = (el: HTMLElement, target: EventTarget | null) =>
  target instanceof Element && el.contains(target)
  && !target.closest('[data-media-meta] :is(a[href], button):not([data-media-title], [data-open])');

const supportsObjectViewBox = (): boolean =>
  typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && CSS.supports('object-view-box', 'inset(0%)');

function spriteInset(cell: number): string {
  const row = Math.floor(cell / 3);
  const col = cell % 3;
  const top = ((row * 100) / 3).toFixed(4);
  const bottom = (((2 - row) * 100) / 3).toFixed(4);
  const left = ((col * 100) / 3).toFixed(4);
  const right = (((2 - col) * 100) / 3).toFixed(4);
  return `inset(${top}% ${right}% ${bottom}% ${left}%)`;
}

interface HoverSession {
  start(): void;
  stop(): void;
}

/** 创建单张卡的悬停预览会话（供逐卡 wireHover 与容器级委托 wireHoverContainer 共享）。 */
function createHoverSession(el: HTMLElement, it: HoverItem): HoverSession | null {
  const card = el as HoverCard;
  const pic = el.querySelector('[data-media-pic]');
  if (!pic) return null;
  const previewVideo = it.location === 'local' && it.cost !== 'metered';
  el.dataset.hoverMode = previewVideo ? 'video' : 'frames';
  let longTimer: ReturnType<typeof setTimeout> | undefined;
  const armLong = () => {
    clearTimeout(longTimer); if (!config.delaySeconds()) return; setHoverState(el, 'previewing', true);
    longTimer = setTimeout(() => { if (config.delaySeconds()) setHoverState(el, 'longhover', true); }, config.delaySeconds() * 1000);
  };
  const clearLong = () => { clearTimeout(longTimer); setHoverState(el, 'previewing', false); setHoverState(el, 'longhover', false); };

  if (!previewVideo) {        // 远端或计费来源只使用已有的接触印相。
    if (!it.has_thumb) return null;        // 没有接触印相就没有可扫的格子
    let timer: ReturnType<typeof setTimeout> | undefined;
    let t: ReturnType<typeof setInterval> | undefined;
    let i = 4, layer: HTMLImageElement | null = null, preload: HTMLImageElement | null = null, loading = false;
    const cancelPreload = () => {
      if (!preload) return;
      preload.onload = null; preload.onerror = null;
      preload.removeAttribute('src'); preload.src = '';
      preload = null;
    };
    const startPosterFallback = (pending: HTMLImageElement) => {
      pending.style.removeProperty('object-view-box');
      delete pending.dataset.hoverSprite;
      let handled = false;
      pending.addEventListener('load', () => {
        if (layer !== pending || handled) return;
        handled = true;
        pending.hidden = false; armLong();
        clearInterval(t);
        t = setInterval(() => {
          if (layer !== pending || loading || scrolling()) return;
          const next = (i + 1) % 9, pre = new Image();
          preload = pre; loading = true;
          pre.onload = () => {
            if (preload === pre) preload = null;
            if (layer === pending) { layer.src = pre.src; i = next; }
            loading = false;
          };
          pre.onerror = () => {
            if (preload === pre) preload = null;
            loading = false;
          };
          pre.src = `/poster?id=${it.id}&c=${next}`;
        }, 430);
      }, { once: true });
      pending.addEventListener('error', () => { if (layer === pending) stop() }, { once: true });
      pending.src = `/poster?id=${it.id}&c=${i}`;
    };
    const start = () => {
      if (disabled() || config.selecting() || config.censored() || scrolling()) return;
      clearTimeout(timer);
      timer = setTimeout(() => {
        timer = undefined;
        if (disabled() || config.selecting() || config.censored() || scrolling() || layer) return;
        releaseHoverPreviews(document, el);   // 同一时间只保留一个预览，避免远端滑过打满 HTTP/1.1 连接池
        layer = document.createElement('img');
        layer.className = 'ui-hvframes'; layer.alt = ''; layer.decoding = 'async';
        const pending = layer;
        pending.hidden = true;
        pic.appendChild(layer);
        // 支持 object-view-box 时直接复用单张 3×3 接触印相 /thumb?id=X，9 次请求缩为 1 次、步进零网络开销；
        // 不支持或 /thumb 失败时无缝退回单格 /poster?id=X&c=i。
        if (supportsObjectViewBox()) {
          pending.dataset.hoverSprite = '3x3';
          pending.style.setProperty('object-view-box', spriteInset(i));
          pending.addEventListener('load', () => {
            if (layer !== pending) return;
            pending.hidden = false; armLong();
            clearInterval(t);
            t = setInterval(() => {
              if (layer !== pending || scrolling()) return;
              i = (i + 1) % 9;
              pending.style.setProperty('object-view-box', spriteInset(i));
            }, 430);
          }, { once: true });
          pending.addEventListener('error', () => {
            if (layer !== pending) return;
            startPosterFallback(pending);
          }, { once: true });
          pending.src = `/thumb?id=${it.id}`;
        } else {
          startPosterFallback(pending);
        }
      }, 340);                         // 340ms 防抖，与本地视频一致，滑过网格不发请求
    };
    const stop = () => {
      clearLong();
      clearTimeout(timer); timer = undefined;
      clearInterval(t); t = undefined;
      loading = false;
      cancelPreload();
      if (layer) { layer.removeAttribute('src'); layer.src = ''; layer.remove(); layer = null; }
      i = 4;
    };
    return {
      start() { activeHoverCards.add(card); card._stopHover = () => { activeHoverCards.delete(card); stop() }; start() },
      stop() { activeHoverCards.delete(card); stop() },
    };
  }

  let timer: ReturnType<typeof setTimeout> | undefined, v: HoverVideo | null = null;
  const start = () => {
    if (disabled() || config.selecting() || config.censored() || scrolling()) return;   // 关了预览、多选、遮挡或滚动中不启动
    timer = setTimeout(() => {
      if (disabled() || scrolling() || config.censored()) return;
      releaseHoverPreviews(document, el);   // 同一时间只保留一个本地视频预览
      const video = document.createElement('video') as HoverVideo;
      v = video;
      video.className = 'hv'; video.muted = true; video.playsInline = true; video.loop = true; video.preload = 'metadata';
      const SEG = [0.08, 0.22, 0.36, 0.50, 0.64, 0.78, 0.90];
      let si = 0;
      let usingStreamFallback = false;
      const seek = () => { try { video.currentTime = (video.duration || 0) * (SEG[si] ?? 0); } catch { /* 元数据还没到 */ } };
      const bindStreamPlayback = () => {
        usingStreamFallback = true;
        video.dataset.hoverSource = 'stream';
        video.src = '/stream?id=' + it.id;
        video.addEventListener('loadedmetadata', () => { if (v === video) seek() }, { once: true });
        video.addEventListener('loadeddata', () => {
          if (v !== video) return;
          const reveal = () => {
            if (v !== video) return;
            video.classList.add('on'); video.dataset.playing = ''; armLong();
          };
          if (video.requestVideoFrameCallback) video.requestVideoFrameCallback(reveal);
          else video.addEventListener('playing', reveal, { once: true });
          if (video._hop) clearInterval(video._hop);
          video._hop = setInterval(() => { si = (si + 1) % SEG.length; seek(); }, 1400);
        }, { once: true });
        video.load();
        video.play().catch(() => {});
      };
      // 优先请求 480px 9.8s 预切悬停片（/hover-preview?id=X，~400KB、零随机寻道）；
      // 尚未生成（202/404）或播放失败时无缝退回 /stream?id=X 的 7 段寻道预览。
      video.dataset.hoverSource = 'preview';
      video.src = '/hover-preview?id=' + it.id;
      video.addEventListener('loadeddata', () => {
        if (v !== video || usingStreamFallback) return;
        const reveal = () => {
          if (v !== video || usingStreamFallback) return;
          video.classList.add('on'); video.dataset.playing = ''; armLong();
        };
        if (video.requestVideoFrameCallback) video.requestVideoFrameCallback(reveal);
        else video.addEventListener('playing', reveal, { once: true });
      }, { once: true });
      video.addEventListener('error', () => {
        if (v !== video || usingStreamFallback) return;
        bindStreamPlayback();
      }, { once: true });
      pic.appendChild(video); video.play().catch(() => {});
    }, 340);                         // 340ms 防抖，鼠标划过不触发
  };
  const stop = () => {
    clearLong();
    clearTimeout(timer); timer = undefined;
    if (v) { if (v._hop) clearInterval(v._hop); v.pause(); v.removeAttribute('src'); v.load(); v.remove(); v = null; }
  };
  return {
    start() { activeHoverCards.add(card); card._stopHover = () => { activeHoverCards.delete(card); stop() }; start() },
    stop() { activeHoverCards.delete(card); stop() },
  };
}

/** 容器级悬停预览委托：整面网格只挂一组 mouseover/mouseleave 监听，每张卡不再各自创建 AbortController。 */
export function wireHoverContainer(
  container: HTMLElement,
  lookup: (card: HTMLElement) => HoverItem | null | undefined,
): () => void {
  const events = new AbortController();
  let activeCard: HTMLElement | null = null;
  let activeSession: HoverSession | null = null;

  const stopActive = () => {
    activeSession?.stop();
    activeSession = null;
    activeCard = null;
  };

  container.addEventListener('mouseover', event => {
    const target = event.target instanceof Element ? event.target : null;
    const card = target?.closest<HTMLElement>('[data-media-card]') ?? null;
    if (!card || !container.contains(card)) {
      if (activeCard) stopActive();
      return;
    }
    const inPreview = isCardPreviewTarget(card, target);
    if (card === activeCard) {
      if (!inPreview) stopActive();
      return;
    }
    stopActive();
    if (!inPreview) return;
    const item = lookup(card);
    if (!item) return;
    const session = createHoverSession(card, item);
    if (!session) return;
    activeCard = card;
    activeSession = session;
    session.start();
  }, { signal: events.signal });

  container.addEventListener('mouseout', event => {
    if (!activeCard) return;
    const related = event.relatedTarget;
    if (related instanceof Node && activeCard.contains(related) && isCardPreviewTarget(activeCard, related)) return;
    stopActive();
  }, { signal: events.signal });

  container.addEventListener('mouseleave', stopActive, { signal: events.signal });

  return () => {
    events.abort();
    stopActive();
  };
}

/** 给一张卡挂上悬停预览。画面格是卡里的 `[data-media-pic]`，没有就不挂。 */
export function wireHover(el: HTMLElement, it: HoverItem): void {
  const card = el as HoverCard;
  card._hoverEvents?.abort(); card._stopHover?.(); delete card._stopHover;
  const session = createHoverSession(el, it);
  if (!session) return;
  const events = new AbortController(); card._hoverEvents = events;
  card._stopHover = session.stop;
  el.addEventListener('mouseover', event => {
    const preview = isCardPreviewTarget(el, event.target);
    if (preview === isCardPreviewTarget(el, event.relatedTarget)) return;
    if (preview) session.start();
    else session.stop();
  }, { signal: events.signal });
  el.addEventListener('mouseleave', session.stop, { signal: events.signal });
}
