/**
 * MOCK profile service — same signature as src/services/profile.ts.
 * Data comes from src/mocks; the scenario is chosen in the dev picker.
 */
import { buildMockProfile, getProfileScenario } from "@/mocks/profile";
import type { ProfileOverview, ProfileParams } from "@/types/profile";

export const mockProfileConfig = { delayMs: 700 };

/** What the API would say for an unknown login (404). */
export class ProfileNotFoundError extends Error {
  constructor(username: string) {
    super(`GitHub has no user named "${username}".`);
    this.name = "ProfileNotFoundError";
  }
}

export async function getProfile(username: string, { refresh = false }: ProfileParams = {}): Promise<ProfileOverview> {
  const scenario = getProfileScenario();
  await new Promise((resolve) => setTimeout(resolve, mockProfileConfig.delayMs));
  if (scenario === "error") throw new Error("GitHub rate limit reached and no cached snapshot is available.");
  if (scenario === "not-found") throw new ProfileNotFoundError(username);
  return buildMockProfile(username, scenario, refresh);
}
