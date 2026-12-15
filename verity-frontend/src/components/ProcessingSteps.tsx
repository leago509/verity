import type { MeetingStatus, MeetingSummary } from '../types';
import Icon from './Icon';
import { STATUS_LABELS } from './StatusBadge';
import { WorkingWave } from './Waveform';

const UPLOAD_STEPS: MeetingStatus[] = ['PENDING', 'TRANSCRIBING', 'GENERATING', 'VERIFYING', 'COMPLETE'];
const MEET_STEPS: MeetingStatus[] = ['WAITING_RECORDING', 'DOWNLOADING', ...UPLOAD_STEPS];

export default function ProcessingSteps({ status, source }: { status: MeetingStatus; source: MeetingSummary['source'] }) {
  const steps = source === 'GOOGLE_MEET' ? MEET_STEPS : UPLOAD_STEPS;
  const current = steps.indexOf(status);
  return (
    <ol className="flex flex-col md:flex-row">
      {steps.map((step, i) => {
        const done = i < current || status === 'COMPLETE';
        const now = i === current && !done;
        return (
          <li key={step} aria-current={now ? 'step' : undefined} className="relative flex min-h-14 flex-1 gap-3 md:flex-col">
            {i < steps.length - 1 && (
              <span className={`absolute left-[17px] top-9 h-[calc(100%-2.25rem)] w-0.5 md:left-9 md:top-[17px] md:h-0.5 md:w-[calc(100%-2.25rem)] ${done ? 'bg-primary' : 'bg-line'}`} aria-hidden="true" />
            )}
            <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full ${done ? 'bg-primary text-primary-on' : now ? 'bg-ok-soft text-ok' : 'border-2 border-line text-muted'}`}>
              {done && <Icon name="check" />}
              {now && <WorkingWave className="h-4" />}
            </span>
            <span className={`pt-1.5 md:pr-3 md:pt-0 ${now ? 'font-semibold' : done ? '' : 'text-muted'}`}>
              {STATUS_LABELS[step]}
              {done && <span className="sr-only"> (done)</span>}
            </span>
          </li>
        );
      })}
    </ol>
  );
}