import { useEffect } from 'react';

export function useDocumentTitle(title: string) {
  useEffect(() => {
    document.title = title ? `${title} - Eko NADIA` : 'Eko NADIA';
  }, [title]);
}
