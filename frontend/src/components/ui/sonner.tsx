import { Toaster as Sonner } from "sonner";

/** Reserved for outcomes that change data (e.g. a profile refresh that found changes). */
export function Toaster() {
  return (
    <Sonner
      position="bottom-right"
      theme="dark"
      toastOptions={{
        classNames: {
          toast: "!bg-surface-2 !border-hairline-strong !text-foreground !shadow-none",
          description: "!text-muted-foreground",
        },
      }}
    />
  );
}
