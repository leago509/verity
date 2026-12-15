import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api';
import Alert from '../components/Alert';
import GoogleMeetCard from '../components/GoogleMeetCard';
import Icon from '../components/Icon';
import { LogoMark } from '../components/Logo';
import { IN_PROGRESS, StatusBadge } from '../components/StatusBadge';
import { Loading } from '../components/Waveform';
import { usePageTitle } from '../hooks/usePageTitle';
import { formatDate } from '../lib/format';
import type { MeetingSummary } from '../types';

type Filter = 'all' | 'progress' | 'complete' | 'failed';

const FILTERS: { id: Filter; label: string; test: (m: MeetingSummary) => boolean }[] = [
  { id: 'all', label: 'All', test: () => true },
  { id: 'progress', label: 'In progress', test: (m) => IN_PROGRESS.includes(m.status) },
  { id: 'complete', label: 'Complete', test: (m) => m.status === 'COMPLETE' },
  { id: 'failed', label: 'Failed', test: (m) => m.status === 'FAILED' },
];

export default function DashboardPage() {
  usePageTitle('Dashboard');
  const [filter, setFilter] = useState<Filter>('all');
  const [query, setQuery] = useState('');
  const [meetings, setMeetings] = useState<MeetingSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setMeetings(await api.listMeetings());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load meetings.');
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // Refresh every 8 s while anything is still processing.
  useEffect(() => {
    if (!meetings?.some((m) => IN_PROGRESS.includes(m.status))) return;
    const t = setInterval(load, 8000);
    return () => clearInterval(t);
  }, [meetings, load]);

  const test = FILTERS.find((f) => f.id === filter)!.test;
  const q = query.trim().toLowerCase();
  const shown = meetings?.filter((m) => test(m) && m.title.toLowerCase().includes(q)) ?? [];

  return (
    <div>
      <div className="mb-8 flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-3xl font-bold">Your meetings</h1>
        <Link to="/upload" className="btn btn-primary"><Icon name="upload" /> Upload recording</Link>
      </div>

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <section aria-label="Meetings" className="min-w-0">
          {error && (
            <Alert tone="bad" className="mb-4">
              {error} <button type="button" onClick={load} className="font-semibold underline underline-offset-4">Try again</button>
            </Alert>
          )}
          {meetings === null && !error && <Loading label="Loading your meetings…" />}

          {meetings && meetings.length === 0 && (
            <div className="panel flex flex-col items-center px-6 py-16 text-center">
              <LogoMark className="h-20" />
              <h2 className="mt-6 text-xl font-bold">No meetings yet</h2>
              <p className="mt-2 max-w-sm text-muted">Upload an MP3, MP4 or WAV file and Verity will turn it into minutes you can check.</p>
              <Link to="/upload" className="btn btn-primary mt-6">Upload your first recording</Link>
            </div>
          )}

          {meetings && meetings.length > 0 && (
            <>
              <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap gap-1" role="group" aria-label="Filter by status">
                  {FILTERS.map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      aria-pressed={filter === f.id}
                      onClick={() => setFilter(f.id)}
                      className={`min-h-10 rounded-lg px-3 font-semibold transition-colors ${filter === f.id ? 'bg-ok-soft text-ok' : 'text-muted hover:bg-sunken hover:text-ink'}`}
                    >
                      {f.label} <span className="font-normal tabular-nums">{meetings.filter(f.test).length}</span>
                    </button>
                  ))}
                </div>
                <div className="relative w-full sm:w-60">
                  <Icon name="search" className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-muted" />
                  <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search titles" aria-label="Search meetings by title" className="field pl-9" />
                </div>
              </div>

              <ul className="panel divide-y divide-line overflow-hidden">
                {shown.map((m) => (
                  <li key={m.meeting_id} className="relative flex flex-col gap-2 px-5 py-4 transition-colors hover:bg-sunken/60 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
                    <div className="min-w-0">
                      {/* The link stretches over the whole row. */}
                      <Link to={`/meetings/${m.meeting_id}`} className="text-lg font-semibold [overflow-wrap:anywhere] after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:outline focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-primary">
                        {m.title}
                      </Link>
                      {m.results_ready_notice && m.status === 'COMPLETE' && (
                        <span className="ml-2.5 inline-block rounded-md bg-ok-soft px-2 py-0.5 align-middle text-sm font-semibold text-ok">Results ready</span>
                      )}
                      <p className="mt-0.5 flex flex-wrap gap-x-5 text-muted">
                        <span>{formatDate(m.meeting_date)}</span>
                        <span className="flex items-center gap-1.5">
                          <Icon name={m.source === 'UPLOAD' ? 'file' : 'video'} className="h-4 w-4" />
                          {m.source === 'UPLOAD' ? 'Manual upload' : 'Google Meet'}
                        </span>
                      </p>
                      {m.status === 'FAILED' && m.failure_reason && <p className="mt-1 text-bad">{m.failure_reason}</p>}
                    </div>
                    <div className="sm:w-48 sm:shrink-0"><StatusBadge status={m.status} /></div>
                  </li>
                ))}
                {shown.length === 0 && (
                  <li className="px-5 py-12 text-center text-muted">
                    No meetings match.{' '}
                    <button type="button" className="link" onClick={() => { setFilter('all'); setQuery(''); }}>Show all meetings</button>
                  </li>
                )}
              </ul>
            </>
          )}
        </section>
        <GoogleMeetCard />
      </div>
    </div>
  );
}