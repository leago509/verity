import { useEffect } from 'react';

/** Sets the browser tab title, e.g. "Upload | Verity". */
export function usePageTitle(title: string | undefined) {
  useEffect(() => {
    document.title = title ? `${title} | Verity` : 'Verity';
  }, [title]);
}