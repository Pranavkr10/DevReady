import type {
  AnalysisFilters,
  AnalysisFormValues,
  AnalysisRequest,
  EmploymentType,
} from "@/types/analysis";
import { OTHER_ROLE_ID, ROLE_PRESETS, roleLabel } from "./roles";

export const EMPLOYMENT_TYPES: { value: EmploymentType; label: string }[] = [
  { value: "full-time", label: "Full-time" },
  { value: "part-time", label: "Part-time" },
  { value: "contract", label: "Contract" },
  { value: "internship", label: "Internship" },
];

export const POSTED_WITHIN_OPTIONS = [7, 14, 30] as const;

export const MAX_SALARY = 1_000_000;

export const DEFAULT_FORM_VALUES: AnalysisFormValues = {
  username: "",
  rolePreset: ROLE_PRESETS[0].id,
  customRole: "",
  remoteOnly: false,
  location: "",
  employmentType: "",
  minSalary: "",
  postedWithinDays: 30,
  includeIssuesAndPrs: true,
};

export type FormErrors = Partial<Record<keyof AnalysisFormValues, string>>;

/** GitHub logins: 1–39 chars, letters/digits/single hyphens, no edge hyphens. */
const GITHUB_USERNAME = /^[a-z\d](?:[a-z\d]|-(?=[a-z\d])){0,38}$/i;

export function validateAnalysisForm(values: AnalysisFormValues): FormErrors {
  const errors: FormErrors = {};
  const username = values.username.trim().replace(/^@/, "");

  if (!username) {
    errors.username = "Enter a GitHub username.";
  } else if (!GITHUB_USERNAME.test(username)) {
    errors.username =
      "GitHub usernames use letters, numbers and single hyphens (max 39 characters).";
  }

  if (values.rolePreset === OTHER_ROLE_ID) {
    const role = values.customRole.trim();
    if (role.length < 2) errors.customRole = "Describe the role you're targeting.";
    else if (role.length > 60) errors.customRole = "Keep the role under 60 characters.";
  }

  if (values.location.trim().length > 100) {
    errors.location = "Keep the location under 100 characters.";
  }

  const salary = values.minSalary.trim();
  if (salary) {
    const n = Number(salary);
    if (!Number.isInteger(n) || n < 0) errors.minSalary = "Use a whole number, 0 or more.";
    else if (n > MAX_SALARY) errors.minSalary = "That's above the supported maximum.";
  }

  return errors;
}

function isoDateDaysAgo(days: number, now: Date): string {
  const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  d.setUTCDate(d.getUTCDate() - days);
  return d.toISOString().slice(0, 10);
}

/** Builds the proposed filter contract; filters left blank are omitted. */
export function toAnalysisFilters(values: AnalysisFormValues, now = new Date()): AnalysisFilters {
  const filters: AnalysisFilters = {
    published_after: isoDateDaysAgo(values.postedWithinDays, now),
  };
  if (values.remoteOnly) filters.is_remote = true;
  const location = values.location.trim();
  if (location) filters.location = location;
  if (values.employmentType) filters.employment_types = [values.employmentType];
  const salary = values.minSalary.trim();
  if (salary) filters.salary_min = Number(salary);
  return filters;
}

export function toAnalysisRequest(values: AnalysisFormValues, now = new Date()): AnalysisRequest {
  return {
    username: values.username.trim().replace(/^@/, ""),
    target_role: roleLabel(values.rolePreset, values.customRole),
    include_issues_and_prs: values.includeIssuesAndPrs,
    filters: toAnalysisFilters(values, now),
  };
}

/**
 * Inverse of toAnalysisRequest, for re-running a saved run. The posting
 * window is kept as a length (snapped to the nearest option), measured from
 * when the run was made, so a re-run looks back the same distance from today.
 */
export function fromAnalysisRequest(request: AnalysisRequest, madeAt: Date): AnalysisFormValues {
  const preset = ROLE_PRESETS.find((p) => p.label === request.target_role);
  const f = request.filters;
  const windowDays = Math.round((madeAt.getTime() - Date.parse(f.published_after)) / 86_400_000);
  const postedWithinDays = POSTED_WITHIN_OPTIONS.reduce((best, d) =>
    Math.abs(d - windowDays) < Math.abs(best - windowDays) ? d : best,
  );
  return {
    username: request.username,
    rolePreset: preset ? preset.id : OTHER_ROLE_ID,
    customRole: preset ? "" : request.target_role,
    remoteOnly: f.is_remote === true,
    location: f.location ?? "",
    employmentType: f.employment_types?.[0] ?? "",
    minSalary: f.salary_min === undefined ? "" : String(f.salary_min),
    postedWithinDays,
    includeIssuesAndPrs: request.include_issues_and_prs,
  };
}

/** How many active advanced filters are set (for the collapsed summary). */
export function countAdvancedFilters(values: AnalysisFormValues): number {
  return [
    values.remoteOnly,
    values.location.trim() !== "",
    values.employmentType !== "",
    values.minSalary.trim() !== "",
    values.postedWithinDays !== DEFAULT_FORM_VALUES.postedWithinDays,
  ].filter(Boolean).length;
}

/**
 * The closest relaxed version of a filter set, loosening the most
 * restrictive filter first. Returns null when nothing can be relaxed.
 */
export function relaxFilters(
  filters: AnalysisFilters,
): { filters: AnalysisFilters; label: string } | null {
  const next = { ...filters };
  if (next.salary_min !== undefined) {
    delete next.salary_min;
    return { filters: next, label: "Remove the salary minimum" };
  }
  if (next.employment_types) {
    delete next.employment_types;
    return { filters: next, label: "Allow any employment type" };
  }
  if (next.location) {
    delete next.location;
    return { filters: next, label: "Search all locations" };
  }
  if (next.is_remote) {
    delete next.is_remote;
    return { filters: next, label: "Include on-site roles" };
  }
  return null;
}

/** Short mono summary of the filters in a request, e.g. "remote · Germany · ≥50k". */
export function summarizeFilters(f: AnalysisFilters, now = new Date()): string[] {
  const parts: string[] = [];
  if (f.is_remote) parts.push("remote");
  if (f.location) parts.push(f.location);
  if (f.employment_types?.length) parts.push(f.employment_types.join("/"));
  if (f.salary_min !== undefined) parts.push(`≥${(f.salary_min / 1000).toFixed(0)}k`);
  const days = Math.floor((now.getTime() - new Date(`${f.published_after}T00:00:00Z`).getTime()) / 86_400_000);
  parts.push(`≤${days}d`);
  return parts;
}
