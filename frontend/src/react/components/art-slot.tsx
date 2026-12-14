/* 卡片封面格里那张图（`[data-media-art]`）。
 *
 * 图是遗留层拼的 HTML 片段，加载后壳在同一个 `<img>` 上改取景、把派生档换成原件（见
 * `../catalog-grid/artwork.ts`）。大图、小图拼出的片段只差取景类名，按片段整段重写就是把
 * 每张图都换成新元素：派生档重新解码、取景等 `load` 才重算，整屏一起闪一下。所以按
 * `identity`（同一条作品按小图拼出的片段）认图：身份不变时留着上一段片段，版式交给
 * `relayout` 在同一张图上换，换了图才整段重写。 */
import { createContext, useContext, useLayoutEffect, useRef, useState } from 'react';

export interface ArtErrorRegistry {
  register(node: Element, onFailed: (src: string) => void): () => void;
}

/** 网格容器级图片 error 捕获委托：整面网格只挂一条捕获监听，每张卡不再各自绑定 error 监听器。 */
export const ArtErrorDelegationContext = createContext<ArtErrorRegistry | null>(null);

export function createArtErrorRegistry(container: HTMLElement): { registry: ArtErrorRegistry; dispose(): void } {
  const handlers = new WeakMap<Element, (src: string) => void>();
  const listen = (event: Event) => {
    const target = event.target;
    if (!(target instanceof HTMLImageElement)) return;
    const slot = target.closest('[data-media-art]');
    if (slot) handlers.get(slot)?.(target.getAttribute('src') || '');
  };
  container.addEventListener('error', listen, true);
  return {
    registry: {
      register(node, onFailed) {
        handlers.set(node, onFailed);
        return () => { handlers.delete(node) };
      },
    },
    dispose() { container.removeEventListener('error', listen, true) },
  };
}

/* 片段里的图不经 React，`onError` 挂不上；`onFailed` 优先复用容器级委托捕获，独立使用时在格子上捕获。 */
export function ArtSlot({ artwork, identity = artwork.html, relayout, onFailed }: {
  artwork: { kind: string; html: string };
  identity?: string;
  relayout?(root: HTMLElement): void;
  onFailed?(src: string): void;
}) {
  const delegated = useContext(ArtErrorDelegationContext);
  const [kept, keep] = useState({ identity, artwork });
  if (kept.identity !== identity) keep({ identity, artwork });
  const shown = kept.identity === identity ? kept.artwork : artwork;
  const slot = useRef<HTMLSpanElement>(null);
  const latest = useRef(relayout);
  latest.current = relayout;
  // 片段一变就交给壳比对：它按图上记着的版式判断，同一版式什么都不做。
  useLayoutEffect(() => {
    if (slot.current) latest.current?.(slot.current);
  }, [artwork.html]);
  const failed = useRef(onFailed);
  failed.current = onFailed;
  useLayoutEffect(() => {
    const node = slot.current;
    if (!node || !failed.current) return;
    if (delegated) return delegated.register(node, src => failed.current?.(src));
    const listen = (event: Event) => {
      if (event.target instanceof HTMLImageElement) failed.current?.(event.target.getAttribute('src') || '');
    };
    node.addEventListener('error', listen, true);
    return () => node.removeEventListener('error', listen, true);
  }, [delegated]);
  return <span ref={slot} data-media-art={shown.kind} dangerouslySetInnerHTML={{ __html: shown.html }} />;
}
