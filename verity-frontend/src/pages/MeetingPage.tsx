import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api';
import Alert from '../components/Alert';
import { CLAIM_STYLES } from '../components/ClaimBadge';
import ClaimList, { type ClaimFilter } from '../components/ClaimList';
import Icon from '../components/Icon';
import ProcessingSteps from '../components/ProcessingSteps';
import RecordingMap from '../components/RecordingMap';
import { IN_PROGRESS, StatusBadge } from '../components/StatusBadge';
import Tabs from '../components/Tabs';
import TranscriptViewer from '../components/TranscriptViewer';
import { Loading } from '../components/Waveform';
import { useMeetingProgress } from '../hooks/useMeetingProgress';
import { usePageTitle } from '../hooks/usePageTitle';
import { formatDate, formatTime } from '../lib/format';
import type { ActionItem, Classification, MeetingDetail, Minutes } from '../types';

const CLASSES: Classification[] = ['SUPPORTED', 'PARTIALLY_SUPPORTED', 'UNSUPPORTED'];

// FR: owners, deadlines and priorities are never guessed.
const stated = (value: string | null) => value ?? <span className="text-muted">Not stated</span>;

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h2 className="mb-3 text-lg font-bold">{title}</h2>
      {children}
    </section>
  );
}

function PlainList({ items, empty }: { items: string[]; empty: string }) {
  if (items.length === 0) return <p className="text-muted">{empty}</p>;
  return (
    <ul className="list-disc space-y-2 pl-5 marker:text-primary">
      {items.map((item, i) => <li key={i}>{item}</li>)}
    </ul>
  );
}

function MinutesPanel({ minutes }: { minutes: Minutes }) {
  return (
    <div className="space-y-9">
      <Section title="Summary"><p className="max-w-prose text-lg leading-relaxed">{minutes.executive_summary}</p></Section>
      <div className="grid gap-9 md:grid-cols-2">
        <Section title="Decisions"><PlainList items={minutes.decisions} empty="No decisions were recorded." /></Section>
        <Section title="Open questions"><PlainList items={minutes.open_questions} empty="No open questions were recorded." /></Section>
      </div>
      <Section title="Discussion">
        {minutes.discussion_points.length === 0 && <p className="text-muted">No discussion points were recorded.</p>}
        <dl className="divide-y divide-line border-t border-line">
          {minutes.discussion_points.map((d, i) => (
            <div key={i} className="grid gap-1 py-4 sm:grid-cols-[11rem_1fr] sm:gap-6">
              <dt className="font-semibold">{d.topic}</dt>
              <dd>{d.summary}</dd>
            </div>
          ))}
        </dl>
      </Section>
    </div>
  );
}

function ActionItems({ items, onTime }: { items: ActionItem[]; onTime: (seconds: number) => void }) {
  if (items.length === 0) return <p className="py-6 text-center text-muted">No action items were recorded.</p>;
  return (
    <ul className="-my-5 divide-y divide-line">
      {items.map((a) => (
        <li key={a.item_id} className="py-5">
          <div className="flex items-start justify-between gap-4">
            <p className="text-lg font-semibold leading-snug">{a.task}</p>
            <button
              type="button"
              onClick={() => onTime(a.timestamp_ref)}
              className="shrink-0 font-semibold tabular-nums text-primary hover:underline"
              aria-label={`Show ${formatTime(a.timestamp_ref)} in the transcript`}
            >
              {formatTime(a.timestamp_ref)}
            </button>
          </div>
          <dl className="mt-2 grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-3">
            <div><dt className="text-sm text-muted">Owner</dt><dd>{stated(a.owner)}</dd></div>
            <div><dt className="text-sm text-muted">Deadline</dt><dd>{stated(a.deadline)}</dd></div>
            <div><dt className="text-sm text-muted">Priority</dt><dd>{stated(a.priority && a.priority.charAt(0) + a.priority.slice(1).toLowerCase())}</dd></div>
          </dl>
        </li>
      ))}
    </ul>
  );
}

type TabId = 'minutes' | 'actions' | 'claims';

export default function MeetingPage() {
  const { id } = useParams<{ id: string }>();
  const [meeting, setMeeting] = useState<MeetingDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [playingId, setPlayingId] = useState<string | null>(null);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [tab, setTab] = useState<TabId>('minutes');
  const [claimFilter, setClaimFilter] = useState<{ filter: ClaimFilter; key: number }>({ filter: 'ALL', key: 0 });
  const mediaRef = useRef<HTMLAudioElement>(null);
  const transcriptRef = useRef<HTMLElement>(null);
  usePageTitle(meeting?.title);

  const load = useCallback(async () => {
    if (!id) return;
    try {
      setMeeting(await api.getMeeting(id));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load this meeting.');
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  const inProgress = !!meeting && IN_PROGRESS.includes(meeting.status);
  const { progress, connected } = useMeetingProgress(id, inProgress, load);
  const liveStatus = progress?.status ?? meeting?.status;

  // Scrolls inside the transcript. The page itself moves only when the transcript is off screen (phones).
  function revealSegment(segmentId: string) {
    const panel = transcriptRef.current;
    const list = panel?.querySelector<HTMLElement>('[data-transcript-list]');
    const item = document.getElementById(`seg-${segmentId}`);
    if (!panel || !list || !item) return;
    const behavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
    list.scrollTo({ top: item.offsetTop - (list.clientHeight - item.offsetHeight) / 2, behavior });
    const box = panel.getBoundingClientRect();
    if (box.top > window.innerHeight * 0.6 || box.bottom < 120) {
      window.scrollTo({ top: window.scrollY + box.top - 80, behavior });
    }
  }

  // FR-07: clicking a timestamp moves the player and highlights the segment.
  function seek(seconds: number, segmentId: string) {
    setFocusId(segmentId);
    revealSegment(segmentId);
    const el = mediaRef.current;
    if (el && meeting?.media_url) {
      el.currentTime = seconds;
      el.play().catch(() => undefined);
    }
  }

  function onTimeUpdate() {
    const t = mediaRef.current?.currentTime ?? 0;
    const seg = meeting?.transcript.find((s) => t >= s.start && t < s.end);
    setPlayingId(seg?.segment_id ?? null);
  }

  async function run(action: () => Promise<void>) {
    setNotice(null);
    try {
      await action();
    } catch (e) {
      setNotice(e instanceof Error ? e.message : 'Download failed.');
    }
  }

  function seekTime(seconds: number) {
    const seg = meeting?.transcript.find((s) => seconds >= s.start && seconds <= s.end);
    seek(seconds, seg?.segment_id ?? '');
  }

  function showClaims(filter: ClaimFilter) {
    // The new key resets the list even when the same filter is picked twice.
    setClaimFilter((prev) => ({ filter, key: prev.key + 1 }));
    setTab('claims');
  }

  if (error) {
    return (
      <Alert tone="bad">
        {error} <Link to="/" className="font-semibold underline underline-offset-4">Back to your dashboard</Link>
      </Alert>
    );
  }
  if (!meeting) return <Loading label="Loading meeting…" />;

  const complete = meeting.status === 'COMPLETE';
  const { claims, transcript, minutes } = meeting;

  return (
    <div className="space-y-6">
      <div>
        <Link to="/" className="inline-flex items-center gap-1 font-semibold text-muted hover:text-ink">
          <Icon name="back" className="h-4 w-4" /> Dashboard
        </Link>
        <div className="mt-3 flex flex-wrap items-end justify-between gap-4">
          <div className="min-w-0">
            <h1 className="text-3xl font-bold [overflow-wrap:anywhere]">{meeting.title}</h1>
            <p className="mt-1.5 flex flex-wrap items-center gap-x-5 gap-y-1 text-muted">
              <span>{formatDate(meeting.meeting_date)}</span>
              <StatusBadge status={liveStatus ?? meeting.status} />
            </p>
          </div>
          {complete && (
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => run(() => api.downloadTranscript(meeting.meeting_id))} className="btn btn-secondary">
                <Icon name="download" /> Transcript
              </button>
              <button type="button" onClick={() => run(() => api.downloadPdf(meeting.meeting_id))} className="btn btn-primary">
                <Icon name="file" /> Export PDF
              </button>
            </div>
          )}
        </div>
      </div>
      {notice && <Alert tone="warn">{notice}</Alert>}

      {inProgress && (
        <section className="panel p-5 sm:p-8" aria-labelledby="processing-title">
          <h2 id="processing-title" className="mb-6 text-xl font-bold">Processing your meeting</h2>
          <ProcessingSteps status={liveStatus ?? meeting.status} source={meeting.source} />
          {!!progress?.segments_total && progress.segments_transcribed != null && (
            <p className="mt-4 tabular-nums">Segments transcribed: {progress.segments_transcribed} of {progress.segments_total}</p>
          )}
          <p className="mt-6 border-t border-line pt-4 text-muted" role="status">
            {connected ? 'This page updates by itself.' : 'Reconnecting to live updates…'} You can also leave: the results will be waiting on your dashboard.
          </p>
        </section>
      )}

      {meeting.status === 'FAILED' && (
        <section className="panel p-5 sm:p-8">
          <h2 className="text-xl font-bold">Processing failed</h2>
          <p className="mt-2 text-bad">{meeting.failure_reason ?? 'An unknown error occurred.'}</p>
          <p className="mt-2 text-muted">Check that the recording plays on your computer, then upload it again.</p>
          <Link to="/upload" className="btn btn-primary mt-5">Upload again</Link>
        </section>
      )}

      {complete && (
        <>
          {transcript.length > 0 && (
            <section className="panel p-5 sm:px-7" aria-label="Recording">
              <RecordingMap segments={transcript} claims={claims} activeId={playingId ?? focusId} onSeek={seek} />
              {meeting.media_url && (
                <audio ref={mediaRef} src={meeting.media_url} controls onTimeUpdate={onTimeUpdate} className="mt-4 w-full" />
              )}
            </section>
          )}

          <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_24rem]">
            <div className="min-w-0 space-y-6">
              {claims.length > 0 && (
                <section aria-labelledby="check-title">
                  <h2 id="check-title" className="text-lg font-bold">
                    {claims.filter((c) => c.classification === 'SUPPORTED').length} of {claims.length} claims are supported by the transcript
                  </h2>
                  <div className="mt-3 flex h-2.5 gap-1" aria-hidden="true">
                    {CLASSES.map((k) => {
                      const n = claims.filter((c) => c.classification === k).length;
                      return n > 0 && <span key={k} className={`rounded-full ${CLAIM_STYLES[k].bar}`} style={{ flexGrow: n }} />;
                    })}
                  </div>
                  <div className="-ml-2 mt-2 flex flex-wrap gap-x-2">
                    {CLASSES.map((k) => (
                      <button key={k} type="button" onClick={() => showClaims(k)} className={`flex min-h-9 items-center gap-1.5 rounded-lg px-2 font-semibold hover:bg-sunken ${CLAIM_STYLES[k].text}`}>
                        <Icon name={CLAIM_STYLES[k].icon} className="h-4 w-4" />
                        {claims.filter((c) => c.classification === k).length} {CLAIM_STYLES[k].label.toLowerCase()}
                      </button>
                    ))}
                  </div>
                </section>
              )}

              <div className="panel">
                {minutes ? (
                  <Tabs<TabId>
                    label="Meeting results"
                    value={tab}
                    onChange={(t) => { setClaimFilter({ filter: 'ALL', key: 0 }); setTab(t); }}
                    tabs={[
                      { id: 'minutes', label: 'Minutes' },
                      { id: 'actions', label: 'Action items', count: meeting.action_items.length },
                      { id: 'claims', label: 'Claims', count: claims.length },
                    ]}
                  >
                    {tab === 'minutes' && <MinutesPanel minutes={minutes} />}
                    {tab === 'actions' && <ActionItems items={meeting.action_items} onTime={seekTime} />}
                    {tab === 'claims' && (
                      <ClaimList key={claimFilter.key} initialFilter={claimFilter.filter} claims={claims} transcript={transcript} onEvidenceClick={seek} />
                    )}
                  </Tabs>
                ) : (
                  <div className="p-5 sm:p-8">
                    <h2 className="text-xl font-bold">No minutes for this meeting</h2>
                    <p className="mt-2 max-w-prose text-muted">
                      {transcript.length > 0
                        ? 'The recording was transcribed, but no minutes or claim checks were produced. You can read, search and download the transcript.'
                        : 'Processing finished without producing minutes or a transcript.'}
                    </p>
                  </div>
                )}
              </div>

              {!!meeting.mentioned_names?.length && (
                <section className="panel p-5 sm:px-7" aria-labelledby="names-title">
                  <h2 id="names-title" className="text-lg font-bold">Names mentioned</h2>
                  <p className="mt-1 text-sm text-muted">
                    Possible names picked out of the transcript. Spelling is not checked, and places or products can appear here too.
                  </p>
                  <ul className="mt-3 flex flex-wrap gap-2">
                    {meeting.mentioned_names.map((n) => (
                      <li key={n} className="rounded-full bg-sunken px-3 py-1 text-sm">{n}</li>
                    ))}
                  </ul>
                </section>
              )}
            </div>

            <section ref={transcriptRef} aria-labelledby="transcript-title" className="panel flex flex-col p-5 lg:sticky lg:top-[5.5rem] lg:h-[calc(100vh-7rem)]">
              <h2 id="transcript-title" className="mb-3 text-lg font-bold">Transcript</h2>
              {meeting.speaker_notice && <Alert tone="warn" className="mb-3 text-sm">{meeting.speaker_notice}</Alert>}
              <TranscriptViewer segments={transcript} playingId={playingId} focusId={focusId} onSeek={seek} />
              {!meeting.media_url && transcript.length > 0 && (
                <p className="mt-3 border-t border-line pt-3 text-sm text-muted">Audio playback is not available for this meeting. Timestamps still highlight the transcript.</p>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}