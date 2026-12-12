import type { ProfileOverview, ProfileParams } from "@/types/profile";
import { api } from "./api";

/** Fetching a profile that isn't cached can take a while (see analyses.ts). */
const PROFILE_TIMEOUT_MS = 120_000;

/** GET /api/v1/profiles/{username} */
export async function getProfile(username: string, params?: ProfileParams): Promise<ProfileOverview> {
  const { data } = await api.get<ProfileOverview>(`/profiles/${encodeURIComponent(username)}`, {
    params: params?.refresh ? { refresh: true } : undefined,
    timeout: PROFILE_TIMEOUT_MS,
  });
  return data;
}
