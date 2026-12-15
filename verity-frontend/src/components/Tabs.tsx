import { useRef, type KeyboardEvent, type ReactNode } from 'react';

interface Tab<T extends string> {
  id: T;
  label: string;
  count?: number;
}

interface Props<T extends string> {
  tabs: Tab<T>[];
  value: T;
  onChange: (id: T) => void;
  label: string;
  children: ReactNode;
}

/** Accessible tabs: arrow keys, Home and End move between them. `children` is the open panel. */
export default function Tabs<T extends string>({ tabs, value, onChange, label, children }: Props<T>) {
  const listRef = useRef<HTMLDivElement>(null);

  function onKeyDown(e: KeyboardEvent) {
    const i = tabs.findIndex((t) => t.id === value);
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const n = (next + tabs.length) % tabs.length;
    onChange(tabs[n].id);
    (listRef.current?.children[n] as HTMLElement | undefined)?.focus();
  }

  return (
    <div>
      <div ref={listRef} role="tablist" aria-label={label} onKeyDown={onKeyDown} className="flex gap-1 overflow-x-auto border-b border-line px-3 sm:px-4">
        {tabs.map((t) => {
          const selected = t.id === value;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              id={`tab-${t.id}`}
              aria-selected={selected}
              aria-controls={`panel-${t.id}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => onChange(t.id)}
              className={`whitespace-nowrap border-b-2 px-2 py-3.5 font-semibold outline-offset-[-4px] transition-colors sm:px-3 ${selected ? 'border-primary text-ink' : 'border-transparent text-muted hover:text-ink'}`}
            >
              {t.label}
              {t.count !== undefined && <span className="ml-1.5 font-normal tabular-nums text-muted">{t.count}</span>}
            </button>
          );
        })}
      </div>
      <div role="tabpanel" id={`panel-${value}`} aria-labelledby={`tab-${value}`} className="p-5 sm:p-7">
        {children}
      </div>
    </div>
  );
}