import { useMemo, useState, type MouseEvent } from 'react';
import { formatTime } from '../lib/format';
import { buildRecordingMap, recordingLength, segmentAt } from '../lib/recordingMap';
import type { ClaimResult, TranscriptSegment } from '../types';

const BAR_COUNT = 120;

interface Props {
  segments: TranscriptSegment[];
  claims: ClaimResult[];
  activeId: string | null;
  onSeek: (seconds: number, segmentId: string) => void;
}

/** The whole recording at a glance. Mouse/touch shortcut only: the transcript offers the same jumps by keyboard. */
export default function RecordingMap({ segments, claims, activeId, onSeek }: Props) {
  const [hover, setHover] = useState<{ x: number; seg: TranscriptSegment } | null>(null);
  const bars = useMemo(() => buildRecordingMap(segments, claims, BAR_COUNT), [segments, claims]);
  const duration = recordingLength(segments);
  const active = segments.find((s) => s.segment_id === activeId);
  if (bars.length === 0) return null;

  function locate(e: MouseEvent<HTMLDivElement>) {
    const box = e.currentTarget.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
    return { x, seg: segmentAt(segments, x * duration) };
  }

  return (
    <div>
      <div
        className="relative h-24 cursor-pointer"
        onClick={(e) => {
          const { seg } = locate(e);
          if (seg) onSeek(seg.start, seg.segment_id);
        }}
        onMouseMove={(e) => {
          const { x, seg } = locate(e);
          setHover(seg ? { x, seg } : null);
        }}
        onMouseLeave={() => setHover(null)}
        aria-hidden="true"
      >
        {active && (
          <div
            className="absolute inset-y-0 rounded-md bg-sunken transition-all duration-300"
            style={{ left: `${(active.start / duration) * 100}%`, width: `${Math.max(0.6, ((active.end - active.start) / duration) * 100)}%` }}
          />
        )}
        <div className="absolute inset-0 flex items-center gap-px sm:gap-[3px]">
          {bars.map((b, i) => (
            <span
              key={i}
              className={`min-w-0 flex-1 animate-rise rounded-full ${b.evidence === 'SUPPORTED' ? 'bg-ok' : b.evidence ? 'bg-warn-bar' : 'bg-line-strong/50'}`}
              style={{ height: b.height ? `${Math.round(b.height * 100)}%` : '2px', animationDelay: `${i * 3}ms` }}
            />
          ))}
        </div>
        {hover && (
          <div
            className="pointer-events-none absolute bottom-full z-10 mb-1 whitespace-nowrap rounded-md bg-ink px-2.5 py-1 text-sm text-canvas"
            style={{ left: `${hover.x * 100}%`, transform: `translateX(-${hover.x * 100}%)` }}
          >
            <span className="font-semibold tabular-nums">{formatTime(hover.seg.start)}</span> {hover.seg.speaker}
          </div>
        )}
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-x-6 gap-y-1 text-sm text-muted">
        <span className="tabular-nums">{formatTime(0)}</span>
        {claims.length > 0 && (
          <span className="order-last flex w-full flex-wrap gap-x-5 gap-y-1 sm:order-none sm:w-auto">
            <span className="flex items-center gap-2"><i className="h-3 w-1 rounded-full bg-ok" />Evidence for a supported claim</span>
            <span className="flex items-center gap-2"><i className="h-3 w-1 rounded-full bg-warn-bar" />Evidence for a partly supported claim</span>
          </span>
        )}
        <span className="tabular-nums">{formatTime(duration)}</span>
      </div>
    </div>
  );
}