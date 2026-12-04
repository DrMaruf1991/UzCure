'use client';

import { useEffect } from 'react';
import { usePathname } from 'next/navigation';
import { restoreStoredLanguage } from '@/lib/i18n';

/**
 * Restores the shared preference everywhere, but hydrates the large clinical
 * dictionary only inside the authenticated workspace. Public pages use their
 * compact `publicCopy` contract and must not download unused clinical copy.
 */
export function LocaleBootstrap() {
  const pathname = usePathname();
  useEffect(
    () => restoreStoredLanguage(pathname.startsWith('/dashboard') ? 'workspace' : 'public'),
    [pathname],
  );
  return null;
}
