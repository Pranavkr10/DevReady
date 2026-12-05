import { FolderGit2, RefreshCw, UserRound } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { MockScenarioPicker } from "@/components/common/MockScenarioPicker";
import { HoverTip, SkeletonSwap, StateBlock } from "@/components/interaction";
import { LanguageBar, PushTimeline } from "@/components/profile/ProfileCharts";
import { RepoLedger } from "@/components/profile/RepoLedger";
import { TopbarActions } from "@/components/layout/TopbarActions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useLatestAnalysis } from "@/hooks/useLatestAnalysis";
import { useProfile } from "@/hooks/useProfile";
import { validateAnalysisForm, DEFAULT_FORM_VALUES } from "@/lib/analysisForm";
import { sortRepos } from "@/lib/activity";
import { isMockMode } from "@/lib/env";
import { formatDateTime, formatRelative } from "@/lib/format";
import { cn } from "@/lib/utils";
import { getProfileScenario, PROFILE_SCENARIOS, setProfileScenario } from "@/mocks/profile";
import type { ProfileOverview } from "@/types/profile";

const CACHE_HINT = {
  fresh: "Fetched from GitHub just now.",
  cached: "From a snapshot taken in the last 15 minutes; GitHub wasn't called again.",
  stale: "GitHub couldn't be reached, so an older snapshot is shown. Refresh to try again.",
} as const;

function UserForm({ initial, onSubmit }: { initial: string; onSubmit: (u: string) => void }) {
  const [value, setValue] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const found = validateAnalysisForm({ ...DEFAULT_FORM_VALUES, username: value }).username ?? null;
    setError(found);
    if (!found) onSubmit(value.trim().replace(/^@/, ""));
  };
  return (
    <form className="flex flex-wrap items-start gap-2" noValidate onSubmit={submit}>
      <div className="flex min-w-[220px] flex-1 flex-col gap-1">
        <div className="flex">
          <span className="sunken flex items-center rounded-l-sm border border-r-0 border-hairline px-2 font-mono text-mono-sm text-subtle">
            github.com/
          </span>
          <Input
            aria-describedby={error ? "profile-user-error" : undefined}
            aria-invalid={Boolean(error)}
            aria-label="GitHub username"
            autoCapitalize="none"
            className="h-8 rounded-l-none font-mono text-mono-sm"
            onChange={(e) => setValue(e.target.value)}
            placeholder="octocat"
            spellCheck={false}
            value={value}
          />
        </div>
        {error && (
          <p className="text-[12px] text-danger" id="profile-user-error">
            {error}
          </p>
        )}
      </div>
      <Button className="h-8" size="sm" type="submit" variant="outline">
        Load profile
      </Button>
    </form>
  );
}

function Header({ profile }: { profile: ProfileOverview }) {
  const { user } = profile;
  const analyzed = profile.repos.filter((r) => r.analysis).length;
  const initials = (user.name ?? user.login).split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
  const meta = [user.location, user.company, `${user.followers.toLocaleString()} followers`].filter(Boolean);

  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex min-w-0 items-center gap-3">
        {user.avatar_url ? (
          <img alt="" className="size-10 rounded-sm border border-hairline" src={user.avatar_url} />
        ) : (
          <span aria-hidden className="grid size-10 shrink-0 place-items-center rounded-sm border border-signal bg-accent font-mono text-mono-md text-signal">
            {initials}
          </span>
        )}
        <div className="min-w-0">
          <h2 className="font-display text-headline-md">
            {user.name ?? user.login}{" "}
            <a
              className="font-mono text-mono-sm font-normal text-muted-foreground underline-offset-2 hover:text-signal hover:underline"
              href={user.html_url}
              rel="noopener noreferrer"
              target="_blank"
            >
              @{user.login}
            </a>
          </h2>
          {user.bio && <p className="text-body-sm text-muted-foreground">{user.bio}</p>}
          <p className="font-mono text-mono-sm text-subtle">{meta.join(" · ")}</p>
        </div>
      </div>
      <span className="font-mono text-mono-sm uppercase tabular-nums text-muted-foreground">
        {user.public_repos} public repos · {analyzed} analyzed
      </span>
    </div>
  );
}

function ProfileSkeleton() {
  return (
    <div aria-hidden className="flex flex-col gap-4 p-4">
      <div className="flex items-center gap-3">
        <Skeleton className="size-10" />
        <div className="space-y-2">
          <Skeleton className="h-4 w-48" />
          <Skeleton className="h-3 w-72" />
        </div>
      </div>
      <Skeleton className="h-8 w-full" />
      <Skeleton className="h-1.5 w-full" />
      {[0, 1, 2, 3].map((i) => (
        <Skeleton className="h-10 w-full" key={i} />
      ))}
    </div>
  );
}

export default function ProfilePage() {
  const [params, setParams] = useSearchParams();
  const latest = useLatestAnalysis();
  const username = params.get("user") ?? latest?.request.username ?? null;
  const profile = useProfile(username);
  const p = profile.profile;

  useEffect(() => {
    if (profile.refreshError) toast.error("Refresh failed", { description: profile.refreshError });
  }, [profile.refreshError]);

  const load = (u: string) => setParams({ user: u }, { replace: false });

  return (
    <>
      <TopbarActions>
        {p && (
          <HoverTip content={`${CACHE_HINT[p.cache_status]} Fetched ${formatDateTime(p.fetched_at)}.`}>
            <span
              className={cn("hidden font-mono text-mono-sm sm:inline", p.cache_status === "stale" ? "text-warn" : "text-muted-foreground")}
              tabIndex={0}
            >
              {p.cache_status} · fetched {formatRelative(p.fetched_at)}
            </span>
          </HoverTip>
        )}
        {username && profile.status !== "loading" && profile.status !== "error" && (
          <Button disabled={profile.refreshing} onClick={profile.refresh} size="sm" variant="outline">
            <RefreshCw aria-hidden className={cn(profile.refreshing && "animate-spin")} />
            {profile.refreshing ? "refreshing…" : "refresh"}
          </Button>
        )}
        {isMockMode() && (
          <MockScenarioPicker
            get={getProfileScenario}
            hint="Profile uses mock data until the backend exposes its GitHub profile analysis."
            onChange={profile.retry}
            scenarios={PROFILE_SCENARIOS}
            set={setProfileScenario}
          />
        )}
      </TopbarActions>
      <h1 className="sr-only">Profile</h1>

      <section aria-label="GitHub profile" className="rounded-lg border border-hairline bg-surface">
        <div className="flex flex-col border-b border-hairline lg:flex-row">
          <div className="sunken w-full shrink-0 border-b border-hairline p-3 font-mono text-mono-sm text-signal lg:w-[68px] lg:border-b-0 lg:border-r">
            gh
            <br className="hidden lg:block" /> user
          </div>
          <div className="flex min-w-0 flex-1 flex-col gap-4 p-4">
            <UserForm initial={username ?? ""} key={username ?? ""} onSubmit={load} />
            {p && profile.status !== "error" && <Header profile={p} />}
            {p?.is_partial && (
              <p className="font-mono text-mono-sm text-warn">
                partial snapshot: some of the {p.attempted_repo_count} repositories couldn&apos;t be fetched, so evidence may be
                missing.
              </p>
            )}
            {p && p.repos.length > 0 && profile.status !== "error" && (
              <>
                <PushTimeline reference={p.fetched_at} repos={p.repos} />
                <LanguageBar distribution={p.language_distribution} />
              </>
            )}
          </div>
        </div>

        {profile.status === "idle" ? (
          <div className="p-4">
            <StateBlock icon={UserRound} kind="empty" title="Choose a GitHub profile">
              Enter a username above. After you run an analysis, this tab opens on that profile.
            </StateBlock>
          </div>
        ) : (
          <SkeletonSwap
            empty={
              <div className="p-4">
                <StateBlock icon={FolderGit2} kind="empty" title="No public repositories">
                  DevReady reads public repositories only. Without any, there&apos;s no evidence to analyze.
                </StateBlock>
              </div>
            }
            error={
              <div className="p-4">
                <StateBlock kind="error" onRetry={profile.retry} title="Couldn't load this profile">
                  {profile.error}
                </StateBlock>
              </div>
            }
            skeleton={<ProfileSkeleton />}
            status={profile.status}
          >
            {p && <RepoLedger repos={sortRepos(p.repos)} />}
          </SkeletonSwap>
        )}
      </section>
    </>
  );
}
