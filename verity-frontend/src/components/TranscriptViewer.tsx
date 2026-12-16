import { useMemo, useState, type ReactNode } from 'react';
import { formatTime } from '../lib/format';
import type { TranscriptSegment } from '../types';
import Icon from './Icon';

interface Props {
  segments: TranscriptSegment[];
  playingId: string | null; // segment under the playhead
  focusId: string | null; // segment picked from claim evidence
  onSeek: (seconds: number, segmentId: string) => void;
}

function Highlight({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  const lower = text.toLowerCase();
  const q = query.toLowerCase();
  const parts: ReactNode[] = [];
  let i = 0;
  while (i < text.length) {
    const hit = lower.indexOf(q, i);
    if (hit === -1) {
      parts.push(text.slice(i));
      break;
    }
    if (hit > i) parts.push(text.slice(i, hit));
    parts.push(<mark key={hit} className="rounded-sm bg-mint px-0.5 text-[#12261C]">{text.slice(hit, hit + q.length)}</mark>);
    i = hit + q.length;
  }
  return <>{parts}</>;
}

export default function TranscriptViewer({ segments, playingId, focusId, onSeek }: Props) {
  const [query, setQuery] = useState('');
  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? segments.filter((s) => s.text.toLowerCase().includes(q)).length : segments.length;
  }, [segments, query]);
  const q = query.trim();

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="relative">
        <Icon name="search" className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-muted" />
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search transcript"
          className="field pl-9"
          aria-label="Search transcript"
        />
      </div>
      <p className="h-6 pt-1 text-sm text-muted" aria-live="polite">
        {q && `${matches} match${matches === 1 ? '' : 'es'}`}
      </p>
      {/* MeetingPage scrolls this list when evidence is clicked, so it must stay the positioned ancestor. */}
      <ul data-transcript-list tabIndex={0} aria-label="Transcript" className="relative max-h-[32rem] flex-1 space-y-0.5 overflow-y-auto lg:max-h-none">
        {segments.map((s, i) => {
          const isMatch = q && s.text.toLowerCase().includes(q.toLowerCase());
          const active = s.segment_id === playingId || s.segment_id === focusId;
          const newSpeaker = i === 0 || segments[i - 1].speaker !== s.speaker;
          return (
            <li
              key={s.segment_id}
              id={`seg-${s.segment_id}`}
              className={`flex gap-2 rounded-lg px-2 py-2 transition-colors duration-300 ${active ? 'bg-ok-soft' : ''} ${q && !isMatch ? 'opacity-40' : ''}`}
            >
              <button
                type="button"
                onClick={() => onSeek(s.start, s.segment_id)}
                className="w-14 shrink-0 self-start text-left font-semibold tabular-nums text-primary hover:underline"
                title="Jump to this moment"
              >
                {formatTime(s.start)}
              </button>
              <div className="min-w-0">
                {newSpeaker && <p className="font-semibold">{s.speaker}</p>}
                <p className="leading-relaxed [overflow-wrap:anywhere]"><Highlight text={s.text} query={q} /></p>
              </div>
            </li>
          );
        })}
        {segments.length === 0 && <li className="text-muted">No transcript available.</li>}
      </ul>
    </div>
  );
}