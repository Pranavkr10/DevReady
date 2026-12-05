import { motion, useReducedMotion } from "framer-motion";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { HoverTip } from "@/components/interaction";
import { AsciiField } from "@/components/welcome/AsciiField";
import { DEFAULT_FORM_VALUES, validateAnalysisForm } from "@/lib/analysisForm";
import { TAXONOMY_CATEGORIES } from "@/lib/asciiField";
import { spring } from "@/lib/motion";
import { cn } from "@/lib/utils";
import type { PrefillState } from "@/types/history";

const SAMPLES = ["torvalds", "gaearon", "sindresorhus"];
const SKILL_COUNT = TAXONOMY_CATEGORIES.reduce((n, [, c]) => n + c, 0);

const BEATS: { tag: string; tip: string; body: ReactNode; large?: boolean }[] = [
  {
    tag: "#pain",
    tip: "resumes claim, repositories show",
    body: (
      <>
        A resume says Python. A repository shows it.
        <br />
        Dependency files, languages, READMEs: evidence nobody reads.
      </>
    ),
  },
  {
    tag: "#taxonomy",
    tip: `${SKILL_COUNT} skills across ${TAXONOMY_CATEGORIES.length} categories`,
    body: (
      <>
        Job posts say &ldquo;Postgres&rdquo;. Your requirements.txt says psycopg2.
        <br />
        {SKILL_COUNT} canonical skills in {TAXONOMY_CATEGORIES.length} categories give both sides one vocabulary.
      </>
    ),
  },
  {
    tag: "#proof",
    tip: "where evidence comes from",
    body: (
      <>
        FastAPI: found in requirements.txt, in a repository you pushed to recently.
        <br />
        Every skill DevReady credits points back to the file it came from.
      </>
    ),
  },
  {
    tag: "#result",
    tip: "matches, gaps and citations",
    body: <>Ranked jobs. Skills you have. Skills they want. The evidence behind each.</>,
  },
  {
    tag: "#name",
    tip: "why it's called DevReady",
    large: true,
    body: (
      <>
        Junior and mid-level developers asking:
        <br />
        &ldquo;which of these jobs am I actually ready for?&rdquo;
        <br />
        That&apos;s the whole product. That&apos;s the name.
      </>
    ),
  },
];

/** Hero, the beats, and the closing prompt. */
const TOTAL = BEATS.length + 2;

function Beat({ tag, tip, body, large }: (typeof BEATS)[number]) {
  const reduced = useReducedMotion();
  return (
    <section className="flex min-h-[70vh] items-center">
      <motion.article
        className="flex max-w-md flex-col gap-3"
        initial={reduced ? false : { opacity: 0, y: 12 }}
        transition={spring.soft}
        viewport={{ once: true, margin: "-20% 0px" }}
        whileInView={{ opacity: 1, y: 0 }}
      >
        <HoverTip content={`${tag} · ${tip}`}>
          <span
            className="w-fit cursor-help border-b border-dotted border-hairline-strong font-mono text-mono-sm text-muted-foreground"
            tabIndex={0}
          >
            {tag}
          </span>
        </HoverTip>
        <p className={cn("text-pretty text-foreground", large ? "text-[18px] leading-7" : "text-body-md")}>{body}</p>
      </motion.article>
    </section>
  );
}

function HandleForm({ inputRef }: { inputRef: React.RefObject<HTMLInputElement> }) {
  const navigate = useNavigate();
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const found = validateAnalysisForm({ ...DEFAULT_FORM_VALUES, username: value }).username ?? null;
    setError(found);
    if (found) return;
    const state: PrefillState = { prefill: { username: value.trim().replace(/^@/, "") } };
    navigate("/analyze", { state });
  };

  return (
    <form className="flex w-full flex-col gap-3" noValidate onSubmit={submit}>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
        <label className="flex flex-1 flex-col gap-1">
          <span className="font-mono text-mono-sm text-signal">$ devready analyze</span>
          <input
            aria-describedby={error ? "welcome-handle-error" : "welcome-handle-hint"}
            aria-invalid={Boolean(error)}
            aria-label="GitHub username"
            autoCapitalize="none"
            className="h-10 w-full rounded-sm border border-hairline bg-sunken px-3 font-mono text-mono-md text-foreground placeholder:text-subtle focus:border-signal focus:outline-none focus:ring-1 focus:ring-ring"
            onChange={(e) => setValue(e.target.value)}
            placeholder="your-github"
            ref={inputRef}
            spellCheck={false}
            value={value}
          />
          {error ? (
            <span className="font-mono text-mono-sm text-danger" id="welcome-handle-error">
              {error}
            </span>
          ) : (
            <span className="font-mono text-mono-sm text-muted-foreground" id="welcome-handle-hint">
              Opens Analyze with this username filled in. Pick a role there, then run.
            </span>
          )}
        </label>
        <button
          className="h-10 shrink-0 rounded-sm border border-signal bg-primary px-4 font-mono text-mono-md text-primary-foreground transition-colors duration-150 hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:mt-[20px]"
          type="submit"
        >
          [ continue ↗ ]
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-2 font-mono text-mono-sm">
        <span className="text-muted-foreground">try:</span>
        {SAMPLES.map((name, i) => (
          <span className="flex items-center gap-2" key={name}>
            {i > 0 && <span className="text-subtle">·</span>}
            <button
              className="group rounded-sm text-foreground hover:text-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              onClick={() => {
                setValue(name);
                setError(null);
                inputRef.current?.focus();
              }}
              type="button"
            >
              <span className="text-subtle group-hover:text-signal">[</span> {name}{" "}
              <span className="text-subtle group-hover:text-signal">]</span>
            </button>
          </span>
        ))}
      </div>
    </form>
  );
}

/** Types the prompt once it scrolls into view (instant with reduced motion). */
function TypedPrompt({ text }: { text: string }) {
  const reduced = useReducedMotion();
  const ref = useRef<HTMLParagraphElement>(null);
  const [shown, setShown] = useState(reduced ? text.length : 0);

  useEffect(() => {
    if (reduced || !ref.current) return;
    let id = 0;
    const io = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      io.disconnect();
      id = window.setInterval(() => {
        setShown((n) => {
          if (n >= text.length) window.clearInterval(id);
          return Math.min(text.length, n + 1);
        });
      }, 40);
    });
    io.observe(ref.current);
    return () => {
      io.disconnect();
      window.clearInterval(id);
    };
  }, [reduced, text]);

  return (
    <p className="flex items-center font-mono text-[16px] leading-6" ref={ref}>
      <span aria-hidden className="mr-2 text-muted-foreground">
        $
      </span>
      <span aria-label={text}>
        <span aria-hidden>{text.slice(0, shown)}</span>
      </span>
      <span aria-hidden className="ml-1 inline-block h-5 w-2 animate-pulse bg-primary" />
    </p>
  );
}

export default function WelcomePage() {
  const progress = useRef(0);
  const barRef = useRef<HTMLDivElement>(null);
  const sectionsRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const ctaRef = useRef<HTMLElement>(null);
  const [beat, setBeat] = useState(1);
  const [scrolled, setScrolled] = useState(false);
  const [peek, setPeek] = useState(false);

  useEffect(() => {
    const onScroll = () => {
      const max = document.documentElement.scrollHeight - window.innerHeight;
      const p = max > 0 ? Math.min(1, window.scrollY / max) : 0;
      progress.current = p;
      if (barRef.current) barRef.current.style.transform = `scaleY(${Math.max(0.02, p)})`;
      setScrolled(window.scrollY > 40);
      const sections = sectionsRef.current?.querySelectorAll(":scope > section") ?? [];
      let current = 1;
      sections.forEach((s, i) => {
        if (s.getBoundingClientRect().top < window.innerHeight * 0.55) current = i + 1;
      });
      setBeat(current);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, []);

  const tryIt = () => {
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    ctaRef.current?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" });
    inputRef.current?.focus({ preventScroll: true });
  };

  return (
    <div className="relative min-h-screen bg-background text-foreground">
      <AsciiField progress={progress} />

      <div aria-hidden className="pointer-events-none fixed bottom-0 left-0 top-11 z-30 w-px bg-hairline">
        <div className="size-full origin-top bg-primary" ref={barRef} style={{ transform: "scaleY(0.02)" }} />
      </div>
      <div
        aria-hidden
        className="pointer-events-none fixed bottom-6 right-4 z-30 font-mono text-mono-sm tabular-nums text-muted-foreground md:right-12"
      >
        {String(beat).padStart(2, "0")} / {String(TOTAL).padStart(2, "0")}
      </div>

      <header className="fixed inset-x-0 top-0 z-30 flex h-11 items-center justify-between border-b border-hairline bg-background/90 px-4 backdrop-blur-sm md:px-12">
        <span className="flex items-center gap-2">
          <span aria-hidden className="size-2 rounded-full bg-primary" />
          <span className="font-mono text-mono-md">DevReady</span>
        </span>
        <Link
          className="rounded-sm border border-hairline px-2 py-1 font-mono text-mono-sm text-signal transition-colors duration-150 hover:border-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          to="/analyze"
        >
          [ open the app ↗ ]
        </Link>
      </header>

      <main className="relative z-10 px-4 pt-11 md:px-12" ref={sectionsRef}>
        <section className="flex min-h-[calc(100vh-2.75rem)] flex-col justify-between py-12">
          <div className="flex max-w-2xl flex-col gap-6 pt-6">
            <div className="flex flex-col gap-1 font-mono text-mono-sm tabular-nums text-muted-foreground">
              <span className="flex flex-wrap items-center gap-1">
                <span>{"//"}</span>
                <button
                  aria-expanded={peek}
                  className="rounded-sm text-signal underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  onClick={() => setPeek((v) => !v)}
                  type="button"
                >
                  [ {SKILL_COUNT} skills {peek ? "×" : "→"} ]
                </button>
                <span>· {TAXONOMY_CATEGORIES.length} categories</span>
              </span>
              <span>{"// public GitHub only · no signup"}</span>
            </div>

            {peek && (
              <motion.dl
                animate={{ opacity: 1, y: 0 }}
                className="grid max-w-xl grid-cols-[1fr_auto] gap-x-6 gap-y-1 rounded-sm border border-hairline bg-sunken/95 p-4 font-mono text-mono-sm"
                initial={{ opacity: 0, y: -4 }}
                transition={spring.settle}
              >
                {TAXONOMY_CATEGORIES.map(([name, count]) => (
                  <div className="contents" key={name}>
                    <dt className="text-muted-foreground">{name}</dt>
                    <dd className="text-right tabular-nums text-foreground">{count}</dd>
                  </div>
                ))}
              </motion.dl>
            )}

            <div className="flex flex-col gap-2">
              <span className="font-mono text-mono-sm text-signal">{"// a tool that doesn't trust resumes"}</span>
              <h1 className="font-display text-[clamp(28px,4.4vw,44px)] font-semibold leading-[1.1] tracking-[-0.02em] text-balance">
                Match jobs to your GitHub.
                <br />
                Not your claims.
              </h1>
              <p className="max-w-md text-body-md text-muted-foreground">
                DevReady reads your public repositories, maps what it finds to a fixed skill list, and ranks stored
                job postings by how much of each one your code already covers.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-4">
              <button
                className="h-9 rounded-sm border border-signal bg-primary px-4 font-mono text-mono-md text-primary-foreground transition-colors duration-150 hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                onClick={tryIt}
                type="button"
              >
                [ try it now ↓ ]
              </button>
              <Link
                className="font-mono text-mono-sm text-signal underline-offset-4 hover:underline"
                to="/jobs"
              >
                browse stored jobs →
              </Link>
            </div>
          </div>
          <p
            className={cn(
              "font-mono text-mono-sm text-muted-foreground transition-opacity duration-300",
              scrolled && "opacity-0",
            )}
          >
            ↓ see how it works
          </p>
        </section>

        {BEATS.map((b) => (
          <Beat key={b.tag} {...b} />
        ))}

        <section className="flex min-h-[72vh] flex-col justify-end" ref={ctaRef}>
          <div className="border-t border-hairline py-16">
            <div className="flex max-w-2xl flex-col gap-6 md:ml-16">
              <TypedPrompt text="devready analyze <your-github>" />
              <HandleForm inputRef={inputRef} />
              <div className="flex flex-col gap-1 font-mono text-mono-sm">
                <p>You&apos;ll see: ranked jobs · skill gaps · the evidence behind each</p>
                <p className="text-muted-foreground">no signup · reads only public repositories</p>
              </div>
            </div>
          </div>
          <footer className="flex flex-wrap items-center gap-2 border-t border-hairline py-6 font-mono text-mono-sm text-muted-foreground">
            <span>devready</span>
            <span>·</span>
            <Link className="hover:text-signal" to="/analyze">
              analyze
            </Link>
            <span>·</span>
            <Link className="hover:text-signal" to="/jobs">
              jobs
            </Link>
            <span>·</span>
            <Link className="hover:text-signal" to="/history">
              history
            </Link>
          </footer>
        </section>
      </main>
    </div>
  );
}
