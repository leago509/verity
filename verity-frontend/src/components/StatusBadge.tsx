import type { MeetingStatus } from '../types';
import Icon from './Icon';
import { WorkingWave } from './Waveform';

export const STATUS_LABELS: Record<MeetingStatus, string> = {
  WAITING_RECORDING: 'Waiting for recording',
  DOWNLOADING: 'Downloading',
  PENDING: 'Queued',
  TRANSCRIBING: 'Transcribing',
  GENERATING: 'Generating minutes',
  VERIFYING: 'Verifying claims',
  COMPLETE: 'Complete',
  FAILED: 'Failed',
};

export const IN_PROGRESS: MeetingStatus[] = [
  'WAITING_RECORDING', 'DOWNLOADING', 'PENDING', 'TRANSCRIBING', 'GENERATING', 'VERIFYING',
];

/** Waiting statuses are still; the wave moves only while a step is actually running. */
const IDLE: MeetingStatus[] = ['WAITING_RECORDING', 'PENDING'];

export function StatusBadge({ status }: { status: MeetingStatus }) {
  const tone = status === 'COMPLETE' ? 'text-ok' : status === 'FAILED' ? 'text-bad' : IDLE.includes(status) ? 'text-muted' : 'text-ink';
  return (
    <span className={`inline-flex items-center gap-2 whitespace-nowrap font-semibold ${tone}`}>
      {status === 'COMPLETE' && <Icon name="check" className="h-4 w-4" />}
      {status === 'FAILED' && <Icon name="alert" className="h-4 w-4" />}
      {IDLE.includes(status) && <span className="mx-1 h-2 w-2 rounded-full border-2 border-current" aria-hidden="true" />}
      {IN_PROGRESS.includes(status) && !IDLE.includes(status) && <WorkingWave className="h-4 text-primary" />}
      <span>{STATUS_LABELS[status]}</span>
    </span>
  );
}