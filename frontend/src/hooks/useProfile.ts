import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { AsyncStatus } from "@/components/interaction";
import { getProfileService } from "@/services";
import { describeApiError } from "@/services/api";
import type { ProfileOverview } from "@/types/profile";

/**
 * Owns one GitHub profile: the cached read and an explicit refresh that
 * bypasses the cache. Pages never call a service.
 */
export function useProfile(username: string | null) {
  const queryClient = useQueryClient();
  const key = ["profile", username?.toLowerCase()];
  const query = useQuery({
    queryKey: key,
    queryFn: () => getProfileService().getProfile(username!),
    enabled: Boolean(username),
  });
  const refresh = useMutation({
    mutationFn: () => getProfileService().getProfile(username!, { refresh: true }),
    onSuccess: (data) => queryClient.setQueryData<ProfileOverview>(key, data),
  });

  const data = query.data ?? null;
  const status: AsyncStatus | "idle" = !username
    ? "idle"
    : query.isPending
      ? "loading"
      : query.isError && !data
        ? "error"
        : data && data.repos.length === 0
          ? "empty"
          : "ready";

  return {
    status,
    profile: data,
    error: query.isError ? describeApiError(query.error) : null,
    retry: () => void query.refetch(),
    refresh: () => refresh.mutate(),
    refreshing: refresh.isPending,
    refreshError: refresh.isError ? describeApiError(refresh.error) : null,
  };
}
