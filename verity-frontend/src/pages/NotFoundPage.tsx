import { Link } from 'react-router-dom';
import { LogoMark } from '../components/Logo';
import { usePageTitle } from '../hooks/usePageTitle';

export default function NotFoundPage() {
  usePageTitle('Page not found');
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 px-6 text-center">
      <LogoMark className="h-20" />
      <h1 className="text-3xl font-bold">Page not found</h1>
      <p className="text-muted">The address may be mistyped, or the page may have moved.</p>
      <Link to="/" className="btn btn-primary mt-2">Go to your dashboard</Link>
    </main>
  );
}