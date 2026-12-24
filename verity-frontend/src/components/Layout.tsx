import { useEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';
import Icon from './Icon';
import { LogoMark, Wordmark } from './Logo';
import ThemeToggle from './ThemeToggle';

const linkCls = ({ isActive }: { isActive: boolean }) =>
  `flex h-16 items-center border-b-2 px-2 font-semibold transition-colors sm:px-3 ${
    isActive ? 'border-primary text-ink' : 'border-transparent text-muted hover:text-ink'
  }`;

function AccountMenu() {
  const { user, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      setOpen(false);
      buttonRef.current?.focus();
    };
    document.addEventListener('pointerdown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const name = user?.name || user?.email || 'Account';
  return (
    <div ref={ref} className="relative">
      <button
        ref={buttonRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-label={`Account menu for ${name}`}
        className="flex h-10 items-center gap-2 rounded-lg px-1.5 transition-colors hover:bg-sunken"
      >
        <span className="flex h-7 w-7 items-center justify-center rounded-full bg-mint font-display text-sm font-bold text-[#12261C]">
          {name.charAt(0).toUpperCase()}
        </span>
        <span className="hidden max-w-40 truncate font-semibold md:block">{name}</span>
        <Icon name="chevron" className={`hidden h-4 w-4 text-muted transition-transform sm:block ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <div className="absolute right-0 top-12 z-30 w-64 rounded-xl border border-line bg-surface p-1.5 shadow-pop">
          <div className="px-3 py-2">
            <p className="truncate font-semibold">{name}</p>
            <p className="truncate text-sm text-muted">{user?.email}</p>
          </div>
          <button type="button" onClick={logout} className="flex min-h-10 w-full items-center gap-2.5 rounded-lg px-3 text-left hover:bg-sunken">
            <Icon name="logout" className="h-5 w-5 text-muted" /> Log out
          </button>
        </div>
      )}
    </div>
  );
}

export default function Layout() {
  const { pathname } = useLocation();

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [pathname]);

  return (
    <div className="min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-3 focus:z-50 focus:rounded-lg focus:bg-surface focus:px-4 focus:py-2">
        Skip to content
      </a>
      <header className="sticky top-0 z-20 border-b border-line bg-surface">
        <div className="mx-auto flex h-16 max-w-7xl items-center gap-3 px-4 sm:gap-8 sm:px-6">
          <Link to="/" className="flex items-center gap-3" aria-label="Verity dashboard">
            <LogoMark className="h-10 sm:h-11" />
            <Wordmark className="hidden h-4 sm:block" />
          </Link>
          <nav className="flex gap-1" aria-label="Main">
            <NavLink to="/" end className={linkCls}>Dashboard</NavLink>
            <NavLink to="/upload" className={linkCls}>Upload</NavLink>
            <NavLink to="/record" className={linkCls}>Record</NavLink>
          </nav>
          <div className="ml-auto flex items-center gap-1 sm:gap-2">
            <ThemeToggle />
            <AccountMenu />
          </div>
        </div>
      </header>
      <main id="main" tabIndex={-1} className="mx-auto max-w-7xl px-4 py-8 outline-none sm:px-6 sm:py-10">
        <Outlet />
      </main>
    </div>
  );
}