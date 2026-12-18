import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api, USE_MOCK } from '../api';
import type { GoogleMeetStatus } from '../types';
import Alert from './Alert';
import Icon from './Icon';

const NOTICES: Record<string, string> = {
  denied: 'Google Meet was not connected (access was declined).',
  no_refresh_token:
    'Google did not return offline access. Remove Verity from your Google account permissions and try again.',
};

/** Connect / disconnect Google Meet and trigger a manual check for new recordings. */
export default function GoogleMeetCard() {
  const [status, setStatus] = useState<GoogleMeetStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [warning, setWarning] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();

  const load = useCallback(async () => {
    try {
      setStatus(await api.getGoogleMeetStatus());
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load Google Meet status.');
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // Google sends the browser back to /?google=connected|denied|no_refresh_token
  useEffect(() => {
    const result = params.get('google');
    if (!result) return;
    // No notice for "connected": the card shows the real connection status instead.
    setWarning(NOTICES[result] ?? null);
    params.delete('google');
    setParams(params, { replace: true });
  }, [params, setParams]);

  const run = async (fn: () => Promise<void>, done?: string) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    setWarning(null);
    try {
      await fn();
      if (done) setMessage(done);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong.');
    } finally {
      setBusy(false);
    }
  };

  const connect = () =>
    run(async () => {
      window.location.href = await api.getGoogleMeetConnectUrl();
    });

  if (!status && !error) return null;

  // Demo mode has no Google account behind it, so it never offers to connect.
  const available = !USE_MOCK && status?.configured !== false;

  return (
    <section className="panel p-5" aria-label="Google Meet connection">
      <div className="flex items-center gap-2.5">
        <Icon name="video" className="h-5 w-5 text-primary" />
        <h2 className="font-bold">Google Meet</h2>
      </div>
      {!available ? (
        <p className="mt-2 text-muted">Not connected yet. Automatic import from Google Meet is coming later. For now, upload your recordings.</p>
      ) : status?.connected ? (
        <p className="mt-2 text-muted [overflow-wrap:anywhere]">
          Connected as <span className="font-semibold text-ink">{status.google_email}</span>. Recordings of meetings you
          organise are imported automatically.
        </p>
      ) : status?.status === 'revoked' ? (
        <p className="mt-2 text-warn">Access expired or was revoked. Reconnect to keep importing recordings.</p>
      ) : (
        <p className="mt-2 text-muted">Connect your Google account to import meeting recordings automatically.</p>
      )}

      {available && status?.connected && (
        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => run(() => api.syncGoogleMeet(), 'Checking for new recordings…')}
            className="btn btn-secondary"
          >
            Check for new recordings
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => run(() => api.disconnectGoogleMeet(), 'Google Meet disconnected.')}
            className="btn text-bad hover:bg-bad-soft"
          >
            Disconnect
          </button>
        </div>
      )}
      {available && status && !status.connected && (
        <button type="button" disabled={busy} onClick={connect} className="btn btn-secondary mt-4 w-full">
          {status.status === 'revoked' ? 'Reconnect Google Meet' : 'Connect Google Meet'}
        </button>
      )}
      {message && <Alert tone="ok" className="mt-4">{message}</Alert>}
      {warning && <Alert tone="warn" className="mt-4">{warning}</Alert>}
      {(error || status?.last_error) && <Alert tone="bad" className="mt-4">{error ?? status?.last_error}</Alert>}
    </section>
  );
}