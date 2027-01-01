'use client';

/**
 * Members (admin only on the API): provision logins, set roles, remove.
 * A non-admin sees the explanation instead of a form that can only fail —
 * the API still enforces the matrix either way.
 */
import { useCallback, useEffect, useState } from 'react';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { type Member, errorText, sessionCall, useMe } from '@/lib/session';

const ROLES = ['viewer', 'annotator', 'admin'] as const;

export default function MembersPage() {
  const me = useMe();
  const [members, setMembers] = useState<Member[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [role, setRole] = useState<(typeof ROLES)[number]>('viewer');
  const [busy, setBusy] = useState(false);
  const [confirmingRemove, setConfirmingRemove] = useState<string | null>(null);

  const load = useCallback(async () => {
    const result = await sessionCall<{ items: Member[] }>('GET', 'v1/members');
    if (!result.ok) {
      setError(errorText(result.error));
      setMembers([]);
      return;
    }
    setMembers(result.data.items ?? []);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (!me) return null;
  if (me.role !== 'admin') {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Members</CardTitle>
          <CardDescription>
            Provisioning logins is an admin act. Your role ({me.role}) can read the rest of TraceLab
            but cannot change who has access — ask a project admin.
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }

  async function addMember(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const result = await sessionCall<Member>('POST', 'v1/members', {
      email,
      password,
      role,
      ...(displayName.trim() ? { displayName: displayName.trim() } : {}),
    });
    setBusy(false);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    setEmail('');
    setPassword('');
    setDisplayName('');
    setRole('viewer');
    await load();
  }

  async function changeMemberRole(member: Member, nextRole: string) {
    setError(null);
    const result = await sessionCall<Member>('PATCH', `v1/members/${member.id}`, {
      role: nextRole,
    });
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    await load();
  }

  async function removeMember(member: Member) {
    setError(null);
    const result = await sessionCall('DELETE', `v1/members/${member.id}`);
    setConfirmingRemove(null);
    if (!result.ok) {
      setError(errorText(result.error));
      return;
    }
    await load();
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Members</CardTitle>
          <CardDescription>
            People sign in with email + password; machines keep using project API keys. Roles:
            viewer reads, annotator runs and curates, admin administers.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error ? (
            <p className="mb-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">
              {error}
            </p>
          ) : null}
          {members === null ? (
            <p className="text-sm text-muted-foreground">Loading members…</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Email</TableHead>
                  <TableHead>Name</TableHead>
                  <TableHead>Role</TableHead>
                  <TableHead>Last login</TableHead>
                  <TableHead aria-label="Actions" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {members.map((member) => {
                  const isSelf = me.memberId === member.id;
                  return (
                    <TableRow key={member.id}>
                      <TableCell className="font-medium">{member.email}</TableCell>
                      <TableCell>{member.displayName ?? '—'}</TableCell>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          <select
                            className="rounded-md border border-input bg-transparent px-2 py-1 text-sm"
                            value={member.role}
                            disabled={isSelf}
                            onChange={(event) => void changeMemberRole(member, event.target.value)}
                            aria-label={`Role for ${member.email}`}
                          >
                            {ROLES.map((option) => (
                              <option key={option} value={option}>
                                {option}
                              </option>
                            ))}
                          </select>
                          {isSelf ? <Badge variant="muted">you</Badge> : null}
                        </div>
                      </TableCell>
                      <TableCell>{member.lastLoginAt ?? 'never'}</TableCell>
                      <TableCell className="text-right">
                        {confirmingRemove === member.id ? (
                          <span className="flex items-center justify-end gap-2">
                            <Button
                              type="button"
                              variant="destructive"
                              size="sm"
                              onClick={() => void removeMember(member)}
                            >
                              Confirm remove
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => setConfirmingRemove(null)}
                            >
                              Cancel
                            </Button>
                          </span>
                        ) : (
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            disabled={isSelf}
                            onClick={() => setConfirmingRemove(member.id)}
                          >
                            Remove
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Add a member</CardTitle>
          <CardDescription>
            They sign in immediately with this password (minimum 8 characters). Default role is
            viewer — least privilege until a reason to raise it.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={(event) => void addMember(event)}>
            <div className="space-y-1.5">
              <label htmlFor="member-email" className="text-sm font-medium">
                Email
              </label>
              <Input
                id="member-email"
                type="email"
                required
                value={email}
                onChange={(event) => setEmail(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="member-password" className="text-sm font-medium">
                Password
              </label>
              <Input
                id="member-password"
                type="password"
                autoComplete="new-password"
                required
                minLength={8}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="member-name" className="text-sm font-medium">
                Display name <span className="text-muted-foreground">(optional)</span>
              </label>
              <Input
                id="member-name"
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="member-role" className="text-sm font-medium">
                Role
              </label>
              <select
                id="member-role"
                className="w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm"
                value={role}
                onChange={(event) => setRole(event.target.value as (typeof ROLES)[number])}
              >
                {ROLES.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            </div>
            <div className="sm:col-span-2">
              <Button type="submit" disabled={busy}>
                {busy ? 'Adding…' : 'Add member'}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
