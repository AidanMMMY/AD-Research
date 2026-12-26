import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Alert, Form, Input } from 'antd';
import { AxiosError } from 'axios';
import AuthPageChrome from '@/components/auth/AuthPageChrome';
import { usePasswordCompletion } from '@/components/auth/usePasswordCompletion';
import { authApi } from '@/api';
import { useAuthStore } from '@/stores/auth';
import { PASSWORD_RULE_MESSAGE, validatePassword } from '@/utils/passwordPolicy';

interface FormValues {
  old_password: string;
  new_password: string;
  confirm_password: string;
}

export default function ChangePassword() {
  const complete = usePasswordCompletion();
  const { user, session, logout } = useAuthStore();
  const [form] = Form.useForm<FormValues>();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const busy = useRef(false);
  const forced = user?.must_change_password === true;

  const handleSubmit = async (values: FormValues) => {
    if (busy.current) return;
    busy.current = true;
    setSubmitting(true);
    setError('');
    try {
      await authApi.changePassword({old_password: values.old_password, new_password: values.new_password});
      form.resetFields();
      complete();
    } catch (err) {
      if (session !== useAuthStore.getState().session) return;
      const response = (err as AxiosError<{detail?:unknown}>).response;
      const detail = response?.data?.detail;
      switch (response?.status) {
        case 400: setError(forced ? '初始密码不正确，请使用最近一封通知中的密码。' : '当前密码不正确，请重新输入。'); break;
        case 403: setError('凭据已失效，请联系管理员重新发送通知。'); break;
        case 422: setError(typeof detail === 'string' ? detail : PASSWORD_RULE_MESSAGE); break;
        case 429: setError('尝试过于频繁，请稍后再试。'); break;
        default: setError('未能确认修改结果。请检查网络，必要时用新密码重新登录。');
      }
    } finally {
      busy.current = false;
      setSubmitting(false);
    }
  };

  return (
    <AuthPageChrome animated title={forced ? '设置新密码' : '修改密码'}
      subtitle={forced ? '首次登录请更换初始密码。完成后需用新密码重新登录。' : '修改成功后，所有设备都需要重新登录。'}
      hint={forced
        ? <button className="register-link" type="button" disabled={submitting} onClick={() => void logout()}>退出并返回登录</button>
        : !submitting && <Link className="register-link" to="/dashboard" replace>取消并返回工作台</Link>}>
      {error && <Alert type="error" role="alert" message={error} showIcon />}
      <Form form={form} layout="vertical" onFinish={handleSubmit} requiredMark={false} disabled={submitting}>
          <Form.Item
            name="old_password"
            label={forced ? '初始密码' : '当前密码'}
            rules={[{ required: true, message: forced ? '请输入初始密码' : '请输入当前密码' }]}
          >
            <Input.Password size="large" placeholder={forced ? '邮件中的初始密码' : '当前密码'} autoComplete="current-password" />
          </Form.Item>
          <Form.Item
            name="new_password"
            label="新密码"
            rules={[
              {
                validator: (_, value: string) => {
                  if (!value) return Promise.reject(new Error('请输入新密码'));
                  const error = validatePassword(value);
                  return error ? Promise.reject(new Error(error)) : Promise.resolve();
                },
              },
            ]}
          >
            <Input.Password size="large"
              placeholder="至少 8 位，含英文字母和数字"
              autoComplete="new-password"
            />
          </Form.Item>
          <Form.Item
            name="confirm_password"
            label="确认新密码"
            dependencies={['new_password']}
            rules={[
              { required: true, message: '请再次输入新密码' },
              ({ getFieldValue }) => ({
                validator: (_, value: string) =>
                  !value || getFieldValue('new_password') === value
                    ? Promise.resolve()
                    : Promise.reject(new Error('两次输入的密码不一致')),
              }),
            ]}
          >
            <Input.Password size="large" placeholder="再次输入新密码" autoComplete="new-password" />
          </Form.Item>
        <button className="login-submit password-confirm" type="submit" disabled={submitting}>
          {submitting ? '正在修改…' : '确认修改'}
        </button>
      </Form>
    </AuthPageChrome>
  );
}
