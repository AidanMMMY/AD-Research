import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { adminUsersApi } from '@/api';
import type { UserCreateRequest, UserUpdateRequest, PasswordResetRequest } from '@/types/user';

export function useAdminUsers() {
  const queryClient = useQueryClient();

  const usersQuery = useQuery({
    queryKey: ['admin-users'],
    queryFn: async () => {
      const res = await adminUsersApi.list();
      return res.data;
    },
    staleTime: 30_000,
    refetchInterval: (query) =>
      query.state.data?.some(
        (user) =>
          user.delivery === 'sending' &&
          user.resend_after &&
          Date.parse(user.resend_after) > Date.now(),
      )
        ? 10_000
        : false,
  });

  const createMutation = useMutation({
    mutationFn: (data: UserCreateRequest) => adminUsersApi.create(data),
    retry: false,
    gcTime: 0,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['admin-users'] }),
  });

  const resendMutation = useMutation({
    mutationFn: ({ id, version }: { id: number; version: number }) =>
      adminUsersApi.resendOpening(id, version),
    retry: false,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['admin-users'] }),
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: UserUpdateRequest }) =>
      adminUsersApi.update(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => adminUsersApi.delete(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
    },
  });

  const resetPasswordMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: PasswordResetRequest }) =>
      adminUsersApi.resetPassword(id, data),
    retry: false,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['admin-users'] }),
    gcTime: 0,
  });

  return {
    users: usersQuery.data || [],
    isLoading: usersQuery.isLoading,
    error: usersQuery.error,
    refetch: usersQuery.refetch,
    isSending: resendMutation.isPending,
    resendOpening: resendMutation.mutateAsync,
    create: createMutation.mutateAsync,
    update: updateMutation.mutateAsync,
    delete: deleteMutation.mutateAsync,
    resetPassword: resetPasswordMutation.mutateAsync,
    resetCreateMutation: createMutation.reset,
    resetResetPasswordMutation: resetPasswordMutation.reset,
    isCreating: createMutation.isPending,
    isUpdating: updateMutation.isPending,
    isDeleting: deleteMutation.isPending,
    isResettingPassword: resetPasswordMutation.isPending,
  };
}
