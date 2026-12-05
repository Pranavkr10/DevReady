import type { EvidenceItem } from "@/types/api";

export const SOURCE_LABEL: Record<string, string> = {
  language: "language bytes",
  manifest: "dependency manifest",
  readme: "README mention",
};

export const sourceLabel = (e: EvidenceItem) => SOURCE_LABEL[e.source] ?? e.source;

export const evidencePath = (e: EvidenceItem) =>
  e.filename ? `${e.repo_name}/${e.filename}` : e.repo_name;
