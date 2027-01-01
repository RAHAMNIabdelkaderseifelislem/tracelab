'use client';

/**
 * Sign in with email + password (v0.8.0). The API returns a session token
 * once; it is kept in localStorage (see lib/session.ts for why that is the
 * intended place for a *user* credential, unlike the project key).
 */
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { errorText, fetchMe, getSessionToken, sessionCall, setSessionToken } from '@/lib/session';

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [projectSlug, setProjectSlug] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Already signed in? Go straight to settings.
  useEffect(() => {
    if (!getSessionToken()) return;
    void fetchMe().then((me) => {
      if (me) router.replace('/settings');
    });
  }, [router]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const result = await sessionCall<{ token: string }>('POST', 'v1/auth/login', {
      email,
      password,
      ...(projectSlug.trim() ? { projectSlug: projectSlug.trim() } : {}),
    });
    setBusy(false);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    setSessionToken(result.data.token);
    router.replace('/settings');
  }

  return (
    <div className="mx-auto max-w-md pt-10">
      <Card>
        <CardHeader>
          <CardTitle>Sign in to TraceLab</CardTitle>
          <CardDescription>
            Members sign in with the email and password an admin provisioned for them. API keys keep
            working for machines; this is the human door.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form className="space-y-4" onSubmit={(event) => void submit(event)}>
            <div className="space-y-1.5">
              <label htmlFor="email" className="text-sm font-medium">
                Email
              </label>
              <Input
                id="email"
                type="email"
                autoComplete="username"
                required
                value={email}
                onChange={(event) => setEmail(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="password" className="text-sm font-medium">
                Password
              </label>
              <Input
                id="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="projectSlug" className="text-sm font-medium">
                Project slug <span className="text-muted-foreground">(optional)</span>
              </label>
              <Input
                id="projectSlug"
                placeholder="Leave blank for your organisation's first project"
                value={projectSlug}
                onChange={(event) => setProjectSlug(event.target.value)}
              />
            </div>
            {error ? (
              <p className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">
                {error}
              </p>
            ) : null}
            <Button type="submit" className="w-full" disabled={busy}>
              {busy ? 'Signing in…' : 'Sign in'}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
