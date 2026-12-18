import type { ClaimResult, TranscriptSegment } from '../types';
import { buildRecordingMap, segmentAt } from './recordingMap';

const segments: TranscriptSegment[] = [
  { segment_id: 'a', speaker: 'Speaker 1', start: 0, end: 10, text: 'one two three four five' },
  { segment_id: 'b', speaker: 'Speaker 2', start: 20, end: 40, text: 'six seven eight nine ten' },
];
const claim = (classification: ClaimResult['classification'], segment_id: string): ClaimResult => ({
  result_id: segment_id, statement_text: 'x', classification, ragas_score: 1, nli_label: 'ENTAILMENT',
  evidence: [{ segment_id, similarity_score: 1 }],
});

it('leaves silence empty and marks evidence where it was said', () => {
  const bars = buildRecordingMap(segments, [claim('SUPPORTED', 'b')], 4); // 10 s per bar
  expect(bars.map((b) => b.height > 0)).toEqual([true, false, true, true]);
  expect(bars.map((b) => b.evidence)).toEqual([null, null, 'SUPPORTED', 'SUPPORTED']);
});

it('does not mark unsupported claims, and copes with an empty transcript', () => {
  expect(buildRecordingMap(segments, [claim('UNSUPPORTED', 'a')], 4).every((b) => b.evidence === null)).toBe(true);
  expect(buildRecordingMap([], [], 4)).toEqual([]);
});

it('finds the segment at a moment, or the nearest one', () => {
  expect(segmentAt(segments, 25)?.segment_id).toBe('b');
  expect(segmentAt(segments, 12)?.segment_id).toBe('a');
  expect(segmentAt([], 12)).toBeUndefined();
});