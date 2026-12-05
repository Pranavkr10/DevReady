import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { AsyncStatus } from "@/components/interaction";
import { getHistoryService } from "@/services";
import { describeApiError } from "@/services/api";

export const RUNS_QUERY_KEY = ["analysis-runs"] as const;
const PAGE = 20;

/** Owns the History list: paging, status and retry. Pages never call a service. */
export function useRunHistory() {
  const [limit, setLimit] = useState(PAGE);
  const query = useQuery({
    queryKey: [...RUNS_QUERY_KEY, limit],
    queryFn: () => getHistoryService().listRuns({ limit, offset: 0 }),
    placeholderData: keepPreviousData,
  });

  const data = query.data ?? null;
  const status: AsyncStatus = query.isPending
    ? "loading"
    : query.isError && !data
      ? "error"
      : data && data.items.length === 0
        ? "empty"
        : "ready";

  return {
    status,
    runs: data?.items ?? [],
    total: data?.total ?? 0,
    hasMore: data ? data.items.length < data.total : false,
    loadingMore: query.isFetching && !query.isPending,
    error: query.isError ? describeApiError(query.error) : null,
    retry: () => void query.refetch(),
    showMore: () => setLimit((l) => l + PAGE),
  };
}
