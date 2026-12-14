import { useEffect, useRef, useSyncExternalStore } from 'react';
import { toast } from 'sonner';
import type { LibraryProcessingProps } from '../bundle';
import { errorMessage } from '../../api';
import { DISCONNECTED_TEXT, freshProcessingResult, processingActive, type LibraryProcessingData } from './library-processing';
import { ProcessingNoticePanel } from './library-processing-notice';
import { useLibraryProcessingJob } from './use-library-processing';
import { setProcessingNoticeVisible, useProcessingNoticeVisibility } from './processing-notice-visibility';

const TASK_TOAST = 'peach-library-processing';

interface DockSnapshot { state?: LibraryProcessingData; problem: string; key: string }
let snapshot: DockSnapshot = { state: undefined, problem: '', key: 'unavailable' };
const listeners = new Set<() => void>();
const subscribeDock = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener) };
};
const publishDock = (next: DockSnapshot) => {
  if (snapshot.state === next.state && snapshot.problem === next.problem && snapshot.key === next.key) return;
  snapshot = next;
  for (const listener of [...listeners]) listener();
};

/** 浮层内容直接订阅任务快照：2 秒轮询更新进度时不重调 `toast.custom`，避免 Sonner 反复重排整条通知。 */
function ProcessingDockToast() {
  const current = useSyncExternalStore(subscribeDock, () => snapshot);
  return <div className="peach-react"><ProcessingNoticePanel state={current.state} problem={current.problem} measure
    onHide={() => setProcessingNoticeVisible(current.key, false)} /></div>;
}

/** 路由根持续观察，任务浮层不随换页卸载；普通回执使用有独立目标的栈。
 *
 *  只收自己画出来、还在栈里的那一张。Sonner 的收起分两步送达：先登记，下一帧再由栈把这个 id
 *  标成删除。页面刚打开、任务状态还没回来时若对一张不存在的卡发收起，栈那一帧在主线程忙时会
 *  落在随后画出任务卡的那次更新之后，把刚出现的任务卡一起收走，状态不变就再也不出来。 */
export function LibraryProcessingDock({ toast: receipt }: Pick<LibraryProcessingProps, 'toast'>) {
  const { job, settled } = useLibraryProcessingJob({ toast: receipt, mode: 'notice' });
  const shown = useRef(false);
  const previous = useRef<LibraryProcessingData | undefined>(undefined);
  const state = job.data;
  const key = state?.job_id || 'unavailable';
  const { hidden, requested } = useProcessingNoticeVisibility(key);
  const problem = job.isError ? state ? DISCONNECTED_TEXT : errorMessage(job.error) : '';
  useEffect(() => {
    const was = previous.current;
    previous.current = state;
    publishDock({ state, problem, key });
    const active = processingActive(state);
    const witnessedFailure = state?.status === 'failed'
      && was?.job_id === state.job_id && processingActive(was);
    const currentFailure = state?.status === 'failed'
      && (witnessedFailure || settled?.job_id === state.job_id || freshProcessingResult(state));
    const visible = !hidden && !(state?.archived && !problem)
      && (active || !!problem || currentFailure || !!(requested && state?.status === 'failed'));
    if (!visible) {
      if (shown.current) toast.dismiss(TASK_TOAST);
      shown.current = false;
      return;
    }
    if (shown.current) return;
    toast.custom(() => <ProcessingDockToast />, {
      id: TASK_TOAST, toasterId: 'processing', duration: Infinity, dismissible: false,
      closeButton: false, className: 'processing-task-toast',
      onDismiss: () => { setProcessingNoticeVisible(snapshot.key, false); shown.current = false },
    });
    shown.current = true;
  }, [state, problem, settled, key, hidden, requested]);
  useEffect(() => () => {
    if (shown.current) toast.dismiss(TASK_TOAST);
    shown.current = false;
  }, []);
  return null;
}
