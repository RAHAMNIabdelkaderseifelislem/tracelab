'use client';

/**
 * The settings area: account, members, retention, adversarial packs.
 *
 * These pages act as a *person*, not as the deployment's project key, so
 * they require a login session. The guard lives here rather than per page:
 * no token (or a dead one) redirects to /login before any page renders its
 * forms. Role gating is still the API's job — the matrix refuses under-role
 * calls with 403s the pages surface — this layout only knows who is signed
 * in well enough to say so in the header.
 */
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import type * as React from 'react';
import { useEffect } from 'react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { sessionCall, setSessionToken, useMe } from '@/lib/session';

const SUBNAV = [
  { href: '/settings', label: 'Account' },
  { href: '/settings/members', label: 'Members' },
  { href: '/settings/retention', label: 'Retention' },
  { href: '/settings/alerts', label: 'Alerts' },
  { href: '/settings/packs', label: 'Adversarial packs' },
];

export default function SettingsLayout({ children }: { children: React.ReactNode }) {
  const me = useMe();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (me === null) router.replace('/login');
  }, [me, router]);

  async function logout() {
    await sessionCall('POST', 'v1/auth/logout');
    setSessionToken(null);
    router.replace('/login');
  }

  if (me === undefined) {
    return <p className="text-sm text-muted-foreground">Loading your session…</p>;
  }
  if (me === null) {
    return <p className="text-sm text-muted-foreground">Redirecting to login…</p>;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <nav className="flex items-center gap-1 text-sm">
          {SUBNAV.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className={
                pathname === item.href
                  ? 'rounded-md bg-accent px-2.5 py-1.5 font-medium text-accent-foreground'
                  : 'rounded-md px-2.5 py-1.5 text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground'
              }
            >
              {item.label}
            </Link>
          ))}
        </nav>
        <div className="ml-auto flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">{me.member?.email ?? me.mode}</span>
          <Badge variant="muted">{me.role}</Badge>
          <Button type="button" variant="outline" size="sm" onClick={() => void logout()}>
            Log out
          </Button>
        </div>
      </div>
      {children}
    </div>
  );
}
