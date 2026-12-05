export function LogoMark({ className = "size-6" }: { className?: string }) {
  return (
    <svg aria-hidden className={className} fill="none" viewBox="0 0 24 24">
      <rect fill="hsl(var(--accent-hue))" height="24" rx="6" width="24" />
      {/* An upward step: from evidence to readiness. */}
      <path
        d="M6.5 16h4v-4h4V8h3"
        stroke="hsl(var(--canvas))"
        strokeLinecap="round"
        strokeLinejoin="round"
        strokeWidth="2.2"
      />
    </svg>
  );
}
