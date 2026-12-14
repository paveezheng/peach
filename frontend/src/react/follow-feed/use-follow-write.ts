/* 关注动态的状态写入与保存钩子（抽离自 `follow-feed-page.tsx`，供关注页与实体在线区共用且不产生跨 chunk 门面）。 */
import { useCallback, useRef, useState } from 'react';
import { useMutation, type InfiniteData } from '@tanstack/react-query';
import { requestErrorMessage } from '@peach/legacy/core';

import { apiSend } from '../../api';
import { t } from '../../i18n';
import { queryClient } from '../query';
import { FOLLOW_STATUS_URL } from '../follow-manage/follow-manage';
import {
  beginFollowItemWrite, finishFollowItemWrite, followFeedQuery, mergedPage, withStatus,
  type FollowFeedProps, type FollowPage,
} from './follow-feed';

const STATUS_RECEIPTS: Record<string, string> = {
  new: t('follow:followFeed.markedUnseen'),
  seen: t('follow:followFeed.markedSeen'),
  ignored: t('follow:shared.ignored'),
};

export function useFollowWrite(props: Pick<FollowFeedProps, 'view' | 'revision' | 'actions'>) {
  const { view, revision, actions } = props;
  const [busy, setBusy] = useState<Map<number, string>>(() => new Map());
  const [failures, setFailures] = useState<Map<number, string>>(() => new Map());
  const key = followFeedQuery(view, revision).queryKey;
  const mark = (id: number, value: string, into: typeof setBusy) => into((now) => {
    const next = new Map(now);
    if (value) next.set(id, value); else next.delete(id);
    return next;
  });
  const apply = (id: number, to: string) => {
    queryClient.setQueryData<InfiniteData<FollowPage>>(key, (current) => (current ? withStatus(current, view, id, to) : current));
  };
  /* 只重读这一版列表：凭据那一份和别的筛选下缓存的列表都不因为一次标记而变。 */
  const refresh = () => void queryClient.invalidateQueries({ queryKey: key, exact: true });
  const before = (id: number) => {
    const page = mergedPage(queryClient.getQueryData<InfiniteData<FollowPage>>(key));
    for (const group of page?.groups || []) {
      for (const item of [group.primary, ...group.variants, ...group.duplicates]) if (item.id === id) return item.status;
    }
    return 'new';
  };
  /* 回调写在钩子上而不是每次 `mutate` 上：连点两张卡时，`mutate` 上的回调只有最后那一次会跑。 */
  const statusMutation = useMutation({
    mutationFn: ({ id, to }: { id: number; to: string; was: string }) => apiSend(FOLLOW_STATUS_URL, { item: id, to }),
    onSuccess: (_result, { id, to, was }) => {
      apply(id, to);
      refresh();
      actions.toast(STATUS_RECEIPTS[to] || t('follow:followDetail.statusUpdated'), {
        undo: was !== 'saved' ? async () => {
          await apiSend(FOLLOW_STATUS_URL, { item: id, to: was });
          apply(id, was);
          refresh();
        } : undefined,
      });
    },
    onError: (error, { id }) => {
      mark(id, requestErrorMessage(error), setFailures);
      actions.failure(t('follow:followDetail.updateStatusAction'), error);
    },
    onSettled: (_result, _error, { id }) => { finishFollowItemWrite(id); mark(id, '', setBusy) },
  });
  const saveMutation = useMutation({
    mutationFn: (id: number) => apiSend('/api/follow/save', { item: id }),
    onSuccess: (_result, id) => {
      apply(id, 'saved');
      refresh();
      actions.toast(t('follow:followDetail.savedToDatabase'));
    },
    onError: (error, id) => {
      mark(id, requestErrorMessage(error), setFailures);
      actions.failure(t('follow:followDetail.saveToDatabase'), error);
    },
    onSettled: (_result, _error, id) => { finishFollowItemWrite(id); mark(id, '', setBusy) },
  });
  const latest = useRef({ statusMutation, saveMutation, before });
  latest.current = { statusMutation, saveMutation, before };
  /* 两个处理器身份不变：卡片按引用比较，每次重画都换新函数的话一屏几百张卡跟着重画。 */
  const status = useCallback((id: number, to: string) => {
    if (!beginFollowItemWrite(id)) return;
    mark(id, to, setBusy);
    mark(id, '', setFailures);
    latest.current.statusMutation.mutate({ id, to, was: latest.current.before(id) });
  }, []);
  const save = useCallback((id: number) => {
    if (!beginFollowItemWrite(id)) return;
    mark(id, 'save', setBusy);
    mark(id, '', setFailures);
    latest.current.saveMutation.mutate(id);
  }, []);
  return { busy, failures, status, save };
}
