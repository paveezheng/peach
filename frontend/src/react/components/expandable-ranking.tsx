import { Button } from '@/components/base/buttons/button';
import { RiArrowDownSLine } from '@remixicon/react';
import {
  Children, cloneElement, isValidElement, useId, useLayoutEffect, useRef, useState,
  type ReactElement, type ReactNode,
} from 'react';
import { t } from '../../i18n';

interface ExpandableRankingProps {
  children: ReactNode;
  className?: string;
  previewCount?: number;
}

/** 排名只露前几项；点箭头后保留同一棵列表，用测得的高度完成展开与折叠。 */
export function ExpandableRanking(
  { children, className = '', previewCount = 10 }: ExpandableRankingProps,
) {
  const listId = useId();
  const list = useRef<HTMLOListElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [animating, setAnimating] = useState(false);
  const rows = Children.toArray(children);
  const expandable = rows.length > previewCount;

  useLayoutEffect(() => {
    const element = list.current;
    if (!element || !expandable) return undefined;
    const measure = () => {
      const row = element.children[Math.min(previewCount, element.children.length) - 1] as HTMLElement | undefined;
      if (!row || !element.offsetWidth) return;
      const collapsed = `${row.offsetTop - element.offsetTop + row.offsetHeight}px`;
      const full = `${element.scrollHeight}px`;
      if (element.style.getPropertyValue('--ranking-collapsed-height') !== collapsed) element.style.setProperty('--ranking-collapsed-height', collapsed);
      if (element.style.getPropertyValue('--ranking-expanded-height') !== full) element.style.setProperty('--ranking-expanded-height', full);
    };
    let raf = 0;
    const schedule = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; measure(); }) };
    measure();
    const observer = new ResizeObserver(schedule);
    observer.observe(element);
    return () => { cancelAnimationFrame(raf); observer.disconnect() };
  }, [expandable, previewCount, rows.length]);

  const visibleRows = rows.map((row, index) => {
    if (!isValidElement(row) || index < previewCount) return row;
    return cloneElement(row as ReactElement<{ inert?: boolean }>, { inert: expanded ? undefined : true });
  });

  return (
    <div data-expandable-ranking data-expandable={expandable || undefined}
      data-expanded={expanded || undefined}
      data-animating={animating || undefined}>
      <ol id={listId} ref={list} data-expandable-ranking-list className={className}
        onTransitionEnd={(event) => {
          if (event.target === list.current && event.propertyName === 'max-height') setAnimating(false);
        }}>
        {visibleRows}
      </ol>
      {expandable ? (
        <Button type="button" variant="secondary" size="small" iconOnly leadingIcon={RiArrowDownSLine} data-ranking-toggle aria-controls={listId} aria-expanded={expanded}
          aria-label={expanded ? t('shell:expandableRanking.collapse') : t('shell:expandableRanking.expand')}
          onClick={() => { setAnimating(true); setExpanded((current) => !current) }} />
      ) : null}
    </div>
  );
}
