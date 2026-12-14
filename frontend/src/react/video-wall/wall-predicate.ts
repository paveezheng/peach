/* 视频墙轻量筛选与封面资格判断（不引入 Folia 拼贴排布数据，避免拖入首页主包）。 */
import type { MediaItem } from '../catalog-grid/types';

export const WALL_FILTER_KEYS = ['q', 'performer', 'series', 'creator', 'studio', 'owner', 'tag', 'state', 'orient', 'len', 'dur_min', 'dur_max', 'region'] as const;

export function finiteWallFilters(filters: Readonly<Record<string, string>> = {}): boolean {
  return WALL_FILTER_KEYS.some(key => !!filters[key]);
}

/** 只接受有实际封面引用的视频；缩略图设置不改变入墙资格。 */
export function wallHasCover(item: MediaItem): boolean {
  return (!item.medium || item.medium === 'video') && !!item.has_cover && !!(item.cover_key || item.code);
}
