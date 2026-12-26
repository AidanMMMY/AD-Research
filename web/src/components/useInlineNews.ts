import { useId, useLayoutEffect, useRef, useState } from 'react';
import { useNavigationType } from 'react-router-dom';

type ReadingPlace = { scope: string; id: number; top: number; expanded: boolean };

function align(node: HTMLElement, top: number) {
  const parent = node.closest('.app-layout__content');
  const offset = node.getBoundingClientRect().top - top;
  if (parent && /auto|scroll/.test(getComputedStyle(parent).overflowY) && parent.scrollHeight > parent.clientHeight) {
    parent.scrollBy?.(0, offset);
  } else if (offset) window.scrollBy(0, offset);
}

export function useInlineNews(scope: string, ready: boolean) {
  const uid = useId();
  const action = useNavigationType();
  const [restore] = useState<ReadingPlace | undefined>(() => {
    const place = window.history.state?.newsAnchor;
    return action === 'POP' && place?.scope === scope ? place : undefined;
  });
  const restored = useRef(false);
  const moving = useRef<{node: HTMLElement; top: number}>();
  const [choice, setChoice] = useState(() => ({scope, id: restore?.expanded ? restore.id : null}));
  if (choice.scope !== scope) setChoice({scope, id:null});
  const selected = choice.scope === scope ? choice.id : null;
  const prefix = uid + '-news-';
  useLayoutEffect(() => {
    const target = moving.current;
    moving.current = undefined;
    if (target?.node.isConnected) {
      align(target.node, target.top);
      target.node.focus({preventScroll:true});
    }
  }, [choice, scope]);

  useLayoutEffect(() => {
    if (restored.current || !restore || !ready || restore.scope !== scope) return;
    const frame = requestAnimationFrame(() => {
      const node = document.getElementById(prefix + restore.id);
      if (!node) return;
      restored.current = true;
      align(node, restore.top);
      node.focus({preventScroll:true});
    });
    return () => cancelAnimationFrame(frame);
  }, [prefix, ready, restore, scope]);

  const toggle = (id: number) => {
    const node = document.getElementById(prefix + id);
    if (node) moving.current = {node, top: node.getBoundingClientRect().top};
    setChoice({scope, id:selected === id ? null : id});
  };
  const remember = (id: number) => {
    const top = document.getElementById(prefix + id)?.getBoundingClientRect().top;
    if (top !== undefined) window.history.replaceState({...window.history.state,
      newsAnchor:{scope,id,top,expanded:selected === id}}, '');
  };
  const trigger = (id: number) => ({
    id: prefix + id,
    'aria-expanded': selected === id,
    'aria-controls': selected === id ? prefix + id + '-text' : undefined,
  });
  const panel = (id: number) => ({
    id: prefix + id + '-text',
    onClose: () => toggle(id),
    onReadFull: () => remember(id),
  });
  return {selected, toggle, trigger, panel, remember};
}
