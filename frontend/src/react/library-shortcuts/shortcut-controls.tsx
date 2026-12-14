import { Suspense, lazy, useRef, useState, type ComponentProps } from 'react';
import { Button } from '@/components/base/buttons/button';
import { errorMessage } from '../../api';
import { entityDisplayName } from '../../core/entity-names';
import { useEntityNames } from '../use-entity-names';
import { ModalFrame } from '../components/modal-frame';
import { Note } from '../components/note';
import { FilterIconButton } from '../components/filter-glass';
import { spriteGlyph } from '../components/sprite-glyph';
import { busyProps } from '../settings/busy-props';
import { routeChunk } from '../router/route-chunk';
import { isFavorite, useShortcuts, useShortcutWrite, type Favorite } from './library-shortcuts';
import { t } from '../../i18n';
import { DetailEditControl } from '../components/detail-title';
import './shortcuts.css';
import { ActionSpinner } from '../components/action-spinner';

const Star = spriteGlyph('star');
const shortcutContentsChunk = routeChunk(() => import('./shortcut-contents'));
const LazyShortcutContents = lazy(async () => ({ default: (await shortcutContentsChunk.preload()).ShortcutContents }));

/** 实体行内的图标动作，共用收藏按钮的尺寸、悬停与焦点反馈。 */
export function EntityActionButton({ label, children, ...props }: ComponentProps<'button'> & { label: string }) {
  return <button type="button" {...props} data-entity-action="" aria-label={label} title={props.title || label}>{children}</button>;
}

export function ProfileEditButton({ label = t('catalog:profileEditor.title'), ...props }:
  Omit<ComponentProps<typeof DetailEditControl>, 'children' | 'label'> & { label?: string | undefined }) {
  return <DetailEditControl {...props} data-profile-edit-open="" label={label} />;
}

export function FavoriteButton({ item }: { item: Favorite }) {
  return <FavoriteChoice key={`${item.scope || 'local'}:${item.kind}:${item.tag_id || item.entity_id}:${item.name}`} item={item} />;
}

function FavoriteChoice({ item }: { item: Favorite }) {
  'use no memo';
  useEntityNames();
  const query = useShortcuts(false);
  const initial = useRef(query.data);
  const write = useShortcutWrite();
  const selected = query.data && query.data !== initial.current
    ? isFavorite(query.data.favorites || [], item)
    : item.favorite ?? (query.data ? isFavorite(query.data.favorites || [], item) : false);
  return <div className="inline-flex min-w-0 flex-col gap-1">
    <EntityActionButton data-favorite="" aria-pressed={!!selected}
      label={t(selected ? 'settings:favoritesPanel.unfavoriteLabel' : 'settings:favoritesPanel.favoriteLabel', { name: entityDisplayName(item.kind, item.name, item.entity_id) })}
      {...busyProps(write.isPending)} onClick={() => {
        if (!write.isPending) write.mutate({ action: 'favorite', ...item, on: !selected });
      }}>{write.isPending ? <ActionSpinner /> : <Star />}</EntityActionButton>
    {write.isError ? <Note tone="error">{errorMessage(write.error)}</Note> : null}
    {query.isError ? <Note tone="error" action={
      <Button variant="secondary" size="small" aria-label={t('settings:favoritesPanel.retryLoadLabel')}
        {...busyProps(query.isFetching)} onClick={() => void query.refetch()}>{t('settings:shared.retryNow')}</Button>
    }>{errorMessage(query.error)}</Note> : null}
  </div>;
}

/** 实体收藏、作品清单与保存筛选的管理入口。 */
export function LibraryShortcuts({ currentHref, kind }: { currentHref?: () => string; kind?: string }) {
  const [open, setOpen] = useState(false);
  const preload = () => { if (!shortcutContentsChunk.loaded()) void shortcutContentsChunk.preload().catch(() => {}) };
  const body = () => {
    if (shortcutContentsChunk.loaded()) {
      const { ShortcutContents } = shortcutContentsChunk.get();
      return <ShortcutContents currentHref={currentHref} kind={kind} close={() => setOpen(false)} />;
    }
    return <Suspense fallback={null}><LazyShortcutContents currentHref={currentHref} kind={kind} close={() => setOpen(false)} /></Suspense>;
  };
  return <>
    <span data-shortcuts-entry="" onPointerEnter={preload} onFocus={preload}>
      <FilterIconButton data-shortcuts-trigger="" label={t('settings:favoritesPanel.title')} icon={Star}
        aria-haspopup="dialog" aria-expanded={open} onPress={() => setOpen(true)} />
    </span>
    <ModalFrame isOpen={open} onOpenChange={setOpen} width="collections" label={t('settings:favoritesPanel.title')}>
      {open ? body() : null}
    </ModalFrame>
  </>;
}
