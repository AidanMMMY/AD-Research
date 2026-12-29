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
  message,
  Popconfirm,
} from 'antd';
import { PlusOutlined, DeleteOutlined, EditOutlined, KeyOutlined } from '@ant-design/icons';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import { useBreakpoint } from '@/hooks/useBreakpoint';
import './styles.css';
import ThemeTag from '@/components/ThemeTag';
import { useAdminUsers } from '@/hooks/useAdminUsers';
import { useAuthStore } from '@/stores/auth';
import type { UserAdminItem, UserCreateRequest, UserUpdateRequest } from '@/types/user';
import MailPreview from './MailPreview';

const ROLE_OPTIONS = [
  { label: '管理员', value: 'admin' },
  { label: '普通用户', value: 'user' },
];

const beijing = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

function stamp(value?: string | null, label = '', dateOnly = false) {
  if (!value || !Number.isFinite(Date.parse(value))) return '—';
  const [date, time] = beijing.format(new Date(value)).split(' ');
  return <time className="account-time" dateTime={value}>
    {date}{!dateOnly && <span>{time}{label && ' ' + label}</span>}
  </time>;
}

export default function AdminUsers() {
  const { user: currentUser } = useAuthStore();
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [isEditOpen, setIsEditOpen] = useState(false);
  const [isResetOpen, setIsResetOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<UserAdminItem | null>(null);
  const [createForm] = Form.useForm();
  const active = Form.useWatch('is_active', createForm);
  const creatingAdmin = Form.useWatch('role', createForm) === 'admin';
  const recipient = Form.useWatch('email', createForm)?.trim().toLowerCase();
  // Leave room for a wide sidebar and all six columns before using the table.
  const compact = !useBreakpoint().xl;
  const [editForm] = Form.useForm();
  const [previewOpen, setPreviewOpen] = useState(false);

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
    isUpdating,
    isResettingPassword,
  } = useAdminUsers();

  const isSelf = (record: UserAdminItem) => record.id === currentUser?.id;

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
      message.success(
        `${prefix}邮件服务器已接受${data.reset_notice ? '重置信' : '开户信'}，请核对收件邮箱并查看垃圾邮件。实际送达尚未确认。`,
      );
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
        nickname: values.nickname?.trim() || undefined,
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
    if (!editingUser || isUpdating || busy.current) return;
    busy.current = true;
    try {
      const username = values.username?.trim();
      const email = values.email?.trim().toLowerCase();
      const { data } = await update({
        id: editingUser.id,
        data: {
          ...(username !== editingUser.username && { username }),
          ...(email && email !== editingUser.email && { email }),
          nickname: values.nickname?.trim() || null,
          expected_updated_at: editingUser.updated_at,
          ...(!isSelf(editingUser) && { role: values.role, is_active: values.is_active }),
        },
      });
      if (currentUser && currentUser.id === data.id) {
        useAuthStore
          .getState()
          .setUser({ ...currentUser, username: data.username, nickname: data.nickname });
      }
      message.success(
        data.delivery === 'pending' && data.is_active
          ? '资料已更新，请核对邮箱后重新发送临时密码'
          : '资料已更新',
      );
      setIsEditOpen(false);
      setEditingUser(null);
      editForm.resetFields();
    } catch (err) {
      const detail = (err as AxiosError<{ detail?: string }>).response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : '请核对用户名、邮箱或刷新列表');
    } finally {
      busy.current = false;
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

  const handleResetPassword = async () => {
    if (!editingUser?.email || busy.current || isResettingPassword) return;
    busy.current = true;
    try {
      const { data } = await resetPassword({
        id: editingUser.id,
        data: {
          email: editingUser.email,
          username: editingUser.username,
          version: editingUser.opening_version ?? 0,
        },
      });
      resetResetPasswordMutation();
      notify(data, false);
    } catch (err) {
      const detail = (err as AxiosError<{ detail?: string }>).response?.data?.detail;
      message.warning(typeof detail === 'string' ? detail : '提交结果待确认，请先刷新列表核对。');
    } finally {
      setNow(Date.now());
      setIsResetOpen(false);
      setEditingUser(null);
      busy.current = false;
    }
  };

  const openEdit = (record: UserAdminItem) => {
    setEditingUser(record);
    editForm.setFieldsValue({
      username: record.username,
      nickname: record.nickname,
      email: record.email,
      role: record.role,
      is_active: record.is_active,
    });
    setIsEditOpen(true);
  };

  const openReset = (record: UserAdminItem) => {
    setEditingUser(record);

    setIsResetOpen(true);
  };

  const pending = (row: UserAdminItem) => !!row.delivery && row.delivery !== 'completed';
  const eligible = (row: UserAdminItem) => !row.resend_after || Date.parse(row.resend_after) <= now;
  const expiry = (row: UserAdminItem) =>
    row.delivery === 'sent' && row.must_change_password !== false && row.opening_expires_at
      ? Date.parse(row.opening_expires_at)
      : NaN;
  const passwordStatus = (row: UserAdminItem) => {
    if (row.delivery === 'completed' && !row.must_change_password)
      return <ThemeTag variant="success">{row.reset_notice ? '已完成重置改密' : '已完成首登改密'}</ThemeTag>;
    if (expiry(row) <= now) return <ThemeTag variant="warning">临时密码已过期</ThemeTag>;
    if (row.must_change_password === false || !pending(row)) return row.must_change_password ? '待改密' : '—';
    if (!row.is_active || row.delivery !== 'sent') return '临时密码未生效';
    if (!Number.isFinite(expiry(row))) return '有效性未知';
    return <ThemeTag variant="warning">{row.reset_notice ? '重置待改' : '首登待改'}</ThemeTag>;
  };
  const mailStatus = (row: UserAdminItem) => {
    if (!row.delivery) return row.email ? '无回执' : '未绑定邮箱';
    if (row.delivery === 'completed' && !row.opening_attempted_at) return '无回执';
    let receipt;
    if (row.delivery === 'pending') receipt = row.email ? '待发送' : '未绑定邮箱';
    else if (row.delivery === 'sending' && !eligible(row)) receipt = '提交中…';
    else if (row.delivery === 'failed' || row.delivery === 'sending')
      receipt = <ThemeTag variant="error">提交未确认 · 待重发</ThemeTag>;
    else if (row.delivery === 'sent') receipt = <ThemeTag variant="accent">服务器已接收</ThemeTag>;
    else receipt = '无独立回执';
    return <div className="account-mail-status">
      <small>{row.reset_notice ? '重置信' : '开户信'}</small>{receipt}
    </div>;
  };
  const details = [
    { title: '密码状态', width: '12%', value: passwordStatus },
    { title: '邮件通知', width: '14%', value: mailStatus },
    { title: '最近提交', width: '10%', value: (row: UserAdminItem) => stamp(row.opening_attempted_at) },
    { title: '临时密码有效期', width: '11%', value: (row: UserAdminItem) =>
      Number.isFinite(expiry(row)) && row.is_active
        ? <div className="account-expiry">{stamp(row.opening_expires_at, expiry(row) <= now ? '已过期' : '到期')}</div>
        : '—' },
  ];
  const identity = (row: UserAdminItem) => (
    <div className="account-identity">
      <div>
        <strong>{row.nickname || row.username}</strong>
        {row.nickname && <small> · {row.username}</small>}
        {isSelf(row) && <small> · 我</small>}
        {!compact && <small> · ID {row.id}</small>}
      </div>
      <span title={row.email || undefined}>{row.email || '待补邮箱'}</span>
    </div>
  );
  const role = (row: UserAdminItem) => (row.role === 'admin' ? '管理员' : '普通用户');
  const status = (row: UserAdminItem) =>
    row.is_active ? <ThemeTag variant="success">启用</ThemeTag> : <ThemeTag>禁用</ThemeTag>;
  const actions = (row: UserAdminItem) => {
    if (isSelf(row))
      return (
        <Button size="small" onClick={() => openEdit(row)}>
          编辑资料
        </Button>
      );
    const initial = row.delivery === 'pending';
    const seconds = row.resend_after ? Math.ceil((Date.parse(row.resend_after) - now) / 1000) : 0;
    return (
      <div className="account-actions">
        <Button size="small" type={compact ? 'default' : 'text'}
          icon={compact ? undefined : <EditOutlined />} aria-label="编辑" title="编辑"
          onClick={() => openEdit(row)}>
          {compact ? '编辑' : null}
        </Button>
        {pending(row) ? (
          row.is_active && (
            <Button
              size="small"
              type="link"
              disabled={!eligible(row) || isSending || !row.email}
              onClick={() => setInvitation(row)}
            >
              {seconds > 0
                ? `${seconds} 秒后可重发`
                : row.reset_notice
                  ? '重发重置信'
                  : initial
                    ? '发送开户信'
                    : '重发开户信'}
            </Button>
          )
        ) : !row.email || !row.is_active ? (
          <span className="account-note">{row.is_active ? '补邮箱后重置' : '已禁用'}</span>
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
    { title: '账号与邮箱', width: '17%', render: (_: unknown, row: UserAdminItem) => identity(row) },
    { title: '角色', width: '7%', render: (_: unknown, row: UserAdminItem) => role(row) },
    { title: '状态', width: '6%', render: (_: unknown, row: UserAdminItem) => status(row) },
    ...details.map(({ title, width, value }) => ({
      title, width, render: (_: unknown, row: UserAdminItem) => value(row),
    })),
    { title: '创建日', width: '9%', dataIndex: 'created_at', render: (value?: string) => stamp(value, '', true) },
    { title: '操作', render: (_: unknown, row: UserAdminItem) => actions(row) },
  ];

  return (
    <PageShell maxWidth="wide">
      <PageHeader
        title="用户管理"
        description="用户名或邮箱可登录。昵称仅用于显示。临时密码只发送至绑定邮箱。"
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setIsCreateOpen(true)}>
            新增用户
          </Button>
        }
      />
      <div className="account-toolbar">
        <strong>用户列表 · {users.length}</strong>
        <Button size="small" onClick={() => setPreviewOpen(true)}>
          邮件预览
        </Button>
        <Button size="small" type="text" onClick={() => void refetch()}>
          刷新状态
        </Button>
      </div>
      <p className="account-note account-help">
        所有时间均为北京时间。最近提交指系统发起邮件提交的时间，服务器接收不代表送达。临时密码自签发起 24 小时有效，重发或改密后失效。
      </p>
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
                <span>{role(row)} · ID {row.id}</span>
                <small className="account-note">创建日 {stamp(row.created_at, '', true)}</small>
              </div>
              <dl className="account-facts">
                {details.map(({ title, value }) => (
                  <div key={title}><dt>{title}</dt><dd>{value(row)}</dd></div>
                ))}
              </dl>
              {actions(row)}
            </article>
          ))}
        </div>
      ) : (
        <Table
          className="account-table"
          dataSource={users}
          columns={columns}
          rowKey="id"
          size="small"
          loading={isLoading}
          tableLayout="fixed"
          pagination={false}
        />
      )}

      {previewOpen && (
        <MailPreview
          users={users}
          adminId={currentUser?.id}
          onClose={() => setPreviewOpen(false)}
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
                pattern: /^[^@]+$/,
                max: 50,
                message: '请输入用户名，不能含 @，最多 50 个字符',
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
          <Form.Item name="nickname" label="昵称（选填）">
            <Input maxLength={32} placeholder="留空时显示用户名" />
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
              active !== false &&
              creatingAdmin && (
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
        title={
          invitation?.reset_notice
            ? '重发密码重置通知'
            : invitation?.delivery === 'pending'
              ? '发送开户信'
              : '重发开户信'
        }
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
        confirmLoading={isUpdating}
        maskClosable={false}
        closable={!isUpdating}
        keyboard={!isUpdating}
        cancelButtonProps={{ disabled: isUpdating }}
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
        <Form
          form={editForm}
          layout="vertical"
          onFinish={handleEdit}
          disabled={isUpdating}
          className="account-create"
          autoComplete="off"
        >
          <Form.Item
            name="username"
            label="用户名"
            rules={[{ required: true, whitespace: true, max: 50, message: '请输入用户名' }]}
          >
            <Input maxLength={50} placeholder="用户名" />
          </Form.Item>
          <Form.Item
            name="email"
            label="收件邮箱"
            rules={[
              {
                required: !!editingUser?.email,
                type: 'email',
                max: 254,
                transform: (v?: string) => v?.trim(),
                message: '请输入有效的邮箱地址',
              },
            ]}
          >
            <Input type="email" placeholder="friend@example.com" autoCapitalize="none" />
          </Form.Item>
          <Form.Item name="nickname" label="昵称（选填）">
            <Input maxLength={32} placeholder="留空时显示用户名" />
          </Form.Item>
          {editingUser && !isSelf(editingUser) && (
            <div className="account-options">
              <Form.Item
                name="role"
                label="角色"
                rules={[{ required: true, message: '请选择角色' }]}
              >
                <Select options={ROLE_OPTIONS} />
              </Form.Item>
              <Form.Item name="is_active" label="启用状态" valuePropName="checked">
                <Switch />
              </Form.Item>
            </div>
          )}
          <Alert
            showIcon
            type="info"
            message={
              editingUser && pending(editingUser)
                ? '修改用户名或邮箱会废止当前临时密码。保存后请核对地址并重新发信。'
                : '修改资料不会重置密码。请核对邮箱，后续通知将发往新地址。'
            }
          />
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
        }}
        okText="重置并发送邮件"
        onOk={handleResetPassword}
        width={440}
        destroyOnClose
      >
        {editingUser && identity(editingUser)}
        <p className="account-confirm">
          请核对上方收件地址。系统仅向该邮箱发送临时密码，24 小时内有效，用户登录时必须修改密码。
        </p>
        <Alert
          type="warning"
          showIcon
          message="确认后原密码和所有登录会话立即失效。若邮件提交失败，请在原账号下重发。"
        />
      </Modal>
    </PageShell>
  );
}
