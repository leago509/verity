import { useState } from 'react';
import { formatTime } from '../lib/format';
import type { ClaimResult, Classification, TranscriptSegment } from '../types';
import { CLAIM_STYLES, ClaimBadge } from './ClaimBadge';

export type ClaimFilter = Classification | 'ALL';

interface Props {
  claims: ClaimResult[];
  transcript: TranscriptSegment[];
  onEvidenceClick: (seconds: number, segmentId: string) => void;
  initialFilter?: ClaimFilter;
}

const FILTERS: ClaimFilter[] = ['ALL', 'SUPPORTED', 'PARTIALLY_SUPPORTED', 'UNSUPPORTED'];

export default function ClaimList({ claims, transcript, onEvidenceClick, initialFilter = 'ALL' }: Props) {
  const [filter, setFilter] = useState<ClaimFilter>(initialFilter);
  const shown = filter === 'ALL' ? claims : claims.filter((c) => c.classification === filter);
  const bySeg = new Map(transcript.map((s) => [s.segment_id, s]));

  return (
    <div>
      <div className="mb-2 flex flex-wrap gap-1.5" role="group" aria-label="Filter claims">
        {FILTERS.map((f) => {
          const count = f === 'ALL' ? claims.length : claims.filter((c) => c.classification === f).length;
          return (
            <button
              key={f}
              type="button"
              aria-pressed={filter === f}
              onClick={() => setFilter(f)}
              className={`min-h-9 rounded-lg px-3 text-[0.9375rem] font-semibold transition-colors ${filter === f ? 'bg-sunken text-ink' : 'text-muted hover:bg-sunken/60 hover:text-ink'}`}
            >
              {f === 'ALL' ? 'All' : CLAIM_STYLES[f].label} <span className="font-normal tabular-nums">{count}</span>
            </button>
          );
        })}
      </div>
      <ul className="divide-y divide-line">
        {shown.map((c) => {
          const found = c.evidence.flatMap((ev) => bySeg.get(ev.segment_id) ?? []);
          return (
            <li key={c.result_id} className="py-5">
              <div className="flex flex-col-reverse items-start gap-2 sm:flex-row sm:justify-between sm:gap-4">
                <p className="text-lg font-semibold leading-snug">{c.statement_text}</p>
                <ClaimBadge classification={c.classification} />
              </div>
              {found.length === 0 ? (
                // UC-06: never fabricate an evidence link.
                <p className="mt-3 text-muted">Evidence unavailable: no supporting transcript segment was found.</p>
              ) : (
                <ul className="mt-3 space-y-1">
                  {found.map((seg) => (
                    <li key={seg.segment_id}>
                      <button
                        type="button"
                        onClick={() => onEvidenceClick(seg.start, seg.segment_id)}
                        className="group flex w-full gap-3 rounded-lg px-3 py-2 text-left transition-colors hover:bg-sunken"
                        aria-label={`Show evidence at ${formatTime(seg.start)} in the transcript: ${seg.text}`}
                      >
                        <span className="shrink-0 font-semibold tabular-nums text-primary group-hover:underline">{formatTime(seg.start)}</span>
                        <span className="text-muted">{seg.speaker}: “{seg.text}”</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              <dl className="mt-3 flex flex-wrap gap-x-5 text-sm text-muted">
                <div className="flex gap-1.5"><dt>Faithfulness</dt><dd className="font-semibold tabular-nums">{c.ragas_score.toFixed(2)}</dd></div>
                <div className="flex gap-1.5"><dt>NLI result</dt><dd className="font-semibold">{c.nli_label.toLowerCase()}</dd></div>
              </dl>
            </li>
          );
        })}
        {shown.length === 0 && <li className="py-8 text-center text-muted">No claims in this category.</li>}
      </ul>
    </div>
  );
}