// The seven-bar waveform from the logo, used wherever Verity is working on something.
const HEIGHTS = [30, 45, 68, 100, 68, 45, 30];

export function WorkingWave({ className = 'h-4' }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-[2px] ${className}`} aria-hidden="true">
      {HEIGHTS.map((h, i) => (
        <span key={i} className="w-[2px] animate-bar rounded-full bg-current" style={{ height: `${h}%`, animationDelay: `${i * 90}ms` }} />
      ))}
    </span>
  );
}

export function Loading({ label }: { label: string }) {
  return (
    <div role="status" className="flex flex-col items-center gap-3 py-20 text-muted">
      <WorkingWave className="h-8 text-primary" />
      {label}
    </div>
  );
}