import type { ReactNode } from 'react';

// Small hand-drawn set on a 20x20 grid, so the app needs no icon package.
const PATHS = {
  alert: <><circle cx="10" cy="10" r="7.5" /><path d="M10 6.2v4.6M10 13.6v.1" /></>,
  back: <path d="M12 4.5 6.5 10l5.5 5.5" />,
  check: <path d="m4 10.5 4 4 8-9.5" />,
  chevron: <path d="m5.5 8 4.5 4.5L14.5 8" />,
  close: <path d="m5 5 10 10M15 5 5 15" />,
  cross: <path d="m5.5 5.5 9 9M14.5 5.5l-9 9" />,
  down: <path d="M10 4v12M5 11l5 5 5-5" />,
  download: <path d="M10 3v9M6 8.5l4 4 4-4M3.5 16.5h13" />,
  eye: <><path d="M2 10s3-5.5 8-5.5S18 10 18 10s-3 5.5-8 5.5S2 10 2 10Z" /><circle cx="10" cy="10" r="2.3" /></>,
  eyeOff: <><path d="M2 10s3-5.5 8-5.5S18 10 18 10s-3 5.5-8 5.5S2 10 2 10Z" /><path d="m3.5 16.5 13-13" /></>,
  file: <path d="M5 2.5h6.5L15.5 6.5v11H5zM11 2.5V7h4.5" />,
  logout: <path d="M8 3.5H3.5v13H8M12.5 6.5 16 10l-3.5 3.5M16 10H7.5" />,
  mic: <><path d="M7.5 4.5a2.5 2.5 0 0 1 5 0V10a2.5 2.5 0 0 1-5 0Z" /><path d="M4.5 9.5a5.5 5.5 0 0 0 11 0M10 15v2.5" /></>,
  moon: <path d="M16.5 12A7 7 0 0 1 8 3.5a7 7 0 1 0 8.5 8.5Z" />,
  partial: <path d="M4.5 10h11" />,
  record: <circle cx="10" cy="10" r="5" fill="currentColor" stroke="none" />,
  search: <><circle cx="8.8" cy="8.8" r="5.3" /><path d="m13 13 4 4" /></>,
  stop: <rect x="5" y="5" width="10" height="10" rx="1.5" fill="currentColor" stroke="none" />,
  sun: <><circle cx="10" cy="10" r="3.3" /><path d="M10 1.8v1.7M10 16.5v1.7M1.8 10h1.7M16.5 10h1.7M4.2 4.2l1.2 1.2M14.6 14.6l1.2 1.2M15.8 4.2l-1.2 1.2M5.4 14.6l-1.2 1.2" /></>,
  up: <path d="M10 16V4M5 9l5-5 5 5" />,
  upload: <path d="M10 12.5v-9M6 7l4-4 4 4M3.5 16.5h13" />,
  video: <path d="M2.5 5.5h10v9h-10zM12.5 9l5-3v8l-5-3" />,
} satisfies Record<string, ReactNode>;

export type IconName = keyof typeof PATHS;

/** Decorative by default: give the surrounding button or text the accessible name. */
export default function Icon({ name, className = 'h-5 w-5' }: { name: IconName; className?: string }) {
  return (
    <svg
      viewBox="0 0 20 20"
      className={`shrink-0 ${className}`}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {PATHS[name]}
    </svg>
  );
}