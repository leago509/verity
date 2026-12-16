import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api';
import Alert from '../components/Alert';
import Icon from '../components/Icon';
import { usePageTitle } from '../hooks/usePageTitle';
import { formatTime } from '../lib/format';
import { NoTabAudioError, PIECE_MS, PieceUploader, startCapture, supported, type Capture } from '../lib/liveRecorder';

type Phase = 'setup' | 'starting' | 'recording' | 'finishing';

function Meter({ label, level }: { label: string; level: number | null }) {
  const pct = Math.round((level ?? 0) * 100);
  return (
    <div>
      <div className="flex justify-between text-sm">
        <span className="font-semibold">{label}</span>
        <span className="text-muted">{level === null ? 'Off' : pct > 3 ? 'Hearing sound' : 'Quiet'}</span>
      </div>
      <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-sunken" aria-hidden="true">
        <div className="h-full rounded-full bg-primary transition-[width] duration-100" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

export default function RecordPage() {
  usePageTitle('Record');
  const navigate = useNavigate();
  const [phase, setPhase] = useState<Phase>('setup');
  const [title, setTitle] = useState('');
  const [withMic, setWithMic] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [micError, setMicError] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [levels, setLevels] = useState<{ tab: number; mic: number | null }>({ tab: 0, mic: null });
  const [, rerender] = useState(0);
  const [confirmDiscard, setConfirmDiscard] = useState(false);

  const meetingId = useRef<string | null>(null);
  const capture = useRef<Capture | null>(null);
  const uploader = useRef<PieceUploader | null>(null);
  const phaseRef = useRef<Phase>('setup');
  const mounted = useRef(true);
  const canRecord = supported();

  function go(p: Phase) {
    phaseRef.current = p;
    setPhase(p);
  }

  // Timer and level meters while recording
  useEffect(() => {
    if (phase !== 'recording') return;
    const started = Date.now() - elapsed * 1000;
    const timer = setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 500);
    let frame = 0;
    let last = 0;
    const tick = (t: number) => {
      if (t - last > 100 && capture.current) {
        setLevels(capture.current.levels());
        last = t;
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      clearInterval(timer);
      cancelAnimationFrame(frame);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase]);

  // Warn before closing the tab while audio is still being recorded or uploaded
  useEffect(() => {
    if (phase !== 'recording' && phase !== 'finishing') return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [phase]);

  // Leaving the page inside the app (for example to the dashboard) finishes the recording
  // instead of throwing it away: the upload and finish carry on in the background.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (phaseRef.current === 'recording') void finish();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function start() {
    setError(null);
    setMicError(null);
    go('starting');
    let cap: Capture;
    try {
      cap = await startCapture(withMic);
    } catch (e) {
      go('setup');
      if (e instanceof NoTabAudioError) setError(e.message);
      else if (e instanceof DOMException && e.name === 'NotAllowedError') setError('Sharing was cancelled, so nothing is being recorded.');
      else setError(e instanceof Error ? e.message : 'Could not start recording.');
      return;
    }
    try {
      meetingId.current = (await api.startRecording(title.trim())).meeting_id;
    } catch (e) {
      cap.stop();
      go('setup');
      setError(e instanceof Error ? e.message : 'Could not reach the server.');
      return;
    }
    const id = meetingId.current;
    const up = new PieceUploader((i, piece) => api.uploadRecordingChunk(id, i, piece), () => rerender((n) => n + 1));
    let index = 0;
    cap.recorder.ondataavailable = (e) => {
      if (e.data.size > 0) up.add(index++, e.data);
    };
    cap.onShareEnded(() => {
      if (phaseRef.current === 'recording') void finish();
    });
    capture.current = cap;
    uploader.current = up;
    setMicError(cap.micError);
    setElapsed(0);
    cap.recorder.start(PIECE_MS);
    go('recording');
  }

  async function stopCapture() {
    const cap = capture.current;
    if (!cap) return;
    if (cap.recorder.state !== 'inactive') {
      await new Promise<void>((resolve) => {
        cap.recorder.addEventListener('stop', () => resolve(), { once: true });
        cap.recorder.stop(); // hands over the last piece before 'stop' fires
      });
    }
    cap.stop();
    capture.current = null;
  }

  async function finish() {
    if (phaseRef.current !== 'recording' && phaseRef.current !== 'finishing') return;
    go('finishing');
    setError(null);
    await stopCapture();
    await uploader.current?.drained();
    const id = meetingId.current;
    if (!id) return;
    try {
      await api.finishRecording(id);
      if (mounted.current) navigate(`/meetings/${id}`);
    } catch (e) {
      setError(`${e instanceof Error ? e.message : 'Could not finish the recording.'} Your audio is saved on the server; try again.`);
    }
  }

  async function discard() {
    if (!confirmDiscard) {
      setConfirmDiscard(true);
      return;
    }
    setConfirmDiscard(false);
    await stopCapture();
    const id = meetingId.current;
    meetingId.current = null;
    uploader.current = null;
    go('setup');
    if (id) await api.cancelRecording(id).catch(() => undefined);
  }

  const up = uploader.current;

  return (
    <div className="mx-auto max-w-2xl">
      <h1 className="text-3xl font-bold">Record a meeting</h1>
      <p className="mt-1 text-muted">
        For meetings your platform can't record. Verity records the meeting while it happens, then transcribes it and writes the minutes.
      </p>

      {!canRecord && (
        <Alert tone="warn" className="mt-5">
          Recording needs Chrome or Edge on a computer: other browsers can't capture the sound of another tab. You can still upload a recording.
        </Alert>
      )}
      {error && <Alert tone="bad" className="mt-5">{error}</Alert>}

      {(phase === 'setup' || phase === 'starting') && (
        <>
          <ol className="panel mt-5 list-decimal space-y-2 py-4 pl-10 pr-5">
            <li>Join the meeting in another tab of this browser (Google Meet, Zoom or Teams on the web).</li>
            <li>Press <strong>Start recording</strong>. In the window that opens, choose the meeting's tab and turn on <strong>Share tab audio</strong>.</li>
            <li>Wear headphones if you can, so other people's voices are not picked up twice.</li>
          </ol>

          <label className="mt-5 block font-semibold">
            Meeting title
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              disabled={phase === 'starting'}
              className="field mt-1.5 font-normal"
              placeholder="For example, Sprint planning"
            />
          </label>
          <label className="mt-4 flex items-center gap-2.5">
            <input type="checkbox" checked={withMic} onChange={(e) => setWithMic(e.target.checked)} className="h-4 w-4 accent-primary" />
            Also record my microphone (your own voice)
          </label>

          <Alert tone="warn" className="mt-5">Tell everyone in the meeting that you are recording before you start.</Alert>

          <button type="button" onClick={start} disabled={!canRecord || phase === 'starting'} className="btn btn-primary mt-5 min-h-12 w-full">
            <Icon name="record" className="h-4 w-4" /> {phase === 'starting' ? 'Waiting for you to choose a tab…' : 'Start recording'}
          </button>
        </>
      )}

      {phase === 'recording' && (
        <section className="panel mt-5 p-5 sm:p-7" aria-live="polite">
          <div className="flex items-center gap-3">
            <span className="h-3 w-3 animate-pulse rounded-full bg-bad" aria-hidden="true" />
            <span className="font-semibold">Recording</span>
            <span className="ml-auto font-display text-3xl font-bold tabular-nums">{formatTime(elapsed)}</span>
          </div>
          <div className="mt-5 space-y-4">
            <Meter label="Meeting tab" level={levels.tab} />
            <Meter label="Your microphone" level={levels.mic} />
          </div>
          {micError && <Alert tone="warn" className="mt-4">{micError}</Alert>}
          <p className="mt-4 text-sm text-muted">
            {up?.sent ?? 0} {up?.sent === 1 ? 'piece' : 'pieces'} saved on the server
            {up && up.waiting > 0 && `, ${up.waiting} waiting`}
            {up?.lastError && ` (retrying: ${up.lastError})`}.
            {' '}You can switch to the meeting; keep this tab open. Stopping the share in the browser's bar also stops the recording.
          </p>
          <div className="mt-5 flex flex-wrap gap-2">
            <button type="button" onClick={() => void finish()} className="btn btn-primary flex-1">
              <Icon name="stop" className="h-4 w-4" /> Stop and process
            </button>
            <button type="button" onClick={() => void discard()} className="btn btn-secondary hover:text-bad">
              {confirmDiscard ? 'Click again to delete it' : 'Discard'}
            </button>
          </div>
        </section>
      )}

      {phase === 'finishing' && (
        <section className="panel mt-5 p-5 sm:p-7" aria-live="polite">
          <h2 className="text-xl font-bold">Saving the recording</h2>
          <p className="mt-2 text-muted">
            {up && up.waiting > 0
              ? `Uploading the last ${up.waiting} ${up.waiting === 1 ? 'piece' : 'pieces'}${up.lastError ? ` (retrying: ${up.lastError})` : ''}…`
              : 'Starting processing…'}
          </p>
          {error && (
            <button type="button" onClick={() => void finish()} className="btn btn-primary mt-4">
              Try again
            </button>
          )}
        </section>
      )}
    </div>
  );
}
