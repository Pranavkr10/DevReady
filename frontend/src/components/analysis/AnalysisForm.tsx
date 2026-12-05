import { Loader2, Play } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/select";
import { describedBy } from "@/lib/a11y";
import {
  DEFAULT_FORM_VALUES,
  EMPLOYMENT_TYPES,
  POSTED_WITHIN_OPTIONS,
  validateAnalysisForm,
  type FormErrors,
} from "@/lib/analysisForm";
import { OTHER_ROLE_ID, ROLE_PRESETS } from "@/lib/roles";
import { cn } from "@/lib/utils";
import type { AnalysisFormValues, EmploymentType, PostedWithinDays } from "@/types/analysis";
import { FormField } from "./FormField";

function Check({
  id,
  label,
  checked,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  checked: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <label className="inline-flex cursor-pointer items-center gap-1.5 text-[12px] font-medium" htmlFor={id}>
      <input
        checked={checked}
        className="size-3.5 cursor-pointer rounded-sm accent-primary"
        disabled={disabled}
        id={id}
        onChange={(e) => onChange(e.target.checked)}
        type="checkbox"
      />
      {label}
    </label>
  );
}

/** Every parameter visible at once: one dense grid, no hidden filters. */
export function AnalysisForm({
  onSubmit,
  onCancel,
  isSubmitting,
  initialValues = DEFAULT_FORM_VALUES,
}: {
  onSubmit: (values: AnalysisFormValues) => void;
  /** Shown when editing a finished run: return to the summary unchanged. */
  onCancel?: () => void;
  isSubmitting: boolean;
  initialValues?: AnalysisFormValues;
}) {
  const [values, setValues] = useState<AnalysisFormValues>(initialValues);
  const [errors, setErrors] = useState<FormErrors>({});
  const [submitted, setSubmitted] = useState(false);

  const set = <K extends keyof AnalysisFormValues>(key: K, value: AnalysisFormValues[K]) => {
    const next = { ...values, [key]: value };
    setValues(next);
    if (submitted) setErrors(validateAnalysisForm(next));
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    const found = validateAnalysisForm(values);
    setErrors(found);
    if (Object.keys(found).length > 0) {
      const first = Object.keys(found)[0];
      requestAnimationFrame(() => document.getElementById(`field-${first}`)?.focus());
      return;
    }
    onSubmit(values);
  };

  const errorCount = Object.keys(errors).length;

  return (
    <form className="flex flex-col gap-3 p-4 sm:p-6" noValidate onSubmit={handleSubmit}>
      <div className="flex items-center justify-between border-b border-hairline pb-2 font-mono text-mono-sm">
        <span className="uppercase text-muted-foreground">parameters · target &amp; filters</span>
        <span className={errorCount ? "text-danger" : "text-signal"}>
          {errorCount ? `${errorCount} to fix` : "READY"}
        </span>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <FormField error={errors.username} id="field-username" label="GitHub username">
          <Input
            {...describedBy("field-username", errors.username)}
            autoCapitalize="none"
            autoComplete="off"
            className="font-mono"
            disabled={isSubmitting}
            id="field-username"
            onChange={(e) => set("username", e.target.value)}
            placeholder="octocat"
            spellCheck={false}
            value={values.username}
          />
        </FormField>

        <FormField id="field-rolePreset" label="Target role">
          <NativeSelect
            disabled={isSubmitting}
            id="field-rolePreset"
            onChange={(e) => set("rolePreset", e.target.value)}
            value={values.rolePreset}
          >
            {ROLE_PRESETS.map((r) => (
              <option key={r.id} value={r.id}>
                {r.label}
              </option>
            ))}
            <option value={OTHER_ROLE_ID}>Other (custom)</option>
          </NativeSelect>
        </FormField>

        {values.rolePreset === OTHER_ROLE_ID && (
          <div className="sm:col-start-2">
            <FormField error={errors.customRole} id="field-customRole" label="Describe the role">
              <Input
                {...describedBy("field-customRole", errors.customRole)}
                disabled={isSubmitting}
                id="field-customRole"
                onChange={(e) => set("customRole", e.target.value)}
                placeholder="e.g. Site Reliability Engineer"
                value={values.customRole}
              />
            </FormField>
          </div>
        )}
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <FormField error={errors.location} id="field-location" label="Location">
          <Input
            {...describedBy("field-location", errors.location)}
            disabled={isSubmitting}
            id="field-location"
            onChange={(e) => set("location", e.target.value)}
            placeholder="any"
            value={values.location}
          />
        </FormField>

        <FormField id="field-employmentType" label="Employment">
          <NativeSelect
            disabled={isSubmitting}
            id="field-employmentType"
            onChange={(e) => set("employmentType", e.target.value as EmploymentType | "")}
            value={values.employmentType}
          >
            <option value="">Any</option>
            {EMPLOYMENT_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </NativeSelect>
        </FormField>

        <FormField error={errors.minSalary} id="field-minSalary" label="Min salary">
          <Input
            {...describedBy("field-minSalary", errors.minSalary)}
            className="font-mono tabular-nums"
            disabled={isSubmitting}
            id="field-minSalary"
            inputMode="numeric"
            onChange={(e) => set("minSalary", e.target.value)}
            placeholder="none · yearly"
            title="Yearly amount, in the posting's currency."
            value={values.minSalary}
          />
        </FormField>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
        <div className="flex flex-wrap items-center gap-4">
          <Check
            checked={values.remoteOnly}
            disabled={isSubmitting}
            id="field-remoteOnly"
            label="Remote only"
            onChange={(v) => set("remoteOnly", v)}
          />
          <Check
            checked={values.includeIssuesAndPrs}
            disabled={isSubmitting}
            id="field-includeIssuesAndPrs"
            label="Include open issues & PRs"
            onChange={(v) => set("includeIssuesAndPrs", v)}
          />
        </div>

        <fieldset className="flex items-center gap-1 font-mono text-mono-sm" disabled={isSubmitting}>
          <legend className="sr-only">Posted within</legend>
          <span aria-hidden className="mr-0.5 text-muted-foreground">
            posted:
          </span>
          {POSTED_WITHIN_OPTIONS.map((days) => (
            <label
              className={cn(
                "cursor-pointer rounded-sm border px-2 py-0.5 transition-colors duration-150 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
                values.postedWithinDays === days
                  ? "border-signal bg-accent text-signal"
                  : "border-hairline text-muted-foreground hover:text-foreground",
              )}
              key={days}
            >
              <input
                aria-label={`Posted within ${days} days`}
                checked={values.postedWithinDays === days}
                className="sr-only"
                name="postedWithinDays"
                onChange={() => set("postedWithinDays", days as PostedWithinDays)}
                type="radio"
                value={days}
              />
              {days}d
            </label>
          ))}
        </fieldset>
      </div>

      <div className="flex flex-wrap items-center gap-2 pt-2">
        <Button disabled={isSubmitting} type="submit">
          {isSubmitting ? <Loader2 aria-hidden className="animate-spin" /> : <Play aria-hidden />}
          {isSubmitting ? "Running…" : "Run analysis"}
        </Button>
        {onCancel && (
          <Button onClick={onCancel} type="button" variant="ghost">
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}
