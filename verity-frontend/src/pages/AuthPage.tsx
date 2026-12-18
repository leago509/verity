import { useEffect, useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';
import Alert from '../components/Alert';
import { ClaimBadge } from '../components/ClaimBadge';
import Icon from '../components/Icon';
import { LogoMark, Wordmark } from '../components/Logo';
import ThemeToggle from '../components/ThemeToggle';
import { usePageTitle } from '../hooks/usePageTitle';

// Bars for the panel: the logo's diamond-shaped waveform, stretched into three speaking turns.
const WAVE = [9, 17, 13].flatMap((n) => Array.from({ length: n }, (_, i) => 1 - Math.abs(i - (n - 1) / 2) / (n / 2)));

// Sizes are compact by default so the page fits a laptop screen; tall screens (820px+) get more space.

/** Shows what Verity does with one worked example, instead of describing it. */
function ExamplePanel() {
  return (
    <aside className="hidden flex-col justify-center bg-ok-soft px-12 py-6 lg:flex xl:px-20">
      <div className="mx-auto w-full max-w-xl">
        <p className="font-display text-3xl font-bold leading-[1.15] [@media(min-height:820px)]:text-5xl">Minutes you can check against what was said.</p>
        <p className="mt-3 max-w-md text-muted [@media(min-height:820px)]:mt-5 [@media(min-height:820px)]:text-lg">
          Upload a meeting recording. Verity writes the minutes, then links each statement to the moment that backs it up.
        </p>

        <div className="mt-6 [@media(min-height:820px)]:mt-12" role="img" aria-label="Example: a supported claim linked to its place in a recording, and an unsupported claim with no evidence.">
          <div className="flex h-16 items-center gap-1.5 [@media(min-height:820px)]:h-24">
            {WAVE.map((h, i) => (
              <span
                key={i}
                className={`flex-1 animate-rise rounded-full ${i >= 9 && i < 26 ? 'bg-primary' : 'bg-line-strong/50'}`}
                style={{ height: `${12 + h * 88}%`, animationDelay: `${i * 14}ms` }}
              />
            ))}
          </div>
          <div className="ml-[42%] h-5 w-0.5 bg-primary [@media(min-height:820px)]:h-8" />
          <div className="panel divide-y divide-line">
            <div className="px-5 py-3.5">
              <div className="flex items-start justify-between gap-4">
                <p className="text-lg font-semibold">The team agreed to launch on March 28.</p>
                <ClaimBadge classification="SUPPORTED" />
              </div>
              <p className="mt-1 text-muted"><span className="font-semibold text-primary">0:32</span> “Okay, let us agree on March 28 for the launch.”</p>
            </div>
            <div className="px-5 py-3.5">
              <div className="flex items-start justify-between gap-4">
                <p className="text-lg font-semibold">The team decided to hire two more testers.</p>
                <ClaimBadge classification="UNSUPPORTED" />
              </div>
              <p className="mt-1 text-muted">Evidence unavailable</p>
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}

export default function AuthPage({ mode }: { mode: 'login' | 'register' }) {
  const { user, login, register } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from ?? '/';
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const isLogin = mode === 'login';
  usePageTitle(isLogin ? 'Log in' : 'Create account');

  // Moving between log in and register keeps the typed email but not the old error.
  useEffect(() => setError(null), [mode]);

  if (user) return <Navigate to={from} replace />;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!isLogin && password.length < 8) {
      setError('Password must be at least 8 characters.');
      return;
    }
    setBusy(true);
    try {
      if (isLogin) await login(email, password);
      else await register(name, email, password);
      navigate(from, { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-screen lg:grid-cols-[minmax(26rem,5fr)_7fr]">
      <main className="relative flex flex-col justify-center bg-surface px-6 py-5 sm:px-12">
        <div className="absolute right-3 top-3"><ThemeToggle /></div>
        <div className="mx-auto w-full max-w-sm">
          <div className="flex items-center gap-4">
            <LogoMark className="h-14 [@media(min-height:820px)]:h-20" />
            <div>
              <Wordmark className="h-5" />
              <p className="mt-1 text-sm text-muted">Verified meeting records</p>
            </div>
          </div>
          <h1 className="mt-5 text-2xl font-bold [@media(min-height:820px)]:mt-10">{isLogin ? 'Log in to your account' : 'Create your account'}</h1>

          <form onSubmit={onSubmit} className="mt-4 space-y-3 [@media(min-height:820px)]:mt-6 [@media(min-height:820px)]:space-y-5">
            {!isLogin && (
              <label className="block font-semibold">
                Name
                <input className="field mt-1 font-normal" autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} required />
              </label>
            )}
            <label className="block font-semibold">
              Email
              <input type="email" className="field mt-1 font-normal" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
            </label>
            <div>
              <label htmlFor="password" className="block font-semibold">Password</label>
              <div className="relative mt-1">
                <input
                  id="password"
                  type={showPassword ? 'text' : 'password'}
                  className="field pr-12"
                  autoComplete={isLogin ? 'current-password' : 'new-password'}
                  aria-describedby={isLogin ? undefined : 'password-hint'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  className="btn-icon absolute right-0.5 top-0.5"
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                >
                  <Icon name={showPassword ? 'eyeOff' : 'eye'} />
                </button>
              </div>
              {!isLogin && <p id="password-hint" className="mt-1 text-sm text-muted">Use at least 8 characters.</p>}
            </div>
            {error && <Alert tone="bad">{error}</Alert>}
            <button disabled={busy} className="btn btn-primary min-h-11 w-full">
              {busy ? (isLogin ? 'Logging in…' : 'Creating account…') : isLogin ? 'Log in' : 'Create account'}
            </button>
          </form>

          <p className="mt-4 text-muted [@media(min-height:820px)]:mt-6">
            {isLogin ? 'No account yet? ' : 'Already registered? '}
            <Link className="link" to={isLogin ? '/register' : '/login'} state={location.state}>{isLogin ? 'Create one' : 'Log in'}</Link>
          </p>
        </div>
      </main>
      <ExamplePanel />
    </div>
  );
}