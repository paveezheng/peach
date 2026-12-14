import { useSyncExternalStore } from 'react';
import { cardIdentity, type IdentityItem } from '@peach/card-art';
import { entityDisplayName, nameRevision, subscribeNames } from '../core/entity-names';

/** 名称偏好及资料投影更新时，只重画显示，不改查询缓存里的身份。 */
export function useEntityNames(): number {
  return useSyncExternalStore(subscribeNames, nameRevision, nameRevision);
}

/** 按单个实体订阅最终展示名：只有该实体显示文字实际变化时才唤醒订阅组件。 */
export function useEntityDisplayName(kind: string, name: string, id?: number | null): string {
  const read = () => (kind ? entityDisplayName(kind, name, id) : name);
  return useSyncExternalStore(subscribeNames, read, read);
}

/** 作品卡专用的细粒度名称快照：仅当本卡头像/署名里实际出现的名字变化时重渲染本卡。 */
export function useCardEntityNames(item: IdentityItem): string {
  const read = () => {
    const { kind, name, coStarred, performers, refs } = cardIdentity(item);
    const primary = kind ? entityDisplayName(kind, name, kind === 'performer' ? refs[0]?.id : item.creator_entity?.id) : name;
    if (!coStarred) return primary;
    let key = primary;
    const limit = Math.min(performers.length, 5);
    for (let i = 0; i < limit; i++) {
      key += `\0${entityDisplayName('performer', performers[i]!, refs[i]?.id)}`;
    }
    return key;
  };
  return useSyncExternalStore(subscribeNames, read, read);
}
