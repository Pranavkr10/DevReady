import { AnimatePresence, LayoutGroup, motion, MotionConfig } from "framer-motion";
import { useState } from "react";
import { NavLink, useLocation, useOutlet } from "react-router-dom";
import { HoverTip } from "@/components/interaction";
import { isMockMode } from "@/lib/env";
import { fade, spring } from "@/lib/motion";
import { prefetchPage } from "@/pages/loaders";
import { cn } from "@/lib/utils";
import { NAV_ITEMS } from "./navItems";
import { TopbarSlotContext } from "./topbarSlot";

function Rail() {
  const mock = isMockMode();
  return (
    <aside className="sunken sticky top-0 z-30 flex h-screen w-12 shrink-0 flex-col items-center justify-between border-r border-hairline py-2">
      <div className="flex w-full flex-col items-center">
        <NavLink aria-label="DevReady home" className="mb-2 grid h-10 w-12 place-items-center" end to="/">
          <span aria-hidden className="size-2.5 rounded-full bg-primary" />
        </NavLink>
        <nav aria-label="Main" className="w-full">
          <ul>
            {NAV_ITEMS.map(({ path, label, icon: Icon }) => (
              <li key={path}>
                <HoverTip content={label}>
                  <NavLink
                    aria-label={label}
                    onFocus={() => prefetchPage(path)}
                    onMouseEnter={() => prefetchPage(path)}
                    className={({ isActive }) =>
                      cn(
                        "relative grid h-11 w-12 place-items-center transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                        isActive ? "bg-surface text-signal" : "text-muted-foreground hover:bg-surface/50 hover:text-foreground",
                      )
                    }
                    to={path}
                  >
                    {({ isActive }) => (
                      <>
                        {isActive && (
                          <motion.span
                            aria-hidden
                            className="absolute inset-y-0 left-0 w-0.5 bg-primary"
                            layoutId="rail-active"
                            transition={spring.snap}
                          />
                        )}
                        <Icon aria-hidden className="size-[18px]" strokeWidth={1.75} />
                      </>
                    )}
                  </NavLink>
                </HoverTip>
              </li>
            ))}
          </ul>
        </nav>
      </div>

      <HoverTip
        content={
          mock
            ? "Mock data: the backend has no endpoint that analyzes a GitHub username yet."
            : "Live: requests go to the DevReady API."
        }
      >
        <div className="flex flex-col items-center gap-1 pb-1 font-mono text-mono-sm" tabIndex={0}>
          <span aria-hidden className={cn("size-1.5 rounded-full", mock ? "bg-warn" : "bg-primary")} />
          <span className={mock ? "text-warn" : "text-muted-foreground"}>{mock ? "mock" : "api"}</span>
        </div>
      </HoverTip>
    </aside>
  );
}

export function AppShell() {
  const location = useLocation();
  // Captured per render so the exiting page keeps its own content.
  const outlet = useOutlet();
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const section = location.pathname.split("/").filter(Boolean).join(" / ") || "analyze";

  return (
    <MotionConfig reducedMotion="user">
      <LayoutGroup>
        <TopbarSlotContext.Provider value={slot}>
          <a
            className="sr-only focus:not-sr-only focus:absolute focus:left-14 focus:top-3 focus:z-50 focus:rounded-md focus:bg-surface-2 focus:px-3 focus:py-2"
            href="#main"
          >
            Skip to content
          </a>
          <div className="flex min-h-screen">
            <Rail />
            <div className="flex min-w-0 flex-1 flex-col">
              <header className="sunken sticky top-0 z-20 flex h-[52px] shrink-0 items-center justify-between gap-3 border-b border-hairline px-4">
                <p className="truncate font-mono text-mono-sm text-muted-foreground">
                  devready / <strong className="font-medium text-foreground">{section}</strong>
                </p>
                <div className="flex items-center gap-3" ref={setSlot} />
              </header>

              <main className="w-full max-w-[1120px] flex-1 p-4" id="main" tabIndex={-1}>
                {/* 160ms crossfade: instant-feeling, never a slide. */}
                <AnimatePresence initial={false} mode="wait">
                  <motion.div
                    animate={{ opacity: 1 }}
                    exit={{ opacity: 0 }}
                    initial={{ opacity: 0 }}
                    key={location.pathname}
                    transition={fade.outlet}
                  >
                    {outlet}
                  </motion.div>
                </AnimatePresence>
              </main>
            </div>
          </div>
        </TopbarSlotContext.Provider>
      </LayoutGroup>
    </MotionConfig>
  );
}
