import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { AsyncStatus } from "@/components/interaction";
import { getJobsService } from "@/services";
import { describeApiError } from "@/services/api";
import type { JobListParams } from "@/types/api";

export const JOBS_PAGE_SIZE = 20;

/** Owns one page of GET /jobs for the given filters. */
export function useJobList(params: JobListParams) {
  const query = useQuery({
    queryKey: ["jobs", params],
    queryFn: () => getJobsService().listJobs({ limit: JOBS_PAGE_SIZE, ...params }),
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
    jobs: data?.items ?? [],
    total: data?.total ?? 0,
    offset: data?.offset ?? 0,
    /** A newer page or filter is loading over the current one. */
    refreshing: query.isFetching && !query.isPending,
    error: query.isError ? describeApiError(query.error) : null,
    retry: () => void query.refetch(),
  };
}
