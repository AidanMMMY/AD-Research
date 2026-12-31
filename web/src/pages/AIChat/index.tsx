import { LocalFilter, Retry, safeSymbol } from '@/components/workflow/ResearchTools';
import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Button, List, Popconfirm } from 'antd';
import {
  PlusOutlined,
  DeleteOutlined,
  RobotOutlined,
} from '@ant-design/icons';
import type { ChatSession } from '@/api/chat';
import AISetupBanner from '@/components/AISetupBanner';
import PageShell from '@/components/PageShell';
import EmptyState from '@/components/EmptyState';
import PageHeader from '@/components/PageHeader';
import LoadingBlock from '@/components/LoadingBlock';
import { useIsMobile } from '@/hooks/useBreakpoint';
import AIChatConversation from './AIChatConversation';
import { useAIChatController } from './useAIChatController';
import { useAIChatSheetStore } from './aiChatSheetStore';

/**
 * /chat — the AI assistant full page.
 *
 * Desktop: sessions sidebar + conversation (unchanged). Mobile: the page
 * stays for deep links (/chat?symbol=…) and session management, while
 * day-to-day chatting moves to the global BottomSheet (方向 D) — the
 * banner below offers one tap into that sheet mode. Both surfaces share
 * one controller state (active session + draft via useAIChatSheetStore,
 * messages via react-query), so switching between them is seamless.
 */
export default function AIChat() {
  const isMobile = useIsMobile();
  const [searchParams, setSearchParams] = useSearchParams();
  const symbolFromUrl = safeSymbol(searchParams.get('symbol'));
  const [term,setTerm] = useState('');
  const showDraft = Boolean(symbolFromUrl) || searchParams.get('review') === '1';
  const openSheet = useAIChatSheetStore((s) => s.openSheet);
  const controller = useAIChatController();
  const {
    sessions,
    sessionsLoading,
    activeSession,
    setActiveSession,
    createMutation,
    deleteMutation,
    setInput,
  } = controller;

  // A shared link may prefill a draft but must never submit a message.
  useEffect(() => {
    if (!symbolFromUrl) return;
    if (!useAIChatSheetStore.getState().draft) setInput(`帮我看看 ${symbolFromUrl.slice(0, 40)}`);
  }, [symbolFromUrl, setInput]);

  const showSidebar = !isMobile || (!activeSession && !showDraft);

  // ── 页内键盘避让（2026-08-03 移动端审计）────────────────────────────
  // iOS/Android 弹出键盘只缩 visualViewport、不触发 window resize，
  // calc(100dvh - 220px) 的布局高度不变 → 输入栏被键盘遮住。
  // 参照 BottomSheet 的 avoidKeyboard：监听 visualViewport.resize，
  // 把聊天布局高度钉进可视区域（220px 与 styles.css 的占位经验值对齐）。
  const layoutRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!isMobile) return;
    const vv = window.visualViewport;
    const el = layoutRef.current;
    if (!vv || !el) return;
    const apply = () => {
      el.style.height = `${Math.max(280, vv.height - 220)}px`;
    };
    apply();
    vv.addEventListener('resize', apply);
    return () => {
      vv.removeEventListener('resize', apply);
      el.style.height = '';
    };
  }, [isMobile]);

  const sidebar = (
    <div className="phase5c-chat-sidebar">
      <Button
        type="primary"
        icon={<PlusOutlined />}
        disabled={controller.offline} loading={createMutation.isPending}
        onClick={() => createMutation.mutate()}
        block
      >
        新对话
      </Button>

      {!!sessions?.length && <LocalFilter value={term} onChange={setTerm} label="搜索历史会话" />}
      <div className="phase5c-chat-sidebar__list">
        {controller.sessionsFailed ? <Retry label="会话列表" onRetry={controller.reloadSessions} /> : sessionsLoading ? (
          <LoadingBlock size="md" />
        ) : !sessions?.length ? (
          <EmptyState title="暂无对话" description={controller.offline ? '生成服务暂不可用' : '点击「新建对话」开始你的第一次 AI 投研对话'} />
        ) : (
          <List
            className="ad-list-compact"
            dataSource={sessions.filter(s=>(s.title||'新对话').toLowerCase().includes(term.trim().toLowerCase()))}
            locale={{emptyText:'未找到匹配会话'}}
            renderItem={(s: ChatSession) => (
              <button
                type="button"
                onClick={() => setActiveSession(s.id)}
                className={`phase5c-chat-sidebar__item ${activeSession === s.id ? 'phase5c-chat-sidebar__item--active' : ''}`}
              >
                <span className="phase5c-chat-sidebar__title">
                  {s.title || '新对话'}
                </span>
                <Popconfirm
                  title="删除此对话？"
                  onConfirm={(e) => {
                    e?.stopPropagation();
                    deleteMutation.mutate(s.id);
                  }}
                  onCancel={(e) => e?.stopPropagation()}
                >
                  <DeleteOutlined
                    className="phase5c-chat-sidebar__delete"
                    onClick={(e) => e.stopPropagation()}
                  />
                </Popconfirm>
              </button>
            )}
          />
        )}
      </div>
    </div>
  );

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <AISetupBanner assistant />
      <PageHeader
        eyebrow="AI"
        title="AI 助手"
        description="先整理问题，手动发送才调用模型。核实重要数字时请附原文和日期。"
      />
      {/* 方向 D: on mobile the assistant primarily lives in the global
          BottomSheet (reachable from any page via the floating button).
          This entry opens it from /chat too — the conversation is shared,
          so the user picks up right where the page left off. */}
      {isMobile && (
        <div className="phase5c-sheet-entry">
          <span className="phase5c-sheet-entry__hint">
            在其他页面点顶部助手图标，即可边读边问
          </span>
          <Button
            size="small"
            type="primary"
            ghost
            icon={<RobotOutlined />}
            onClick={openSheet}
          >
            浮层打开
          </Button>
        </div>
      )}
      <div className="phase5c-chat-layout" ref={layoutRef}>
        {(showSidebar || !isMobile) && sidebar}
        {(!showSidebar || !isMobile) && (
          <AIChatConversation
            controller={controller}
            variant="page"
            showBack={isMobile}
            onBack={() => { setActiveSession(null);
              const next = new URLSearchParams(searchParams);
              next.delete('symbol'); next.delete('review');
              setSearchParams(next, {replace:true}); }}
          />
        )}
      </div>
    </PageShell>
  );
}
