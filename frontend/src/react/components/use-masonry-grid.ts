import { useLayoutEffect, useRef, useState } from 'react';

/** 按 `--photo-columns` 读取列数与行距，由容器侧单次 ResizeObserver 维护固定分列瀑布流。
 *  卡片归属按 `index % columns` 稳定落列，图片解码后高度变化交给浏览器原生流式排版，
 *  零逐卡 ResizeObserver、零 `getBoundingClientRect()`、零 2N 轨道重排。 */
export function useMasonryGrid(enabled: boolean) {
  const host = useRef<HTMLDivElement>(null);
  const [layout, setLayout] = useState<{ columns: number; gap: string }>({ columns: 1, gap: '14px' });
  useLayoutEffect(() => {
    const wall = host.current;
    if (!wall || !enabled) {
      setLayout(current => (current.columns === 1 && current.gap === '14px' ? current : { columns: 1, gap: '14px' }));
      return;
    }
    let frame = 0;
    const read = () => {
      frame = 0;
      const style = getComputedStyle(wall);
      const columns = Math.max(1, Number(style.getPropertyValue('--photo-columns')) || 1);
      const rowGap = style.rowGap && style.rowGap !== 'normal' && style.rowGap !== '0px' ? style.rowGap : '14px';
      setLayout(current => (current.columns === columns && current.gap === rowGap ? current : { columns, gap: rowGap }));
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(read);
    };
    const observer = new ResizeObserver(schedule);
    observer.observe(wall);
    read();
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [enabled]);
  return { ref: host, columns: enabled ? layout.columns : 1, gap: layout.gap };
}
