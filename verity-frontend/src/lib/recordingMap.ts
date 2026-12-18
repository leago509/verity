import type { ClaimResult, TranscriptSegment } from '../types';

export interface MapBar {
  height: number; // 0..1, 0 = nobody speaking
  evidence: 'SUPPORTED' | 'PARTIALLY_SUPPORTED' | null;
}

/**
 * Turns the transcript into a fixed number of bars across the recording.
 * Each speaking turn swells towards its middle (like the waveform in the logo), and a turn
 * with more words per second is taller. These are drawn from the transcript, not the audio.
 */
export function buildRecordingMap(segments: TranscriptSegment[], claims: ClaimResult[], count: number): MapBar[] {
  const duration = recordingLength(segments);
  if (duration <= 0) return [];

  const evidence = new Map<string, MapBar['evidence']>();
  for (const c of claims) {
    if (c.classification === 'UNSUPPORTED') continue;
    for (const e of c.evidence) {
      if (evidence.get(e.segment_id) !== 'SUPPORTED') evidence.set(e.segment_id, c.classification);
    }
  }

  const pace = (s: TranscriptSegment) => s.text.split(/\s+/).length / Math.max(0.5, s.end - s.start);
  const fastest = Math.max(...segments.map(pace), 0.001);
  const step = duration / count;

  return Array.from({ length: count }, (_, i) => {
    const from = i * step;
    const to = from + step;
    const here = segments.filter((s) => s.start < to && s.end > from);
    if (here.length === 0) return { height: 0, evidence: null };
    const mid = (from + to) / 2;
    const s = here.find((x) => mid >= x.start && mid < x.end) ?? here[0];
    const t = Math.min(1, Math.max(0, (mid - s.start) / Math.max(0.5, s.end - s.start)));
    const swell = 1 - Math.abs(t - 0.5) * 2;
    const marks = here.map((x) => evidence.get(x.segment_id));
    return {
      height: (0.3 + 0.7 * swell) * (0.5 + 0.5 * (pace(s) / fastest)),
      evidence: marks.includes('SUPPORTED') ? 'SUPPORTED' : marks.includes('PARTIALLY_SUPPORTED') ? 'PARTIALLY_SUPPORTED' : null,
    };
  });
}

export function recordingLength(segments: TranscriptSegment[]): number {
  return segments.reduce((max, s) => Math.max(max, s.end), 0);
}

/** The segment at a moment, or the nearest one if nobody was speaking. */
export function segmentAt(segments: TranscriptSegment[], seconds: number): TranscriptSegment | undefined {
  const gap = (s: TranscriptSegment) => Math.max(s.start - seconds, seconds - s.end, 0);
  return segments.reduce<TranscriptSegment | undefined>((best, s) => (!best || gap(s) < gap(best) ? s : best), undefined);
}