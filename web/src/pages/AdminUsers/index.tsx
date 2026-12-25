import { useEffect, useRef, useState } from 'react';
import type { AxiosError } from 'axios';
import {
  Alert,
  Table,
  Button,
  Modal,
  Form,
  Input,
  Select,
  Switch,
  Tooltip,
  Typography,
  message,
  Popconfirm,
} from 'antd';
import { PlusOutlined, DeleteOutlined, KeyOutlined } from '@ant-design/icons';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import { useBreakpoint } from '@/hooks/useBreakpoint';
import './styles.css';
import ThemeTag from '@/components/ThemeTag';
import { useAdminUsers } from '@/hooks/useAdminUsers';
import { useAuthStore } from '@/stores/auth';
import type {
  PasswordResetRequest,
  UserAdminItem,
  UserCreateRequest,
  UserUpdateRequest,
} from '@/types/user';
import { validatePassword } from '@/utils/passwordPolicy';

const ROLE_OPTIONS = [
  { label: '管理员', value: 'admin' },
  { label: '普通用户', value: 'user' },
];

/** Blank is allowed: the backend generates a random initial password. */
const optionalPasswordRule = {
  validator: (_: unknown, value: string) => {
    if (!value) return Promise.resolve();
    const error = validatePassword(value);
    return error ? Promise.reject(new Error(error)) : Promise.resolve();
  },
};

export default function AdminUsers() {
  const { user: currentUser } = useAuthStore();
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [isEditOpen, setIsEditOpen] = useState(false);
  const [isResetOpen, setIsResetOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<UserAdminItem | null>(null);
  // Only the separate legacy administrative reset can show a replacement password.
  const [initialPasswordInfo, setInitialPasswordInfo] = useState<{
    username: string;
    password: string;
  } | null>(null);
  const [createForm] = Form.useForm();
  const active = Form.useWatch('is_active', createForm);
  const creatingAdmin = Form.useWatch('role', createForm) === 'admin';
  const recipient = Form.useWatch('email', createForm)?.trim().toLowerCase();
  // Leave room for a wide sidebar and all six columns before using the table.
  const compact = !useBreakpoint().xl;
  const [editForm] = Form.useForm();
  const [resetForm] = Form.useForm();

  const {
    users,
    isLoading,
    error,
    refetch,
    resendOpening,
    isSending,
    create,
    update,
    delete: deleteUser,
    resetPassword,
    resetCreateMutation,
    resetResetPasswordMutation,
    isCreating,
    isResettingPassword,
  } = useAdminUsers();

  const isSelf = (record: UserAdminItem) => record.username === currentUser?.username;

  const [invitation, setInvitation] = useState<UserAdminItem | null>(null);
  const [now, setNow] = useState(Date.now);
  const busy = useRef(false);
  const nextDeadline = Math.min(
    ...users.flatMap((user) =>
      [user.resend_after, user.delivery === 'sent' && user.opening_expires_at]
        .map((at) => (at ? Date.parse(at) : 0))
        .filter((at) => at > now),
    ),
  );
  useEffect(() => {
    if (!Number.isFinite(nextDeadline)) return;
    const remaining = nextDeadline - Date.now();
    const timer = window.setTimeout(
      () => setNow(Date.now()),
      Math.max(0, remaining <= 300000 ? Math.min(1000, remaining) : remaining),
    );
    return () => window.clearTimeout(timer);
  }, [nextDeadline, now]);

  const notify = (data: UserAdminItem, fresh: boolean) => {
    const prefix = fresh ? '账号已创建。' : '';
    if (data.delivery === 'failed') {
      message.warning(
        `${prefix}邮件提交未确认，临时密码不可用。请在此账号下重发，无需重新建号。`,
        8,
      );
    } else if (data.delivery === 'sent') {
      message.success(`${prefix}邮件服务器已接受开户信，请收件人查收。`);
    } else if (data.delivery === 'pending') {
      message.info('账号已创建并禁用。启用后请在列表中点击「发送开户信」。');
    } else {
      message.info('请刷新列表核对开户信状态。');
    }
  };

  const handleCreate = async (values: UserCreateRequest) => {
    if (busy.current || isCreating) return;
    busy.current = true;
    try {
      const { data } = await create({
        username: values.username.trim(),
        email: values.email.trim().toLowerCase(),
        role: values.role,
        is_active: values.is_active,
      });
      resetCreateMutation();
      setIsCreateOpen(false);
      createForm.resetFields();
      setNow(Date.now());
      notify(data, true);
    } catch (error) {
      const response = (error as AxiosError<{ detail?: string }>).response;
      const detail = response?.data?.detail;
      if (!response || response.status >= 500) {
        setIsCreateOpen(false);
        createForm.resetFields();
        message.warning('创建结果待确认，请先刷新列表核对用户名和邮箱，避免重复提交。', 8);
      } else {
        message.error(typeof detail === 'string' ? detail : '请核对用户名及邮箱格式');
      }
    } finally {
      busy.current = false;
    }
  };

  const handleSend = async () => {
    if (!invitation?.opening_version || busy.current || isSending) return;
    busy.current = true;
    try {
      const { data } = await resendOpening({
        id: invitation.id,
        version: invitation.opening_version,
      });
      notify(data, false);
    } catch (error) {
      const detail = (error as AxiosError<{ detail?: string }>).response?.data?.detail;
      message.warning(typeof detail === 'string' ? detail : '提交结果待确认，请先刷新列表核对。');
    } finally {
      setNow(Date.now());
      setInvitation(null);
      busy.current = false;
    }
  };

  const handleEdit = async (values: UserUpdateRequest) => {
    if (!editingUser) return;
    try {
      await update({
        id: editingUser.id,
        data: {
          role: values.role,
          is_active: values.is_active,
        },
      });
      message.success(
        editingUser.delivery === 'pending' && values.is_active
          ? '账号已启用，请核对邮箱并发送开户信'
          : '更新成功',
      );
      setIsEditOpen(false);
      setEditingUser(null);
      editForm.resetFields();
    } catch {
      message.error('更新失败');
    }
  };

  const handleDelete = async (record: UserAdminItem) => {
    try {
      await deleteUser(record.id);
      message.success('删除成功');
    } catch {
      message.error('删除失败');
    }
  };

  const handleResetPassword = async (values: PasswordResetRequest) => {
    if (!editingUser || isResettingPassword) return;
    try {
      const { data } = await resetPassword({
        id: editingUser.id,
        data: { new_password: values.new_password || undefined },
      });
      if (data.initial_password) {
        setInitialPasswordInfo({
          username: editingUser.username,
          password: data.initial_password,
        });
      }
      resetResetPasswordMutation();
      message.success('密码重置成功');
      setIsResetOpen(false);
      setEditingUser(null);
      resetForm.resetFields();
    } catch (err) {
      const detail = (err as AxiosError<{ detail?: string }>).response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : '密码重置失败');
    }
  };

  const openEdit = (record: UserAdminItem) => {
    setEditingUser(record);
    editForm.setFieldsValue({
      role: record.role,
      is_active: record.is_active,
    });
    setIsEditOpen(true);
  };

  const openReset = (record: UserAdminItem) => {
    setEditingUser(record);
    resetForm.resetFields();
    setIsResetOpen(true);
  };

  const pending = (row: UserAdminItem) => !!row.delivery && row.delivery !== 'completed';
  const eligible = (row: UserAdminItem) => !row.resend_after || Date.parse(row.resend_after) <= now;
  const stamp = (value?: string | null) =>
    value
      ? new Date(value).toLocaleString('zh-CN', {
          timeZone: 'Asia/Shanghai',
          month: '2-digit',
          day: '2-digit',
          hour: '2-digit',
          minute: '2-digit',
          hour12: false,
        })
      : '—';
  const deliveryStatus = (row: UserAdminItem) => {
    if (row.delivery === 'completed')
      return row.must_change_password ? (
        '重置后待改密'
      ) : (
        <ThemeTag variant="success">已完成首登改密</ThemeTag>
      );
    if (!row.delivery) return row.must_change_password ? '待改密' : '—';
    if (!row.is_active) return '启用后可发信';
    if (row.delivery === 'pending') return <ThemeTag variant="warning">待发送</ThemeTag>;
    if (row.delivery === 'sending' && !eligible(row)) return '提交中…';
    if (row.delivery === 'failed' || row.delivery === 'sending') {
      return <ThemeTag variant="error">提交未确认 · 待重发</ThemeTag>;
    }
    if (!row.opening_expires_at || Date.parse(row.opening_expires_at) <= now) {
      return <ThemeTag variant="warning">临时密码已过期</ThemeTag>;
    }
    return (
      <div className="account-mail-status">
        <ThemeTag variant="accent">已提交 · 待改密</ThemeTag>
        <small>{stamp(row.opening_expires_at)} 前有效</small>
      </div>
    );
  };
  const identity = (row: UserAdminItem) => (
    <div className="account-identity">
      <div>
        <strong>{row.username}</strong>
        {isSelf(row) && <small> · 我</small>}
        {!compact && <small> · ID {row.id}</small>}
      </div>
      {row.email && <span>{row.email}</span>}
    </div>
  );
  const role = (row: UserAdminItem) => (row.role === 'admin' ? '管理员' : '普通用户');
  const status = (row: UserAdminItem) =>
    row.is_active ? <ThemeTag variant="success">启用</ThemeTag> : <ThemeTag>禁用</ThemeTag>;
  const actions = (row: UserAdminItem) => {
    if (isSelf(row)) return <span className="account-note">当前账号</span>;
    const initial = row.delivery === 'pending';
    const seconds = row.resend_after ? Math.ceil((Date.parse(row.resend_after) - now) / 1000) : 0;
    return (
      <div className="account-actions">
        <Button size="small" onClick={() => openEdit(row)}>
          编辑
        </Button>
        {pending(row) ? (
          row.is_active && (
            <Button
              size="small"
              type="link"
              disabled={!eligible(row) || isSending || !row.email}
              onClick={() => setInvitation(row)}
            >
              {seconds > 0 ? `${seconds} 秒后可重发` : initial ? '发送开户信' : '重发开户信'}
            </Button>
          )
        ) : (
          <Tooltip title="重置密码">
            <Button
              size="small"
              type="text"
              icon={<KeyOutlined />}
              onClick={() => openReset(row)}
              aria-label="重置密码"
            />
          </Tooltip>
        )}
        <Popconfirm
          title="确认删除"
          description={`确定要删除用户 ${row.username} 吗？`}
          onConfirm={() => handleDelete(row)}
          okText="删除"
          cancelText="取消"
          okButtonProps={{ danger: true }}
        >
          <Button
            size="small"
            type="text"
            danger
            icon={<DeleteOutlined />}
            aria-label={`删除用户 ${row.username}`}
          />
        </Popconfirm>
      </div>
    );
  };
  const columns = [
    { title: '账号与邮箱', render: (_: unknown, row: UserAdminItem) => identity(row) },
    { title: '角色', width: 96, render: (_: unknown, row: UserAdminItem) => role(row) },
    { title: '状态', width: 76, render: (_: unknown, row: UserAdminItem) => status(row) },
    {
      title: '开户进度',
      width: 175,
      render: (_: unknown, row: UserAdminItem) => deliveryStatus(row),
    },
    {
      title: '创建时间',
      width: 136,
      dataIndex: 'created_at',
      render: (value?: string) =>
        value ? new Date(value).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' }) : '—',
    },
    { title: '操作', width: 228, render: (_: unknown, row: UserAdminItem) => actions(row) },
  ];

  return (
    <PageShell maxWidth="wide">
      <PageHeader
        title="用户管理"
        description="开户信只发送到账号绑定的邮箱。已提交表示邮件服务器已接受，实际送达需由收件人确认。"
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setIsCreateOpen(true)}>
            新增用户
          </Button>
        }
      />
      <div className="account-toolbar">
        <strong>用户列表 · {users.length}</strong>
        <span className="account-note">北京时间</span>
        <Button size="small" type="text" onClick={() => void refetch()}>
          刷新状态
        </Button>
      </div>
      {error && <Alert type="error" showIcon message="用户列表读取失败，请刷新状态后重试" />}
      {compact ? (
        <div className="account-rows">
          {isLoading && <div role="status">正在读取用户列表…</div>}
          {users.map((row) => (
            <article key={row.id}>
              <div className="account-line">
                {identity(row)}
                {status(row)}
              </div>
              <div className="account-line">
                <span>
                  {role(row)} · ID {row.id}
                </span>
                {deliveryStatus(row)}
              </div>
              {row.created_at && (
                <small className="account-note">
                  创建于{' '}
                  {new Date(row.created_at).toLocaleDateString('zh-CN', {
                    timeZone: 'Asia/Shanghai',
                  })}
                </small>
              )}
              {actions(row)}
            </article>
          ))}
        </div>
      ) : (
        <Table
          dataSource={users}
          columns={columns}
          rowKey="id"
          size="small"
          loading={isLoading}
          tableLayout="fixed"
          pagination={false}
        />
      )}

      <Modal
        title="新增用户"
        open={isCreateOpen}
        okText={active === false ? '创建禁用账号' : '创建账号并发送开户信'}
        confirmLoading={isCreating}
        closable={!isCreating}
        maskClosable={false}
        keyboard={!isCreating}
        cancelButtonProps={{ disabled: isCreating }}
        onCancel={() => {
          if (!isCreating) {
            setIsCreateOpen(false);
            createForm.resetFields();
          }
        }}
        onOk={() => createForm.submit()}
        width={470}
        destroyOnClose
      >
        <Form
          form={createForm}
          layout="vertical"
          onFinish={handleCreate}
          disabled={isCreating}
          initialValues={{ role: 'user', is_active: true }}
          className="account-create"
          autoComplete="off"
        >
          <Form.Item
            name="username"
            label="用户名"
            rules={[
              {
                required: true,
                whitespace: true,
                max: 50,
                message: '请输入用户名，最多 50 个字符',
              },
            ]}
          >
            <Input placeholder="用户名" maxLength={50} />
          </Form.Item>
          <Form.Item
            name="email"
            label="收件邮箱"
            rules={[
              {
                required: true,
                type: 'email',
                max: 254,
                transform: (v?: string) => v?.trim(),
                message: '请输入有效的邮箱地址',
              },
            ]}
            extra="该邮箱将绑定账号，请核对收件人。"
          >
            <Input
              placeholder="friend@example.com"
              type="email"
              autoComplete="off"
              autoCapitalize="none"
            />
          </Form.Item>
          <div className="account-options">
            <Form.Item name="role" label="角色" rules={[{ required: true, message: '请选择角色' }]}>
              <Select options={ROLE_OPTIONS} />
            </Form.Item>
            <Form.Item name="is_active" label="启用账号" valuePropName="checked">
              <Switch />
            </Form.Item>
          </div>
          <Alert
            type={active === false || creatingAdmin ? 'warning' : 'info'}
            showIcon
            description={
              active !== false && creatingAdmin && (
                <strong className="account-recipient">
                  {recipient || '收件人'} 将获得管理员权限，请再次核对邮箱。
                </strong>
              )
            }
            message={
              active === false
                ? '暂不发送开户信。启用后，在列表中选择「发送开户信」。'
                : '系统将发送登录链接、用户名和随机临时密码。密码 24 小时内有效，首次登录须改密。'
            }
          />
        </Form>
      </Modal>

      <Modal
        open={!!invitation}
        title={invitation?.delivery === 'pending' ? '发送开户信' : '重发开户信'}
        okText="确认发送"
        confirmLoading={isSending}
        closable={!isSending}
        maskClosable={false}
        cancelButtonProps={{ disabled: isSending }}
        keyboard={!isSending}
        onCancel={() => {
          if (!isSending) setInvitation(null);
        }}
        onOk={handleSend}
      >
        {invitation && identity(invitation)}
        <p className="account-confirm">
          请核对上方收件人。本次将签发新的临时密码，旧密码和此前的登录会话立即失效。即使发信失败，也需重新发送。
        </p>
      </Modal>

      {/* Edit Modal */}
      <Modal
        title="编辑用户"
        open={isEditOpen}
        onCancel={() => {
          setIsEditOpen(false);
          setEditingUser(null);
          editForm.resetFields();
        }}
        onOk={() => editForm.submit()}
        width={400}
        destroyOnClose
      >
        <Form form={editForm} layout="vertical" onFinish={handleEdit}>
          <Form.Item name="role" label="角色" rules={[{ required: true, message: '请选择角色' }]}>
            <Select options={ROLE_OPTIONS} />
          </Form.Item>
          <Form.Item name="is_active" label="启用状态" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Form>
      </Modal>

      {/* Reset Password Modal */}
      <Modal
        title={`重置密码 - ${editingUser?.username || ''}`}
        open={isResetOpen}
        confirmLoading={isResettingPassword}
        closable={!isResettingPassword}
        maskClosable={!isResettingPassword}
        keyboard={!isResettingPassword}
        cancelButtonProps={{ disabled: isResettingPassword }}
        onCancel={() => {
          if (isResettingPassword) return;
          setIsResetOpen(false);
          setEditingUser(null);
          resetForm.resetFields();
        }}
        onOk={() => resetForm.submit()}
        width={400}
        destroyOnClose
      >
        <Form form={resetForm} layout="vertical" onFinish={handleResetPassword}>
          <Form.Item
            name="new_password"
            label="新密码（可选）"
            rules={[optionalPasswordRule]}
            extra="至少 8 位，含英文字母和数字；重置后用户下次登录需修改"
          >
            <Input.Password placeholder="留空则自动生成" autoComplete="new-password" />
          </Form.Item>
        </Form>
      </Modal>

      {/* One-time initial password. No "show again" path exists: closing
          this modal discards the only plaintext copy held by the UI. */}
      <Modal
        title="重置密码（仅显示一次）"
        open={initialPasswordInfo !== null}
        onCancel={() => setInitialPasswordInfo(null)}
        footer={
          <Button type="primary" onClick={() => setInitialPasswordInfo(null)}>
            我已保存
          </Button>
        }
        width={480}
        destroyOnClose
      >
        {initialPasswordInfo && (
          <>
            <Typography.Paragraph>
              密码已重置，未发送邮件。此密码只显示一次，用户下次登录须改密。请复制并安全地转交给用户
              <Typography.Text strong> {initialPasswordInfo.username}</Typography.Text>。
            </Typography.Paragraph>
            <Typography.Paragraph>
              <Typography.Text
                code
                copyable={{ text: initialPasswordInfo.password, tooltips: ['复制密码', '已复制'] }}
                style={{ fontSize: 16 }}
              >
                {initialPasswordInfo.password}
              </Typography.Text>
            </Typography.Paragraph>
          </>
        )}
      </Modal>
    </PageShell>
  );
}
