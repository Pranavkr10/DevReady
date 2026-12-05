import type { MatchedJob } from "@/types/api";

/**
 * Default ranking weights. Mirrors MATCH_WEIGHT_* in
 * backend/app/core/config.py and the formula in
 * backend/app/services/matchers/scoring.py:
 *   match_score = 100 × (overlap·w_o + recency·w_r + tfidf·w_t), clamped to 0–100.
 * If a request overrides the weights, this breakdown no longer applies.
 */
export const MATCH_WEIGHTS = { overlap: 0.65, recency: 0.2, tfidf: 0.15 } as const;

export interface ScoreComponent {
  key: "overlap" | "recency" | "tfidf";
  label: string;
  /** Raw 0–1 value from the API. */
  value: number;
  weight: number;
  /** Points contributed to the 0–100 score. */
  points: number;
  explain: string;
}

export function scoreComponents(job: MatchedJob): ScoreComponent[] {
  return [
    {
      key: "overlap",
      label: "Skill overlap",
      value: job.overlap_score,
      weight: MATCH_WEIGHTS.overlap,
      points: 100 * MATCH_WEIGHTS.overlap * job.overlap_score,
      explain: "Share of the job's skills your repositories show. Required skills count fully, preferred skills half.",
    },
    {
      key: "recency",
      label: "Recency",
      value: job.recency_bonus,
      weight: MATCH_WEIGHTS.recency,
      points: 100 * MATCH_WEIGHTS.recency * job.recency_bonus,
      explain: "How recently you've worked with the matched skills, based on your repositories' last activity.",
    },
    {
      key: "tfidf",
      label: "Text similarity",
      value: job.tfidf_similarity,
      weight: MATCH_WEIGHTS.tfidf,
      points: 100 * MATCH_WEIGHTS.tfidf * job.tfidf_similarity,
      explain: "TF-IDF cosine similarity between your READMEs and skills and the job description.",
    },
  ];
}
