/**
 * Pure helpers for the Welcome page's ASCII background: a drifting
 * topographic field drawn in characters, plus the illustrative
 * evidence → skill → job rows layered over it.
 */

/** Deterministic 0–1 hash of an integer lattice point. */
function hash(x: number, y: number) {
  let h = (Math.imul(x, 374761393) + Math.imul(y, 668265263)) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967295;
}

const ease = (t: number) => t * t * (3 - 2 * t);

/** Smooth 2D value noise in 0–1. */
export function valueNoise(x: number, y: number) {
  const xi = Math.floor(x);
  const yi = Math.floor(y);
  const u = ease(x - xi);
  const v = ease(y - yi);
  const a = hash(xi, yi);
  const b = hash(xi + 1, yi);
  const c = hash(xi, yi + 1);
  const d = hash(xi + 1, yi + 1);
  return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v;
}

/**
 * Terrain height at a character cell. Cells are about twice as tall as they
 * are wide, so y is sampled at roughly twice the frequency of x.
 */
export function terrain(col: number, row: number, t: number) {
  const n =
    valueNoise(col * 0.026 + t * 0.5, row * 0.055 - t * 0.2) * 0.74 +
    valueNoise(col * 0.07 - t * 0.25, row * 0.14 + t * 0.35) * 0.26;
  // Stretch toward 0–1 so every band shows up somewhere on screen.
  return Math.min(1, Math.max(0, (n - 0.18) / 0.64));
}

/** Number of height bands; each band edge is one contour line. */
export const BANDS = 8;
/** Stipple glyphs for shading inside a band, light to heavy. */
const STIPPLE = ".:;+";

export interface Glyph {
  ch: string;
  /** 0–1: how strongly the cell should draw. 0 means blank. */
  weight: number;
  /** Height band, 0 to BANDS - 1. */
  band: number;
  /** True when the cell sits on a contour line. */
  line: boolean;
}

const BLANK: Glyph = { ch: " ", weight: 0, band: 0, line: false };

/**
 * Picks the glyph for one cell from its height and the heights of its right
 * and lower neighbours. A cell a band edge passes through becomes a contour
 * line drawn with a stroke that follows the line's direction (- / | \);
 * other cells get stippling that thickens on higher ground. `aspect` is
 * cell height over width. `reveal` (0–1) adds stippling under the pointer.
 */
export function glyphFor(
  h: number,
  right: number,
  down: number,
  col: number,
  row: number,
  aspect = 2,
  reveal = 0,
): Glyph {
  const scaled = Math.min(0.9999, Math.max(0, h)) * BANDS;
  const band = Math.floor(scaled);
  const gx = (right - h) * BANDS;
  const gy = (down - h) * BANDS;
  const slope = Math.max(Math.abs(gx), Math.abs(gy));
  const toEdge = Math.abs(scaled - Math.round(scaled));

  if (toEdge < slope * 0.5 + 0.004 && Math.round(scaled) > 0) {
    // The contour runs perpendicular to the gradient; compare in pixels.
    const angle = Math.atan2(gy / aspect, gx) + Math.PI / 2;
    const a = ((angle % Math.PI) + Math.PI) % Math.PI; // 0..π
    const deg = (a * 180) / Math.PI;
    let ch = "-";
    if (deg >= 22.5 && deg < 67.5) ch = "\\";
    else if (deg >= 67.5 && deg < 112.5) ch = "|";
    else if (deg >= 112.5 && deg < 157.5) ch = "/";
    const major = Math.round(scaled) % 3 === 0;
    return { ch, weight: major ? 1 : 0.62, band, line: true };
  }

  const density = 0.012 + (band / BANDS) * 0.16 + reveal * 0.55;
  const n = hash(col * 7 + 3, row * 13 + 1);
  if (n < density) {
    const ch = STIPPLE[Math.min(STIPPLE.length - 1, Math.floor((band / BANDS) * STIPPLE.length + reveal))];
    return { ch, weight: 0.5 + reveal * 0.4, band, line: false };
  }
  return BLANK;
}

/** 0 at `edge0`, 1 at `edge1`, smooth between. */
export function smoothstep(edge0: number, edge1: number, x: number) {
  const t = Math.max(0, Math.min(1, (x - edge0) / (edge1 - edge0)));
  return ease(t);
}

export interface PipelineRow {
  /** Where the skill was found, or null when the repos show no evidence. */
  evidence: string | null;
  skill: string;
  category: string;
  job: string;
}

/**
 * Illustration only, not anyone's data. Sources are the ones the backend
 * reads (language stats, README.md, requirements.txt, package.json), and
 * every skill is a canonical name from the backend's taxonomy.
 */
export const PIPELINE: PipelineRow[] = [
  { evidence: "requirements.txt  fastapi", skill: "FastAPI", category: "backend frameworks", job: "Backend Engineer" },
  { evidence: "requirements.txt  sqlalchemy", skill: "SQLAlchemy", category: "databases", job: "Backend Engineer" },
  { evidence: "requirements.txt  psycopg2", skill: "PostgreSQL", category: "databases", job: "Data Engineer" },
  { evidence: "requirements.txt  pytest", skill: "pytest", category: "testing tools", job: "Platform Engineer" },
  { evidence: 'package.json      "react"', skill: "React", category: "frontend frameworks", job: "Full-Stack Engineer" },
  { evidence: 'package.json      "typescript"', skill: "TypeScript", category: "programming languages", job: "Full-Stack Engineer" },
  { evidence: "languages         Python 61%", skill: "Python", category: "programming languages", job: "Data Engineer" },
  { evidence: "README.md         docker compose", skill: "Docker", category: "devops", job: "Platform Engineer" },
  { evidence: null, skill: "Kubernetes", category: "devops", job: "Platform Engineer" },
  { evidence: null, skill: "Terraform", category: "devops", job: "Platform Engineer" },
];

/**
 * Category counts in backend/app/data/skills_taxonomy.json (105 skills).
 * Update together with that file.
 */
export const TAXONOMY_CATEGORIES: [string, number][] = [
  ["programming languages", 17],
  ["backend frameworks", 13],
  ["machine learning & AI", 12],
  ["devops", 12],
  ["databases", 11],
  ["frontend frameworks", 10],
  ["cloud platforms", 9],
  ["testing tools", 9],
  ["data engineering", 8],
  ["version control", 4],
];
