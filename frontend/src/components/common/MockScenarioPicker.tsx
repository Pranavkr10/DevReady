import { useState } from "react";
import { HoverTip } from "@/components/interaction";
import { NativeSelect } from "@/components/ui/select";

/**
 * Dev control, rendered only while mocks are on. It touches mock state
 * (src/mocks), never a service, so the mock→real swap needs no edits here.
 */
export function MockScenarioPicker<T extends string>({
  scenarios,
  get,
  set,
  hint,
  onChange,
}: {
  scenarios: { value: T; label: string }[];
  get: () => T;
  set: (value: T) => void;
  hint: string;
  /** Called after the scenario changes, e.g. to refetch. */
  onChange?: () => void;
}) {
  const [value, setValue] = useState<T>(get);
  return (
    <div className="flex items-center gap-1 rounded-sm border border-warn/30 bg-warn/[0.04] py-0.5 pl-2.5 pr-0.5">
      <HoverTip content={hint}>
        <span className="cursor-help font-mono text-[10px] uppercase tracking-wider text-warn" tabIndex={0}>
          mock
        </span>
      </HoverTip>
      <NativeSelect
        aria-label="Mock scenario"
        className="h-7 w-auto border-0 bg-transparent py-0 font-mono text-[11px]"
        onChange={(e) => {
          const next = e.target.value as T;
          setValue(next);
          set(next);
          onChange?.();
        }}
        value={value}
      >
        {scenarios.map((s) => (
          <option key={s.value} value={s.value}>
            {s.label}
          </option>
        ))}
      </NativeSelect>
    </div>
  );
}
