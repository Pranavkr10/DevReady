/**
 * Each tab is its own chunk, fetched the first time it's opened, or earlier
 * when its rail link is hovered or focused (see prefetchPage).
 */
export const pageLoaders = {
  "/": () => import("./Welcome"),
  "/analyze": () => import("./Analyze"),
  "/history": () => import("./History"),
  "/jobs": () => import("./Jobs"),
  "/profile": () => import("./Profile"),
} as const;

export type PagePath = keyof typeof pageLoaders;

/** Warm a tab's chunk; import() caches, so repeats are free. */
export function prefetchPage(path: string) {
  if (path in pageLoaders) void pageLoaders[path as PagePath]();
}
