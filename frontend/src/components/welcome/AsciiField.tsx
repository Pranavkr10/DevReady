import { useEffect, useRef } from "react";
import { BANDS, glyphFor, PIPELINE, smoothstep, terrain } from "@/lib/asciiField";

const FONT_FAMILY = '"Source Code Pro Variable", ui-monospace, monospace';
const FRAME_MS = 42; // ~24 fps is plenty for a slow drift
const LAMP_RADIUS = 150;
const ALPHA_STEPS = 16;

/** Reads a theme token ("152 100% 71%") and returns a colour builder. */
function tone(name: string, fallback: string) {
  const raw = getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
  return (alpha: number) => `hsl(${raw} / ${alpha.toFixed(3)})`;
}

/**
 * Full-bleed background for the Welcome page. A topographic map drawn in
 * characters drifts slowly and parallaxes with scroll; the pointer lights
 * up the terrain under it. On wide screens the evidence → skill → job
 * illustration sits on the right and fills in as the page scrolls.
 *
 * `progress` is the page's scroll progress (0–1), read every frame.
 */
export function AsciiField({ progress }: { progress: React.MutableRefObject<number> }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;

    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    const fg = tone("--fg", "126 16% 88%");
    const signal = tone("--signal", "152 100% 71%");
    const warn = tone("--warn", "36 100% 68%");
    const subtle = tone("--subtle-fg", "138 7% 55%");

    let width = 0;
    let height = 0;
    let fontSize = 12;
    let cellW = 7.2;
    let cellH = 16;
    let cols = 0;
    let rows = 0;
    // One reusable row buffer per (colour, alpha step) bucket.
    let buffers: string[][] = [];
    const pointer = { x: -9999, y: -9999, strength: 0, target: 0 };

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      fontSize = width < 768 ? 11 : 12;
      ctx.font = `400 ${fontSize}px ${FONT_FAMILY}`;
      cellW = ctx.measureText("M").width || fontSize * 0.6;
      cellH = Math.round(fontSize * 1.4);
      cols = Math.ceil(width / cellW) + 1;
      rows = Math.ceil(height / cellH) + 1;
      buffers = Array.from({ length: ALPHA_STEPS * 2 }, () => new Array<string>(cols).fill(" "));
    };

    /** Right-hand illustration box, or null when the screen is too narrow. */
    const pipelineBox = () => {
      if (width < 1180) return null;
      const rowH = 34;
      const w = 600;
      const x = Math.max(width * 0.5, width - 48 - w);
      const h = PIPELINE.length * rowH + 40;
      const y = Math.max(76, (height - h) / 2);
      return { x, y, w, h, rowH };
    };

    let heights = new Float32Array(0);
    const drawTerrain = (t: number, scrollRows: number) => {
      const box = pipelineBox();
      const textEdge = Math.min(640, width * 0.5);
      const stride = cols + 1;
      if (heights.length !== (rows + 1) * stride) heights = new Float32Array((rows + 1) * stride);
      const shift = Math.floor(scrollRows);
      const frac = scrollRows - shift;
      for (let r = 0; r <= rows; r++)
        for (let c = 0; c <= cols; c++) heights[r * stride + c] = terrain(c, r + shift + frac, t);
      const aspect = cellH / cellW;

      for (let r = 0; r < rows; r++) {
        const y = r * cellH + cellH / 2;
        const used: number[][] = [];
        for (let c = 0; c < cols; c++) {
          const x = c * cellW;
          const dx = x - pointer.x;
          const dy = y - pointer.y;
          const inBox = box && x > box.x - 24 && x < box.x + box.w + 24 && y > box.y - 16 && y < box.y + box.h;
          const lamp = inBox ? 0 : pointer.strength * smoothstep(LAMP_RADIUS, 0, Math.sqrt(dx * dx + dy * dy));
          const i = r * stride + c;
          const g = glyphFor(heights[i], heights[i + 1], heights[i + stride], c, r + shift, aspect, lamp);
          if (g.weight === 0) continue;

          // Lines brighten with height; quieter behind the reading column
          // and under the illustration.
          let alpha = (g.line ? 0.07 + (g.band / BANDS) * 0.1 : 0.05 + (g.band / BANDS) * 0.05) * g.weight;
          if (x < textEdge && width >= 768) alpha *= 0.55;
          if (inBox) alpha *= 0.15;
          const lit = lamp > 0.08;
          if (lit) alpha += lamp * (g.line ? 0.45 : 0.3);

          const step = Math.min(ALPHA_STEPS - 1, Math.floor((alpha / 0.5) * ALPHA_STEPS));
          const bucket = (lit ? ALPHA_STEPS : 0) + step;
          buffers[bucket][c] = g.ch;
          (used[bucket] ??= []).push(c);
        }
        for (let b = 0; b < used.length; b++) {
          const cells = used[b];
          if (!cells) continue;
          const lit = b >= ALPHA_STEPS;
          const alpha = (((b % ALPHA_STEPS) + 0.5) / ALPHA_STEPS) * 0.5;
          ctx.fillStyle = lit ? signal(alpha) : fg(alpha);
          ctx.fillText(buffers[b].join(""), 0, y);
          for (const c of cells) buffers[b][c] = " ";
        }
      }
    };

    const connector = (x1: number, x2: number, y: number, amount: number, color: string, arrow: boolean) => {
      if (amount <= 0.02 || x2 <= x1 + 8) return;
      const end = x1 + (x2 - x1) * amount;
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x1, y + 0.5);
      ctx.lineTo(end, y + 0.5);
      if (arrow && amount > 0.9) {
        ctx.moveTo(end - 4, y - 2.5);
        ctx.lineTo(end, y + 0.5);
        ctx.lineTo(end - 4, y + 3.5);
      }
      ctx.stroke();
    };

    const drawPipeline = (p: number) => {
      const box = pipelineBox();
      if (!box) return;
      const toSkill = smoothstep(0.06, 0.4, p);
      const toJob = smoothstep(0.4, 0.78, p);
      // Step back once the closing prompt is on screen.
      ctx.globalAlpha = 1 - smoothstep(0.86, 0.97, p) * 0.7;
      const skillX = box.x + 250;
      const jobX = box.x + 410;

      ctx.font = `400 11px ${FONT_FAMILY}`;
      ctx.fillStyle = subtle(0.7);
      ctx.fillText("// illustration · evidence → skill → job", box.x, box.y);
      ctx.font = `400 ${fontSize}px ${FONT_FAMILY}`;

      PIPELINE.forEach((row, i) => {
        const y = box.y + 32 + i * box.rowH;
        const missing = row.evidence === null;
        // The first row is always resolved so the idea reads before scrolling.
        const a = i === 0 ? 1 : toSkill;
        const b = i === 0 ? 1 : toJob;

        ctx.fillStyle = fg(missing ? 0.14 : 0.3);
        const evidence = row.evidence ?? "— no evidence in repos";
        ctx.fillText(evidence, box.x, y);

        const evEnd = box.x + evidence.length * cellW + 8;
        connector(evEnd, skillX - 8, y, missing ? 0 : a, signal(0.18 + a * 0.25), true);

        const skillAlpha = 0.12 + Math.max(a, missing ? b : 0) * 0.55;
        ctx.fillStyle = missing ? warn(skillAlpha * 0.85) : signal(skillAlpha);
        const skill = `[ ${row.skill} ]`;
        ctx.fillText(skill, skillX, y);
        ctx.font = `400 10px ${FONT_FAMILY}`;
        ctx.fillStyle = fg(0.08 + a * 0.16);
        ctx.fillText(row.category, skillX + 10, y + 13);
        ctx.font = `400 ${fontSize}px ${FONT_FAMILY}`;

        if (b > 0.05) {
          const skillEnd = skillX + skill.length * cellW + 8;
          connector(skillEnd, jobX - 8, y, b, missing ? warn(0.12 + b * 0.25) : signal(0.12 + b * 0.25), true);
          ctx.fillStyle = missing ? warn(0.08 + b * 0.5) : signal(0.08 + b * 0.5);
          ctx.fillText(missing ? `! ${row.job} wants it` : `✓ ${row.job}`, jobX, y);
        }
      });
      ctx.globalAlpha = 1;
    };

    let raf = 0;
    let last = 0;
    let clock = 0;
    const frame = (now: number) => {
      raf = 0;
      if (!reduced && now - last < FRAME_MS) {
        raf = requestAnimationFrame(frame);
        return;
      }
      const dt = Math.min(100, last ? now - last : FRAME_MS);
      last = now;
      if (!reduced) clock += dt / 1000;
      pointer.strength += (pointer.target - pointer.strength) * Math.min(1, dt / 160);

      ctx.clearRect(0, 0, width, height);
      ctx.textBaseline = "middle";
      ctx.font = `400 ${fontSize}px ${FONT_FAMILY}`;
      drawTerrain(clock * 0.05, window.scrollY / cellH / 6);
      drawPipeline(reduced ? 1 : progress.current);

      if (!reduced && !document.hidden) raf = requestAnimationFrame(frame);
    };
    const redraw = () => {
      if (!raf) raf = requestAnimationFrame(frame);
    };

    const onMove = (e: PointerEvent) => {
      pointer.x = e.clientX;
      pointer.y = e.clientY;
      pointer.target = e.pointerType === "mouse" ? 1 : 0;
      if (reduced) {
        pointer.strength = pointer.target;
        redraw();
      }
    };
    const onLeave = () => {
      pointer.target = 0;
      if (reduced) {
        pointer.strength = 0;
        redraw();
      }
    };
    const onResize = () => {
      resize();
      redraw();
    };
    const onVisibility = () => {
      if (!document.hidden) {
        last = 0;
        redraw();
      }
    };

    resize();
    redraw();
    // Redraw once the mono font has loaded so cell widths are exact.
    void document.fonts?.load(`400 12px ${FONT_FAMILY}`).then(onResize);
    window.addEventListener("resize", onResize);
    window.addEventListener("pointermove", onMove, { passive: true });
    document.documentElement.addEventListener("pointerleave", onLeave);
    document.addEventListener("visibilitychange", onVisibility);
    if (reduced) window.addEventListener("scroll", redraw, { passive: true });
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("pointermove", onMove);
      document.documentElement.removeEventListener("pointerleave", onLeave);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("scroll", redraw);
    };
  }, [progress]);

  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 z-0 overflow-hidden">
      <canvas className="block size-full" ref={canvasRef} />
    </div>
  );
}
