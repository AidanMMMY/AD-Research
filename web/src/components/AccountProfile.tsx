import { useEffect, useState } from 'react';
import { Alert, Form, Input, Modal, Spin, message } from 'antd';
import { Link } from 'react-router-dom';
import { authApi } from '@/api';
import { useAuthStore } from '@/stores/auth';

export default function AccountProfile({ onClose }: { onClose: () => void }) {
  const [profile, setProfile] = useState<{
    username: string;
    email: string | null;
    nickname: string | null;
  }>();
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [nickname, setNickname] = useState('');
  useEffect(() => {
    let active = true;
    authApi
      .profile()
      .then(({ data }) => {
        if (active) {
          setProfile(data);
          setNickname(data.nickname ?? '');
        }
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
  }, []);
  const save = async () => {
    if (!profile || saving) return;
    setSaving(true);
    try {
      const { data } = await authApi.saveNickname(nickname.trim() || null);
      const auth = useAuthStore.getState();
      if (auth.user?.id === data.id) auth.setUser(data);
      message.success('个人资料已更新');
      onClose();
    } catch {
      message.error('保存失败，请核对昵称后重试');
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      title="个人资料"
      open
      width={420}
      okText="保存昵称"
      onCancel={onClose}
      onOk={save}
      okButtonProps={{ disabled: !profile || (profile.nickname ?? '') === nickname.trim() }}
      confirmLoading={saving}
    >
      {failed ? (
        <Alert type="error" message="暂时无法读取资料" />
      ) : profile ? (
        <Form layout="vertical">
          <Form.Item label="用户名">
            <Input readOnly value={profile.username} />
          </Form.Item>
          <Form.Item label="邮箱" extra="用户名和邮箱由管理员维护。">
            <Input readOnly value={profile.email || '待补邮箱'} />
          </Form.Item>
          <Form.Item label="昵称" extra="仅用于显示，可与好友重名。留空时显示用户名。">
            <Input
              value={nickname}
              onChange={(e) => setNickname(e.target.value)}
              maxLength={32}
              showCount
              placeholder={profile.username}
            />
          </Form.Item>
        </Form>
      ) : (
        <Spin />
      )}
      {!saving && <Link to="/change-password" onClick={onClose}>修改密码</Link>}
    </Modal>
  );
}
