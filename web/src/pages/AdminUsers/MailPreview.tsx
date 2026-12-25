import { useState } from 'react';
import { Alert, Button, Modal, Select, Segmented, Spin, message } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { adminUsersApi } from '@/api';
import type { UserAdminItem } from '@/types/user';

const options = [
  ['opening', '开户通知'],
  ['reset', '管理员重置密码'],
  ['verify', '注册验证'],
  ['recover', '用户找回密码'],
  ['registered', '账号已存在提醒'],
  ['desk_verify', '提醒邮箱验证'],
  ['reminder', '研究提醒'],
  ['digest', '每日研报'],
].map(([value, label]) => ({ value, label }));

interface Props {
  users: UserAdminItem[];
  adminId?: number;
  onClose: () => void;
}
export default function MailPreview({ users, adminId, onClose }: Props) {
  const [kind, setKind] = useState('opening');
  const [mode, setMode] = useState('desktop');
  const [targetId, setTargetId] = useState<number>();
  const [sending, setSending] = useState(false);
  const [confirmation, setConfirmation] = useState<UserAdminItem>();
  const recipients = users.filter(
    (u) => u.is_active && u.email && (u.id === adminId || u.mail_tester),
  );
  const target =
    targetId === undefined
      ? (recipients.find((u) => u.id === adminId) ?? recipients[0])
      : recipients.find((u) => u.id === targetId);
  const preview = useQuery({
    queryKey: ['mail-preview', kind],
    queryFn: async () => (await adminUsersApi.preview(kind)).data,
    staleTime: 60000,
  });
  async function send() {
    if (!confirmation?.email || sending) return;
    setSending(true);
    try {
      const { data } = await adminUsersApi.sendSample(kind, confirmation.id, confirmation.email);
      if (data.accepted) message.success('邮件服务器已接受样信，请查收');
      else message.warning('样信提交未确认，请稍后检查收件箱');
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } }).response?.data?.detail;
      message.warning(typeof detail === 'string' ? detail : '样信提交未确认，请核对邮件通道');
    } finally {
      setSending(false);
      setConfirmation(undefined);
    }
  }
  return (
    <>
      <Modal open title="邮件预览" width={820} onCancel={onClose} footer={null}>
        <div className="mail-preview-tools">
          <Select aria-label="邮件类型" options={options} value={kind} onChange={setKind} />
          <Segmented
            value={mode}
            onChange={(s) => setMode(String(s))}
            options={[
              { label: '桌面', value: 'desktop' },
              { label: '手机', value: 'mobile' },
              { label: '纯文本', value: 'text' },
            ]}
          />
        </div>
        {preview.isLoading ? (
          <Spin />
        ) : preview.data ? (
          <>
            <div className="account-confirm">{preview.data.subject}</div>
            <div className="mail-preview-space">
              {mode === 'text' ? (
                <pre>{preview.data.text}</pre>
              ) : (
                <iframe
                  title="样信内容"
                  sandbox=""
                  referrerPolicy="no-referrer"
                  style={{ maxWidth: mode === 'mobile' ? 393 : '100%' }}
                  srcDoc={preview.data.html}
                />
              )}
            </div>
          </>
        ) : (
          <Alert type="error" message="预览加载失败" />
        )}
        <p className="account-note">使用示例资料。预览不会发信或修改密码，实际排版以收件箱为准。</p>
        {recipients.length ? (
          <div className="mail-preview-tools">
            <Select
              aria-label="样信收件人"
              value={target?.id}
              onChange={setTargetId}
              options={recipients.map((u) => ({
                value: u.id,
                label: `${u.username} · ${u.email}`,
              }))}
            />
            <Button
              type="primary"
              disabled={!target || !preview.data}
              onClick={() => setConfirmation(target)}
            >
              发送样信
            </Button>
          </div>
        ) : (
          <Alert
            type="info"
            showIcon
            message="请先在用户管理中补全当前管理员或 Aidan 的邮箱，再发送样信。"
          />
        )}
      </Modal>
      <Modal
        open={!!confirmation}
        title="确认样信收件人"
        onCancel={() => {
          if (!sending) setConfirmation(undefined);
        }}
        onOk={send}
        confirmLoading={sending}
        okText="确认发送"
        cancelButtonProps={{ disabled: sending }}
      >
        <strong className="account-recipient">{confirmation?.email}</strong>
        <p>
          将发送一封「{options.find((o) => o.value === kind)?.label}
          」样信，示例凭据无效，不会操作真实账号。
        </p>
      </Modal>
    </>
  );
}
