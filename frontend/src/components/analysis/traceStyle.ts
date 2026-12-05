/** Opacity and surface for a row given its place in the active trace. */
export function traceClass(inTrace: boolean | null): string {
  if (inTrace === null) return "";
  return inTrace ? "bg-surface-2" : "opacity-[0.32]";
}
