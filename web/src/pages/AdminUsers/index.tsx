import { useState } from 'react';
import {
  Table,
  Button,
  Modal,
  Form,
  Input,
  Select,
  Switch,
  Space,
  Tooltip,
  Typography,
  message,
  Popconfirm,
} from 'antd';
import {
  PlusOutlined,
  EditOutlined,
  DeleteOutlined,
  KeyOutlined,
} from '@ant-design/icons';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import SectionHeading from '@/components/SectionHeading';
import ThemeTag from '@/components/ThemeTag';
import { useAdminUsers } from '@/hooks/useAdminUsers';
import { useAuthStore } from '@/stores/auth';
import type { UserAdminItem } from '@/types/user';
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
  // One-time plaintext password returned by create/reset. It only lives
  // in this modal state and is discarded as soon as the modal closes.
  const [initialPasswordInfo, setInitialPasswordInfo] = useState<{
    username: string;
    password: string;
  } | null>(null);
  const [createForm] = Form.useForm();
  const byEmail = Form.useWatch('byEmail', createForm);
  const [editForm] = Form.useForm();
  const [resetForm] = Form.useForm();

  const {
    users,
    isLoading,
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

  const handleCreate = async (values: any) => {
    if (isCreating) return;
    try {
      const { data } = await create({
        username: values.username,
        password: values.byEmail ? undefined : values.password || undefined,
        notification_email: values.byEmail ? values.notification_email.trim() : undefined,
        role: values.role,
        is_active: values.is_active,
      });
      if (data.initial_password) {
        setInitialPasswordInfo({
          username: data.username,
          password: data.initial_password,
        });
      }
      // The one-time plaintext now has its own local display state; do not
      // retain the Axios response in TanStack's mutation cache.
      resetCreateMutation();
      if (data.delivery === 'failed') {
        Modal.warning({
          title: '账号已创建，邮件投递未确认',
          content: '请勿重复建号。请核对邮箱，使用「重置密码」使原临时密码失效，再安全转交新密码。',
        });
      } else {
        message.success(data.delivery === 'sent' ? '账号已创建，邮件已提交至邮件服务器' : '用户创建成功');
      }
      setIsCreateOpen(false);
      createForm.resetFields();
    } catch (err: any) {
      const detail = err?.response?.data?.detail;
      message.error(typeof detail === 'string' ? detail : '创建未确认，请刷新用户列表后再试');
    }
  };

  const handleEdit = async (values: any) => {
    if (!editingUser) return;
    try {
      await update({
        id: editingUser.id,
        data: {
          role: values.role,
          is_active: values.is_active,
        },
      });
      message.success('更新成功');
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

  const handleResetPassword = async (values: any) => {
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
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '密码重置失败');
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

  const columns = [
    { title: 'ID', dataIndex: 'id', width: 60 },
    { title: '用户名', dataIndex: 'username' },
    {
      title: '角色',
      dataIndex: 'role',
      width: 100,
      render: (v: string) =>
        v === 'admin' ? (
          <ThemeTag variant="accent">管理员</ThemeTag>
        ) : (
          <ThemeTag variant="default">普通用户</ThemeTag>
        ),
    },
    {
      title: '状态',
      dataIndex: 'is_active',
      width: 90,
      render: (v: boolean) =>
        v ? <ThemeTag variant="success">启用</ThemeTag> : <ThemeTag variant="default">禁用</ThemeTag>,
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      render: (v: string) => (v ? new Date(v).toLocaleString('zh-CN') : '-'),
    },
    {
      title: '操作',
      width: 180,
      render: (_: any, record: UserAdminItem) => {
        const self = isSelf(record);
        const tooltipTitle = self ? '不能修改自己的账号' : '';
        return (
          <Space>
            <Tooltip title={self ? tooltipTitle : ''}>
              <Button
                size="small"
                icon={<EditOutlined />}
                onClick={() => openEdit(record)}
                disabled={self}
              >
                编辑
              </Button>
            </Tooltip>
            <Tooltip title={self ? tooltipTitle : '重置该用户密码'}>
              <Button
                size="small"
                type="text"
                icon={<KeyOutlined />}
                onClick={() => openReset(record)}
                disabled={self}
                aria-label="重置密码"
              />
            </Tooltip>
            <Popconfirm
              title="确认删除"
              description={`确定要删除用户 ${record.username} 吗？`}
              onConfirm={() => handleDelete(record)}
              okText="删除"
              cancelText="取消"
              okButtonProps={{ danger: true }}
              disabled={self}
            >
              <Tooltip title={self ? tooltipTitle : ''}>
                <Button
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  disabled={self}
                >
                  删除
                </Button>
              </Tooltip>
            </Popconfirm>
          </Space>
        );
      },
    },
  ];

  return (
    <PageShell maxWidth="wide">
      <PageHeader
        title="用户管理"
        description="管理平台用户账号，配置角色权限与启用状态"
        extra={
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => setIsCreateOpen(true)}
          >
            新增用户
          </Button>
        }
      />

      <SectionHeading title="用户列表" />
      <Panel variant="default" padding="md">
        <Table
          dataSource={users}
          columns={columns}
          rowKey="id"
          size="small"
          loading={isLoading}
          scroll={{ x: 'max-content' }}
          pagination={false}
        />
      </Panel>

      {/* Create Modal */}
      <Modal
        title="新增用户"
        open={isCreateOpen}
        okText={byEmail ? '创建并发送开通邮件' : '创建账号'}
        confirmLoading={isCreating}
        closable={!isCreating}
        maskClosable={!isCreating}
        keyboard={!isCreating}
        cancelButtonProps={{ disabled: isCreating }}
        onCancel={() => {
          if (isCreating) return;
          setIsCreateOpen(false);
          createForm.resetFields();
        }}
        onOk={() => createForm.submit()}
        width={480}
        destroyOnClose
      >
        <Form
          form={createForm}
          layout="vertical"
          onFinish={handleCreate}
          initialValues={{ role: 'user', is_active: true }}
        >
          <Form.Item
            name="username"
            label="用户名"
            rules={[{ required: true, message: '请输入用户名' }]}
          >
            <Input placeholder="用户名" />
          </Form.Item>
          <Form.Item name="byEmail" label="邮件开通" valuePropName="checked">
            <Switch disabled={isCreating} onChange={(checked) => {
              if (checked) createForm.setFieldsValue({ is_active: true, password: undefined });
            }} />
          </Form.Item>
          {byEmail ? (
            <Form.Item
              name="notification_email" label="通知邮箱" preserve={false}
              extra="请核对收件人。邮件包含用户名及随机临时密码，首次登录必须改密。此地址仅用于本次投递。"
              rules={[{ required: true, type: 'email', max: 254, message: '请输入有效的通知邮箱' }]}
            >
              <Input type="email" autoComplete="off" placeholder="friend@example.com" />
            </Form.Item>
          ) : (
            <Form.Item name="password" label="初始密码（可选）" preserve={false}
              rules={[optionalPasswordRule]}
              extra="至少 8 位，含英文字母和数字。首次登录必须改密。">
              <Input.Password placeholder="留空则自动生成" autoComplete="new-password" />
            </Form.Item>
          )}
          <Form.Item
            name="role"
            label="角色"
            rules={[{ required: true, message: '请选择角色' }]}
          >
            <Select options={ROLE_OPTIONS} />
          </Form.Item>
          <Form.Item
            name="is_active"
            label="启用状态"
            valuePropName="checked"
          >
            <Switch disabled={byEmail} />
          </Form.Item>
        </Form>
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
          <Form.Item
            name="role"
            label="角色"
            rules={[{ required: true, message: '请选择角色' }]}
          >
            <Select options={ROLE_OPTIONS} />
          </Form.Item>
          <Form.Item
            name="is_active"
            label="启用状态"
            valuePropName="checked"
          >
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
        title="初始密码（仅显示一次）"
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
              账号已创建，未发送邮件。此密码只显示一次，用户首次登录将被要求修改。请复制并安全地转交给用户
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
