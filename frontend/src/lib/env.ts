/**
 * Build-time flag: VITE_USE_MOCKS=false switches every hook to the real API.
 * Defaults to mocks because no backend endpoint runs a full analysis yet.
 * Read at call time so tests can flip it with vi.stubEnv.
 */
export function isMockMode(): boolean {
  return import.meta.env.VITE_USE_MOCKS !== "false";
}
