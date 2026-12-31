import { useAIStatus } from '@/components/AISetupBanner';
import { useAuthStore } from '@/stores/auth';
import { message } from 'antd';
import { useRef } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { chatApi } from '@/api/chat';
import { useStepStream } from '@/hooks/useStepStream';
import { useAIChatSheetStore } from './aiChatSheetStore';

const STEP_DEFS = [
  { id: 'fetch', label: '准备上下文' },
  { id: 'llm', label: '调用大模型' },
  { id: 'stream', label: '生成回答' },
];

/**
 * Shared controller for the AI assistant conversation — used by both the
 * /chat page and the global mobile BottomSheet (方向 D).
 *
 * What lives here vs. elsewhere:
 *  - ``activeSession`` / ``draft`` come from ``useAIChatSheetStore`` so
 *    they survive the sheet unmounting on close.
 *  - ``sessions`` / ``messages`` come from react-query — closing the
 *    sheet keeps the cache, so reopening is instant.
 *  - ``sending`` is shared, while ``steps`` / ``streamedText`` are per-instance: if the
 *    sheet closes mid-stream the visual typewriter state is dropped, but
 *    the underlying stream promise keeps running (nobody aborts it) and
 *    the trailing ``invalidateQueries`` still lands, so the finished
 *    reply is there when the sheet reopens.
 */
export function useAIChatController(visible = true) {
  const readiness = useAIStatus(visible, true);
  const offline = readiness.isError || !readiness.data?.available;
  const queryClient = useQueryClient();
  const activeSession = useAIChatSheetStore((s) => s.activeSession);
  const setActiveSession = useAIChatSheetStore((s) => s.setActiveSession);
  const input = useAIChatSheetStore((s) => s.draft);
  const setInput = useAIChatSheetStore((s) => s.setDraft);
  const generation = useAuthStore(s=>s.session);
  const sending = useAIChatSheetStore(s=>s.sendingSession===generation);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const { steps, streamedText, start, finish, reset, appendStreamed } =
    useStepStream(STEP_DEFS);

  const { data: sessions, isLoading: sessionsLoading, isError:sessionsFailed, refetch:reloadSessions } = useQuery({
    queryKey: ['chat-sessions', generation], enabled:visible,
    queryFn: () => chatApi.listSessions().then((r) => r.data),
  });

  const { data: messages, isLoading: messagesLoading, isError:messagesFailed, refetch:reloadMessages } = useQuery({
    queryKey: ['chat-messages', activeSession, generation],
    queryFn: () =>
      activeSession
        ? chatApi.getMessages(activeSession).then((r) => r.data)
        : Promise.resolve([]),
    enabled: visible && !!activeSession,
  });

  const createMutation = useMutation({
    mutationFn: () => chatApi.createSession('新对话', true),
    onSuccess: (resp) => {
      if(generation !== useAuthStore.getState().session) return;
      queryClient.invalidateQueries({ queryKey: ['chat-sessions'] });
      setActiveSession(resp.data.id);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => chatApi.deleteSession(id),
    onSuccess: (_, deleted) => {
      queryClient.invalidateQueries({ queryKey: ['chat-sessions'] });
      if (activeSession === deleted) {
        setActiveSession(null);
      }
    },
  });

  const handleSend = async (override?: string) => {
    if (offline) return;
    const session = useAuthStore.getState().session;
    const content = override ?? input;
    if (!content.trim() || generation !== session || useAIChatSheetStore.getState().sendingSession===session) return;
    if (override === undefined) {
      setInput('');
    }
    useAIChatSheetStore.setState({sendingSession:session});
    reset(STEP_DEFS);
    try {
      // Empty-state first message: no session yet — create one on the fly
      // before streaming, so the input bar works without a sidebar click.
      let sessionId = activeSession;
      if (!sessionId) {
        const resp = await createMutation.mutateAsync();
        sessionId = resp.data.id;
      }
      start('fetch');
      await new Promise((r) => setTimeout(r, 120));
      finish('fetch', 'done');
      start('llm');
      if(session !== useAuthStore.getState().session) return;
      // Real SSE stream — parses meta/delta/done frames server-side.

      await new Promise<void>((resolve, reject) => {
        chatApi.streamMessage(sessionId!, content, {
          onDelta: (chunk) => {

            if (session === useAuthStore.getState().session) appendStreamed(chunk);
          },
          onDone: ({ message_id }) => {
            if (message_id == null) {
              finish('stream', 'error');
              reject(new Error('回答未完成'));
              return;
            }
            finish('llm', 'done');
            finish('stream', 'done');
            resolve();
          },
          onError: (err) => {
            finish('llm', 'error');
            reject(new Error(err.error));
          },
        }, true).catch(reject);
      });
      queryClient.invalidateQueries({ queryKey: ['chat-messages', sessionId] });
    } catch {
      if (session === useAuthStore.getState().session) {
        if (!useAIChatSheetStore.getState().draft) setInput(content);
        void readiness.refetch();
        message.warning('发送未完成，请核对会话后手动重试');
      }
      finish('llm', 'error');
    } finally {
      if (useAIChatSheetStore.getState().sendingSession===session)
        useAIChatSheetStore.setState({sendingSession:null});
    }
  };

  return {
    assistantStatus: readiness.data, offline, sessions, sessionsFailed, reloadSessions, messagesFailed, reloadMessages,
    sessionsLoading,
    activeSession,
    setActiveSession,
    messages,
    messagesLoading,
    input,
    setInput,
    sending,
    steps,
    streamedText,
    messagesEndRef,
    createMutation,
    deleteMutation,
    handleSend,
  };
}

export type AIChatController = ReturnType<typeof useAIChatController>;
