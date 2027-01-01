import type { Metadata } from 'next';
import Link from 'next/link';
import type * as React from 'react';

import webPackage from '../package.json';

import './globals.css';

export const metadata: Metadata = {
  title: 'TraceLab',
  description: 'Open-source LLM observability, evaluation and continuous reliability platform',
};

const NAV = [
  { href: '/', label: 'Overview' },
  { href: '/traces', label: 'Traces' },
  { href: '/runs', label: 'Runs' },
  { href: '/runs/compare', label: 'Compare' },
  { href: '/annotate', label: 'Annotate' },
  { href: '/evaluate', label: 'Evaluate' },
  { href: '/settings', label: 'Settings' },
];

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-dvh bg-background text-foreground">
        <header className="sticky top-0 z-10 border-b border-border bg-background/85 backdrop-blur">
          <div className="mx-auto flex h-14 max-w-6xl items-center gap-6 px-4">
            <Link href="/" className="flex items-center gap-2 font-semibold tracking-tight">
              <span className="inline-block size-2.5 rounded-full bg-primary" aria-hidden />
              TraceLab
            </Link>
            <nav className="flex items-center gap-1 text-sm">
              {NAV.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  className="rounded-md px-2.5 py-1.5 text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground"
                >
                  {item.label}
                </Link>
              ))}
            </nav>
            <span className="ml-auto font-mono text-xs text-muted-foreground">
              v{webPackage.version}
            </span>
          </div>
        </header>
        <main className="mx-auto max-w-6xl px-4 py-6">{children}</main>
        <footer className="mx-auto max-w-6xl px-4 py-8 text-xs text-muted-foreground">
          TraceLab · traces, spans and scores over the Python API
        </footer>
      </body>
    </html>
  );
}
