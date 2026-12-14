import { useLayoutEffect, useRef, useState } from 'react';

/** 按真实标题行框显示展开入口。 */
export function useFoldedTitle(textKey: string) {
  const text = useRef<HTMLSpanElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [foldable, setFoldable] = useState(false);
  useLayoutEffect(() => {
    const node = text.current;
    if (!node) return;
    const measure = () => { if (!node.hasAttribute('data-expanded')) setFoldable(node.scrollHeight > node.clientHeight + 1) };
    let raf = 0;
    const schedule = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; measure(); }) };
    const observer = new ResizeObserver(schedule);
    // 首次布局和后续尺寸变化合并到下一帧测量，避免切出展开按钮时触发同帧观察循环。
    observer.observe(node);
    return () => { cancelAnimationFrame(raf); observer.disconnect() };
  }, [textKey]);
  return { text, expanded, foldable, toggle: () => setExpanded(open => !open) };
}
