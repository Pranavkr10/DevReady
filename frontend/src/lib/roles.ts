export interface RolePreset {
  id: string;
  label: string;
}

export const OTHER_ROLE_ID = "other";

export const ROLE_PRESETS: RolePreset[] = [
  { id: "backend", label: "Backend Engineer" },
  { id: "frontend", label: "Frontend Engineer" },
  { id: "fullstack", label: "Full-Stack Engineer" },
  { id: "data", label: "Data Engineer" },
  { id: "ml", label: "Machine Learning Engineer" },
  { id: "devops", label: "DevOps / Platform Engineer" },
  { id: "mobile", label: "Mobile Engineer" },
];

export function roleLabel(presetId: string, customRole: string): string {
  if (presetId === OTHER_ROLE_ID) return customRole.trim();
  return ROLE_PRESETS.find((p) => p.id === presetId)?.label ?? "";
}
