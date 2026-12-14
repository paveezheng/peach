/* 目录列表与各管理队列复用的单元格与可视区封面窗口，拆离自 `catalog-list-page.tsx` 以消除跨 chunk 重导出门面。 */
import { useCallback, useEffect, useRef, useState, type CSSProperties, type MouseEvent } from 'react';
import { cardArtwork, relayoutCovers } from '@peach/card-art';
import { ArtSlot } from '../components/art-slot';
import { useLibraryTints } from '../components/library-tint';
import { editionNames, identityParts } from '../components/media-card';
import { ListCredits } from '../components/list-credits';
import { useEntityNames } from '../use-entity-names';
import { SourceMark } from '../settings/section';
import { joinList, t } from '../../i18n';
import { codedText } from '../../core/server-text';
import type { CatalogGridProps, MediaItem } from './types';

export type WatchArtwork = (node: HTMLElement, onChange: (visible: boolean) => void) => () => void;

/** 表格保留文字和按键位置，只有视口附近的行挂载封面。Ctrl+F 与方向键使用原来的行。 */
export function useCatalogArtworkWindow(): WatchArtwork {
  const callbacks = useRef(new WeakMap<Element, (visible: boolean) => void>());
  const observer = useRef<IntersectionObserver | null>(null);
  return useCallback((node, onChange) => {
    const watching = observer.current ??= new IntersectionObserver(entries => {
      for (const entry of entries) callbacks.current.get(entry.target)?.(entry.isIntersecting);
    }, { rootMargin: '480px 0px' });
    callbacks.current.set(node, onChange);
    watching.observe(node);
    return () => { callbacks.current.delete(node); watching.unobserve(node) };
  }, []);
}

export function ListIdentity({ item, helpers, javImage, disabled = false, watchArtwork, href, onOpen }: {
  item: MediaItem; helpers: Pick<CatalogGridProps['helpers'], 'displayName' | 'titleHtml'>; javImage: string;
  disabled?: boolean; watchArtwork?: WatchArtwork | undefined; href?: string; onOpen?(event: MouseEvent<HTMLElement>): void;
}) {
  const picture = useRef<HTMLSpanElement>(null);
  const [near, setNear] = useState(false);
  useEffect(() => {
    if (picture.current && watchArtwork) return watchArtwork(picture.current, setNear);
  }, [watchArtwork]);
  const showArtwork = !watchArtwork || near;
  const artwork = showArtwork ? cardArtwork(item, 'small', false, javImage) : null;
  /* 与卡片同一判据：按画幅筛时组里只剩这一卷或这一个版本，就按单个文件写。 */
  const parts = Number(item.part_group?.count) > 1 ? item.part_group || null : null;
  const editions = Number(item.edition_group?.count) > 1 ? item.edition_group || null : null;
  const rawName = (parts ? codedText(parts, 'title') : '') || item.name || '';
  const name = helpers.displayName(item, rawName).trim() || t('catalog:catalogList.untitled');
  const titleHtml = helpers.titleHtml(item, rawName).trim() || t('catalog:catalogList.untitled');
  useEntityNames();
  const watched = !parts && Number(item.play_seconds) > 0 && Number(item.duration) > 0
    ? Math.min(Number(item.play_seconds) / Number(item.duration), 1) : 0;
  const flaggedBy = [Number(item.liked) > 0 ? t('catalog:catalogList.flagLiked') : '', Number(item.o_count) > 0 ? t('catalog:catalogList.flagClimax') : ''].filter(Boolean);
  const glyph = (name: string) => <svg viewBox="0 0 24 24" aria-hidden="true"><use href={`#i-${name}`} /></svg>;
  const Target = href ? 'a' : 'button';
  const targetProps = href ? { href } : { type: 'button' as const, disabled };
  return <div data-list-identity="">
    <Target {...targetProps} data-list-open="" data-rectangle-trigger="" tabIndex={-1} aria-hidden="true" onClick={onOpen}>
      <span ref={picture} data-list-picture="">{artwork?.html
        ? <ArtSlot artwork={artwork} relayout={root => relayoutCovers(root, 'small')} />
        : showArtwork ? <span>{t('catalog:catalogList.noPreview')}</span> : null}
        {parts && !editions ? <span data-media-group="">{t('catalog:catalogList.partCount', { count: Number(parts.count) })}</span> : null}
        {editions ? <span data-media-group="" title={editionNames(editions)}>{t('catalog:catalogList.editionCount', { count: Number(editions.count) })}</span> : null}
        {watched > 0
          ? <span data-media-progress="" role="progressbar" aria-label={t('catalog:catalogList.watchProgress')} aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={Math.round(watched * 100)}>
            <i style={{ '--media-fill': `${(watched * 100).toFixed(1)}%` } as CSSProperties} />
          </span>
          : null}
        {item.watch_later || flaggedBy.length
          ? <span data-media-status="">
            {item.watch_later ? <span data-status="later" title={t('catalog:shared.watchLater')} aria-label={t('catalog:shared.watchLater')}>{glyph('bookmark')}</span> : null}
            {flaggedBy.length ? <span data-status="flagged" title={t('catalog:catalogList.flaggedBy', { reasons: joinList(flaggedBy) })}
              aria-label={t('catalog:catalogList.flaggedBy', { reasons: joinList(flaggedBy) })}>{glyph('heart')}</span> : null}
          </span>
          : null}</span>
    </Target>
    <span data-list-text="">
      <Target {...targetProps} data-list-name="" data-rectangle-trigger="" title={name} aria-label={href ? name : t('catalog:catalogList.openItem', { name })} onClick={onOpen}
        dangerouslySetInnerHTML={{ __html: titleHtml }} />
    </span>
  </div>;
}

/** 媒体库那一列：标识加名字，与侧栏媒体库切换同一套。没有归属媒体库的写「—」。处理队列页的列表也用它。 */
export function ListLibrary({ item }: { item: { library_id?: unknown } }) {
  const tints = useLibraryTints({ names: true });
  const tint = typeof item.library_id === 'string' && item.library_id ? tints.get(item.library_id) : undefined;
  return tint?.name ? <span data-list-library="" title={t('catalog:catalogList.libraryName', { name: tint.name })}><SourceMark mark={tint.icon} /><span>{tint.name}</span></span> : '—';
}

/** 艺人那一列：头像与署名和卡片同一套（`identityParts`）。点头像或人名打开人物、厂牌页，没有署名的那批
 *  打开「未归属」；选择模式下不跳。 */
export function ListPeople({ item, selectMode, openEntity, openUnowned }: {
  item: MediaItem; selectMode: boolean; openEntity(kind: string, name: string): void; openUnowned(): void;
}) {
  useEntityNames();
  const { avatar, who, cast } = identityParts(item, openEntity);
  const openOwner = (event: MouseEvent<HTMLElement>) => {
    if (selectMode) return;
    const target = event.target as HTMLElement;
    const entity = target.closest<HTMLElement>('[data-entity-kind]');
    if (entity) { openEntity(entity.dataset.entityKind || '', entity.dataset.entityName || ''); return }
    if (target.closest('[data-open-unowned]')) openUnowned();
  };
  return <ListCredits avatar={avatar} cast={cast} onClick={openOwner}>{who}</ListCredits>;
}
