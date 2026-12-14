import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { javImageKind } from '../../jav-artwork';
import { esc } from '@peach/legacy/core';

import { Button } from '@/components/base/buttons/button';
import { LinkButton } from '@/components/base/buttons/link-button';
import { RiArrowRightLine, RiCloseLine } from '@remixicon/react';
import { cx } from '@/utils/cx';

import { apiSend, errorMessage } from '../../api';
import type { MediaItem } from '../catalog-grid/types';
import { DisabledReason } from '../components/disabled-reason';
import { Note } from '../components/note';
import { queryClient } from '../query';
import { showToast } from '../toaster';
import {
  busyText, DISCONNECTED_TEXT, fetchLibraryProcessing, LIBRARY_PROCESSING_KEY, LIBRARY_PROCESSING_URL,
  processingActive, type LibraryProcessingCommand, type LibraryProcessingData,
} from './library-processing';
import { ProcessingActions } from './processing-actions';
import { confirmMeteredPreviews, startPreviews } from './metered-previews';
import { actionStateProps } from '../settings/use-action';
import { jobText } from '../../core/server-text';
import { t } from '../../i18n';
import { appSettingsStore } from '../../appearance/settings';

/** 缺图判据与卡面一致；没开流量保护的影片可抽帧，有番号的影片可补发行封面。 */
type PreviewItem = Pick<MediaItem, 'id' | 'name' | 'medium' | 'disposal' | 'location' | 'cost' | 'code' | 'is_jav'
  | 'has_cover' | 'cover_key' | 'has_thumb' | 'has_local_poster' | 'follow_thumb_url'>;

/** 卡面画不画得出来：与 `cardArtwork`/`frameArtwork` 判据严格一致，避免为每条作品拼装完整 HTML 字符串。 */
const pictured = (item: PreviewItem, javImage: string, frames: boolean) => {
  if (frames && item.is_jav) return Boolean(item.has_thumb || item.has_local_poster);
  if (item.is_jav) return Boolean(javImageKind(item, javImage));
  if (item.follow_thumb_url) return true;
  if (item.has_cover && item.cover_key) return true;
  return Boolean(item.has_thumb || item.has_local_poster);
};

/** 同步能补上图的缺图影片。番号作品补得到发行封面，所以 STRM 与流量保护目录里的也算；竖屏格
 *  要的是视频帧，封面画不进去，番号就不再替它们开脱。 */
export function missingPreviewIds(items: PreviewItem[], javImage: string, frames = false): number[] {
  const cover = (item: PreviewItem) => !frames && !!item.code;
  return [...new Set(items.filter(item => (!item.medium || item.medium === 'video')
    && (!/\.(strm|iso)$/i.test(item.name || '') || cover(item))
    && !item.disposal && item.location !== 'online' && (item.cost !== 'metered' || cover(item))
    && !pictured(item, javImage, frames)).map(item => item.id))];
}

/** 这一屏里没有图、开了流量保护的影片：同步时不读，单独一批、确认后才补预览。 */
export function meteredPreviewIds(items: PreviewItem[], javImage: string, frames = false): number[] {
  return [...new Set(items.filter(item => (!item.medium || item.medium === 'video')
    && !/\.(strm|iso)$/i.test(item.name || '')
    && !item.disposal && item.location !== 'online' && item.cost === 'metered'
    && !pictured(item, javImage, frames)).map(item => item.id))];
}

/** 列表、网格和详情共用缺少预览提示。流量保护的影片须单独确认补图。 */
export function LibraryCompletionPrompt({ assetIds, meteredIds = [], onComplete, className = 'mb-4' }: {
  assetIds: number[]; meteredIds?: number[]; onComplete?(): void; className?: string;
}) {
  'use no memo';
  const settings = appSettingsStore();
  useSyncExternalStore(settings.subscribe, settings.version);
  if (settings.value.completionPrompt === false || (!assetIds.length && !meteredIds.length)) return null;
  return <Completion assetIds={assetIds} meteredIds={meteredIds} onComplete={onComplete} className={className} />;
}

function Completion({ assetIds, meteredIds, onComplete, className }: {
  assetIds: number[]; meteredIds: number[]; onComplete?(): void; className: string;
}) {
  /* 只读缓存：这个键的轮询由壳里常驻的停靠栏一处驱动（`use-library-processing.ts`）。 */
  const job = useQuery({ queryKey: LIBRARY_PROCESSING_KEY,
    queryFn: ({ signal }) => fetchLibraryProcessing(signal) });
  const [started, setStarted] = useState<string | null>(null);
  const [outcome, setOutcome] = useState('');
  const completed = useRef<string | null>(null);
  const start = useMutation({
    mutationFn: (command: LibraryProcessingCommand | 'metered') => command === 'metered'
      ? startPreviews(meteredIds, true)
      : apiSend<LibraryProcessingData>(LIBRARY_PROCESSING_URL, { ...command, asset_ids: assetIds }),
    onSuccess: next => {
      setStarted(next.job_id || null);
      queryClient.setQueryData(LIBRARY_PROCESSING_KEY, next);
      void queryClient.invalidateQueries({ queryKey: LIBRARY_PROCESSING_KEY });
    },
  });
  const state = job.data;
  useEffect(() => {
    if (!state || !started || state.job_id !== started || processingActive(state)
      || completed.current === started) return;
    completed.current = started;
    if (state.status === 'complete') {
      setOutcome(t('manage:completionPrompt.done', { count: state.covers || 0, previews: state.previews || 0 }));
    }
    void queryClient.invalidateQueries({ queryKey: ['catalog-grid'] });
    onComplete?.();
  }, [state, started, onComplete]);
  // 运行时保留缺图数量；新范围等待当前任务结束，不隐式追加或替换。
  // `aria-busy` 只留给本键在途的启动请求；已有后台任务在跑走 `occupied`（`aria-disabled` + 提示原因）。
  const occupied = processingActive(state);
  const startingMetered = start.isPending && start.variables === 'metered';
  const startingSync = start.isPending && start.variables !== 'metered';
  const occupiedReason = occupied && state ? busyText(state) : '';
  const notifyOccupied = () => {
    if (occupiedReason) showToast('library-processing-occupied', { html: esc(occupiedReason), alert: false, timeout: 6000, action: null });
  };
  const problem = start.error ? errorMessage(start.error) : job.error ? DISCONNECTED_TEXT
    : started && state?.job_id === started && state.status === 'failed' ? jobText(state, 'error') || t('manage:completionPrompt.failed') : '';
  const later = occupied ? t('manage:completionPrompt.afterCurrentTask') : '';
  const total = new Set([...assetIds, ...meteredIds]).size;
  const metered = meteredIds.length;
  const summary = !assetIds.length
    ? t('manage:completionPrompt.allMetered', { count: metered, tail: later || t('manage:completionPrompt.tailPreviews') })
    : metered
      ? t('manage:completionPrompt.someMetered', { count: total, metered, tail: later || t('manage:completionPrompt.tailMetadata') })
      : t('manage:completionPrompt.noPreviews', { count: total, tail: later || t('manage:completionPrompt.tailMetadata') });
  const message = problem || (start.isPending ? t('manage:completionPrompt.starting') : outcome || summary);
  const blocked = state?.metadata_only ? t('manage:completionPrompt.previewsDisabled') : '';
  const meteredRun = async () => {
    if (start.isPending || blocked) return;
    if (occupied) { notifyOccupied(); return }
    if (!await confirmMeteredPreviews(meteredIds.length)) return;
    setOutcome('');
    start.mutate('metered');
  };
  const meteredReason = blocked || occupiedReason;
  const dismiss = () => { const settings = appSettingsStore(); settings.value.completionPrompt = false; settings.save() };
  const actions = <div className="flex flex-wrap items-center gap-2">
      {meteredIds.length ? <DisabledReason reason={!startingMetered && meteredReason ? meteredReason : undefined}>
        <Button variant={assetIds.length ? 'secondary' : 'primary'} size="medium"
          {...actionStateProps(startingMetered, Boolean(meteredReason) || startingSync)}
          onClick={() => { void meteredRun() }}>
          {assetIds.length ? t('manage:completionPrompt.fillMetered', { count: metered }) : t('manage:completionPrompt.fillThese', { count: metered })}
        </Button>
      </DisabledReason> : null}
      {assetIds.length ? <ProcessingActions busy={startingSync} occupied={occupied || startingMetered}
        occupiedReason={occupied ? occupiedReason : undefined} metadataOnly={state?.metadata_only}
        onOccupied={occupied ? notifyOccupied : undefined} onRun={command => {
          if (start.isPending || occupied) return;
          setOutcome('');
          start.mutate(command);
        }} /> : null}
      <Button variant="ghost" size="small" iconOnly leadingIcon={RiCloseLine} data-completion-dismiss=""
        aria-label={t('manage:completionPrompt.dismiss')} title={t('manage:completionPrompt.dismiss')} onClick={dismiss} />
    </div>;
  return <section aria-label={t('manage:completionPrompt.regionLabel')} aria-live="polite" data-library-completion="" className={cx('@container', className)}>
    <Note tone={problem ? 'warning' : 'neutral'} action={actions}>
      {message}{' '}<LinkButton href="/data-cleanup#libraryProcessing" size="small" trailingIcon={RiArrowRightLine}>
      {problem ? t('manage:completionPrompt.openScanFetch') : t('manage:completionPrompt.viewDetails')}
    </LinkButton></Note>
  </section>;
}
