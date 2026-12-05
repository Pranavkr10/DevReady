import type { ProfileOverview, ProfileParams } from "@/types/profile";
import { EndpointUnavailableError } from "./analyses";

/**
 * Real profile service. The backend fetches and analyzes GitHub profiles
 * internally but exposes no endpoint for them yet, so this fails honestly.
 */
export async function getProfile(username: string, params?: ProfileParams): Promise<ProfileOverview> {
  void username;
  void params;
  throw new EndpointUnavailableError("The DevReady API doesn't have a profile endpoint yet.");
}
