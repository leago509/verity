import type { ReactNode } from 'react';
import Icon from './Icon';

const TONES = {
  ok: 'bg-ok-soft text-ok',
  warn: 'bg-warn-soft text-warn',
  bad: 'bg-bad-soft text-bad',
};

export default function Alert({ tone, children, className = '' }: { tone: keyof typeof TONES; children: ReactNode; className?: string }) {
  return (
    <div role={tone === 'ok' ? 'status' : 'alert'} className={`flex gap-2.5 rounded-lg px-3.5 py-2.5 ${TONES[tone]} ${className}`}>
      <Icon name={tone === 'ok' ? 'check' : 'alert'} className="mt-0.5 h-5 w-5" />
      <div className="min-w-0 [overflow-wrap:anywhere]">{children}</div>
    </div>
  );
}