'use client';

/** Account overview: who you are in this project, and what your role allows. */
import Link from 'next/link';

import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { useMe } from '@/lib/session';

const ROLE_BLURB: Record<string, string> = {
  admin:
    'Full control: members, API keys, target configuration, retention apply, adversarial authorisation.',
  annotator: 'Runs evaluations, curates datasets, labels cases, materialises adversarial packs.',
  viewer: 'Read-only: traces, runs, scores and diagnoses.',
};

export default function AccountPage() {
  const me = useMe();
  if (!me) return null;

  const rows: [string, string][] = [
    ['Signed in as', me.member?.email ?? '(api key)'],
    ['Role', me.role],
    ['Authentication', me.mode === 'session' ? 'Login session' : 'API key'],
    ['Project', me.projectSlug],
    ['Organisation', me.orgId],
  ];

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Account</CardTitle>
          <CardDescription>{ROLE_BLURB[me.role] ?? 'Role permissions apply.'}</CardDescription>
        </CardHeader>
        <CardContent>
          <dl className="grid gap-3 sm:grid-cols-2">
            {rows.map(([label, value]) => (
              <div key={label}>
                <dt className="text-xs uppercase tracking-wide text-muted-foreground">{label}</dt>
                <dd className="mt-0.5 flex items-center gap-2 text-sm font-medium">
                  {value}
                  {label === 'Role' ? <Badge variant="muted">{me.role}</Badge> : null}
                </dd>
              </div>
            ))}
          </dl>
        </CardContent>
      </Card>

      <div className="grid gap-4 sm:grid-cols-3">
        {[
          {
            href: '/settings/members',
            title: 'Members',
            text: 'Provision logins and set roles. Admin only.',
          },
          {
            href: '/settings/retention',
            title: 'Retention',
            text: 'How long traces and runs are kept, with a dry run before anything is deleted.',
          },
          {
            href: '/settings/packs',
            title: 'Adversarial packs',
            text: 'Built-in injection, tool-misuse and exfiltration cases, and target authorisation.',
          },
        ].map((item) => (
          <Link key={item.href} href={item.href} className="block">
            <Card className="h-full transition-colors hover:border-primary/50">
              <CardHeader>
                <CardTitle className="text-base">{item.title}</CardTitle>
                <CardDescription>{item.text}</CardDescription>
              </CardHeader>
            </Card>
          </Link>
        ))}
      </div>
    </div>
  );
}
