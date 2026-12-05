/**
 * MOCK DATA — not a real API. Stored job postings in the shape GET /api/v1/jobs
 * returns, for working without the backend. The first six share ids with the
 * mock analysis matches, so match scores line up across tabs.
 */
import type { JobPosting } from "@/types/api";
import { MOCK_MATCHES } from "./analysis";

export type JobsScenario = "jobs" | "empty" | "error";

export const JOBS_SCENARIOS: { value: JobsScenario; label: string }[] = [
  { value: "jobs", label: "Stored jobs" },
  { value: "empty", label: "No jobs synced" },
  { value: "error", label: "Request fails" },
];

let currentScenario: JobsScenario = "jobs";
export const getJobsScenario = (): JobsScenario => currentScenario;
export const setJobsScenario = (s: JobsScenario): void => {
  currentScenario = s;
};

const DAY = 86_400_000;

interface Extra {
  description: string;
  employment: string[];
  salary?: [number | null, number | null];
  postedDaysAgo: number;
  tags?: string[];
  expired?: boolean;
}

const MATCH_EXTRAS: Extra[] = [
  {
    description:
      "Build and run the Python services behind our logistics platform. You'll own FastAPI services end to end, model data in PostgreSQL, and ship in Docker containers. Kubernetes experience is a plus; we run everything on a managed cluster.",
    employment: ["full-time"],
    salary: [70000, 85000],
    postedDaysAgo: 3,
    tags: ["backend", "python"],
  },
  {
    description:
      "Join the data platform team to build ingestion pipelines and internal APIs. Python, SQLAlchemy and PostgreSQL day to day; our infrastructure runs on AWS and pipelines are orchestrated in Airflow.",
    employment: ["full-time"],
    salary: [65000, 78000],
    postedDaysAgo: 6,
    tags: ["data", "python"],
  },
  {
    description:
      "Design public payment APIs used by thousands of merchants. Python and FastAPI services, packaged with Docker and deployed to Kubernetes, with infrastructure managed in Terraform.",
    employment: ["full-time", "contract"],
    postedDaysAgo: 7,
    tags: ["payments", "api"],
  },
  {
    description:
      "Work across a React and TypeScript front end and Python services. We deploy on AWS and expose a GraphQL API to our mobile apps.",
    employment: ["full-time"],
    salary: [60000, 72000],
    postedDaysAgo: 9,
  },
  {
    description:
      "Help migrate our routing services from Python to Go. Services run on Kubernetes and talk over Kafka; PostgreSQL is our main store.",
    employment: ["full-time"],
    postedDaysAgo: 12,
    tags: ["go", "backend"],
  },
  {
    description:
      "Train and ship computer-vision models for industrial inspection. Python, scikit-learn and OpenCV today, moving to PyTorch; training runs on AWS and serving on Kubernetes.",
    employment: ["full-time"],
    salary: [72000, 90000],
    postedDaysAgo: 14,
    tags: ["ml", "vision"],
  },
];

function fromMatches(now: Date): JobPosting[] {
  return MOCK_MATCHES.map((m, i) => {
    const x = MATCH_EXTRAS[i];
    const published = new Date(now.getTime() - x.postedDaysAgo * DAY).toISOString();
    return {
      id: m.job_id,
      external_id: `arbeitnow-${m.job_id}`,
      source: m.source,
      title: m.title,
      company: m.company,
      location: m.location,
      is_remote: m.is_remote,
      employment_types: x.employment,
      description_clean: x.description,
      url: m.url,
      source_url: m.source_url,
      tags: x.tags ?? [],
      required_skills: [...m.matched_skills, ...m.missing_required_skills],
      preferred_skills: m.missing_preferred_skills,
      salary_min: x.salary?.[0] ?? null,
      salary_max: x.salary?.[1] ?? null,
      published_at: published,
      first_seen_at: published,
      last_seen_at: new Date(now.getTime() - 3600_000).toISOString(),
      expires_at: new Date(now.getTime() + 30 * DAY).toISOString(),
      is_expired: false,
    };
  });
}

const OTHERS: (Omit<Extra, "postedDaysAgo"> & {
  id: string;
  title: string;
  company: string;
  location: string | null;
  remote: boolean;
  required: string[];
  preferred: string[];
  postedDaysAgo: number | null;
})[] = [
  { id: "mock-7", title: "Frontend Engineer (React)", company: "Quill & Co", location: "Berlin, Germany", remote: false, required: ["React", "TypeScript", "CSS"], preferred: ["Next.js"], description: "Build our editor UI in React and TypeScript, with a strong eye for accessibility and performance.", employment: ["full-time"], salary: [58000, 70000], postedDaysAgo: 2 },
  { id: "mock-8", title: "iOS Developer", company: "Tidepool Health", location: "Remote", remote: true, required: ["Swift", "SwiftUI"], preferred: ["Combine"], description: "Ship our patient app on iOS with Swift and SwiftUI.", employment: ["contract"], postedDaysAgo: 4 },
  { id: "mock-9", title: "Site Reliability Engineer", company: "Northwind Labs", location: "Berlin, Germany", remote: true, required: ["Kubernetes", "Terraform", "Linux"], preferred: ["Go", "Prometheus"], description: "Keep our clusters healthy: Kubernetes, Terraform and a lot of Linux.", employment: ["full-time"], salary: [75000, null], postedDaysAgo: 5 },
  { id: "mock-10", title: "Data Engineer", company: "Lumen Vision", location: "Köln, Deutschland", remote: false, required: ["Python", "SQL", "Spark"], preferred: ["Airflow"], description: "Own the batch pipelines that feed our training data, in Python, SQL and Spark.", employment: ["full-time"], postedDaysAgo: 10 },
  { id: "mock-11", title: "Werkstudent Softwareentwicklung (m/w/d)", company: "Fernweh Mobility", location: "München, Bayern, Deutschland", remote: false, required: ["Java"], preferred: ["Spring"], description: "Support our backend team part time while you study. Java and Spring.", employment: ["part-time", "internship"], postedDaysAgo: null },
  { id: "mock-12", title: "Platform Engineer", company: "Kestrel Pay", location: "Remote (EU)", remote: true, required: ["Go", "Kubernetes"], preferred: ["AWS"], description: "Build the internal platform our product teams deploy to.", employment: ["full-time"], postedDaysAgo: 40, expired: true },
];

export function buildMockJobs(now = new Date()): JobPosting[] {
  const others: JobPosting[] = OTHERS.map((o) => {
    const published = o.postedDaysAgo === null ? null : new Date(now.getTime() - o.postedDaysAgo * DAY).toISOString();
    const firstSeen = published ?? new Date(now.getTime() - 8 * DAY).toISOString();
    return {
      id: o.id,
      external_id: `arbeitnow-${o.id}`,
      source: "arbeitnow",
      title: o.title,
      company: o.company,
      location: o.location,
      is_remote: o.remote,
      employment_types: o.employment,
      description_clean: o.description,
      url: "https://www.arbeitnow.com/",
      source_url: null,
      tags: o.tags ?? [],
      required_skills: o.required,
      preferred_skills: o.preferred,
      salary_min: o.salary?.[0] ?? null,
      salary_max: o.salary?.[1] ?? null,
      published_at: published,
      first_seen_at: firstSeen,
      last_seen_at: new Date(now.getTime() - (o.expired ? 31 : 1) * DAY).toISOString(),
      expires_at: new Date(now.getTime() + (o.expired ? -1 : 30) * DAY).toISOString(),
      is_expired: o.expired ?? false,
    };
  });
  // The endpoint orders by last_seen_at desc, then title.
  return [...fromMatches(now), ...others].sort(
    (a, b) => b.last_seen_at.localeCompare(a.last_seen_at) || a.title.localeCompare(b.title),
  );
}
