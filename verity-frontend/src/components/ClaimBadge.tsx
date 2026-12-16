import type { Classification } from '../types';
import Icon, { type IconName } from './Icon';

export const CLAIM_STYLES: Record<Classification, { label: string; icon: IconName; text: string; soft: string; bar: string }> = {
  SUPPORTED: { label: 'Supported', icon: 'check', text: 'text-ok', soft: 'bg-ok-soft', bar: 'bg-ok' },
  PARTIALLY_SUPPORTED: { label: 'Partially supported', icon: 'partial', text: 'text-warn', soft: 'bg-warn-soft', bar: 'bg-warn-bar' },
  UNSUPPORTED: { label: 'Unsupported', icon: 'cross', text: 'text-bad', soft: 'bg-bad-soft', bar: 'bg-bad' },
};

export function ClaimBadge({ classification }: { classification: Classification }) {
  const { label, icon, text, soft } = CLAIM_STYLES[classification];
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-0.5 text-sm font-semibold ${soft} ${text}`}>
      <Icon name={icon} className="h-3.5 w-3.5" />
      <span>{label}</span>
    </span>
  );
}