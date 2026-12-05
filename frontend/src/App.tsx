import { lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "@/components/layout/AppShell";
import { Toaster } from "@/components/ui/sonner";
import { Skeleton } from "@/components/ui/skeleton";
import { pageLoaders } from "@/pages/loaders";

const WelcomePage = lazy(pageLoaders["/"]);
const AnalyzePage = lazy(pageLoaders["/analyze"]);
const HistoryPage = lazy(pageLoaders["/history"]);
const JobsPage = lazy(pageLoaders["/jobs"]);
const ProfilePage = lazy(pageLoaders["/profile"]);

/** Shown for the moment a tab's chunk is still downloading. */
function PageFallback() {
  return <Skeleton aria-label="Loading" className="h-[420px] w-full rounded-lg" role="status" />;
}

const page = (el: ReactNode) => <Suspense fallback={<PageFallback />}>{el}</Suspense>;

/** Isolated primitive gallery; only exists in development builds. */
const PrimitivesPage = import.meta.env.DEV ? lazy(() => import("@/pages/dev/Primitives")) : null;

export default function App() {
  return (
    <>
      <Routes>
        <Route
          element={
            <Suspense fallback={null}>
              <WelcomePage />
            </Suspense>
          }
          index
        />
        <Route element={<AppShell />}>
          <Route element={page(<AnalyzePage />)} path="analyze" />
          <Route element={page(<HistoryPage />)} path="history" />
          <Route element={page(<JobsPage />)} path="jobs" />
          <Route element={page(<ProfilePage />)} path="profile" />
          {PrimitivesPage && (
            <Route
              element={
                <Suspense fallback={null}>
                  <PrimitivesPage />
                </Suspense>
              }
              path="dev/primitives"
            />
          )}
          <Route element={<Navigate replace to="/analyze" />} path="*" />
        </Route>
      </Routes>
      <Toaster />
    </>
  );
}
