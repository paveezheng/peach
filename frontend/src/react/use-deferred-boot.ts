/* 首屏关键请求落定并进入浏览器空闲窗口后才放行低优常驻探测，把 6 条 HTTP/1.1 连接留给首屏。 */
import { useEffect, useState, useSyncExternalStore } from 'react';
import { pageOpens, subscribeShell } from '@peach/shell';
import { scheduleIdle } from '../idle';

const hasOpened = () => pageOpens > 0;

export function useDeferredBootReady(enabled: boolean): boolean {
  const opened = useSyncExternalStore(subscribeShell, hasOpened, hasOpened);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (!enabled || !opened) {
      setReady(false);
      return undefined;
    }
    return scheduleIdle(() => setReady(true), { timeout: 600, delay: 250 });
  }, [enabled, opened]);
  return enabled && opened && ready;
}
