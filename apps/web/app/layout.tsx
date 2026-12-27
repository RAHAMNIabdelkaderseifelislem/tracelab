import type { Metadata } from 'next';
import Link from 'next/link';
import './globals.css';

export const metadata: Metadata = {
  title: 'TraceLab — Observe. Evaluate. Improve.',
  description: 'Open-source LLM observability, evaluation and continuous reliability platform.',
};

const nav = [
  { href: '/', label: 'Overview' },
  { href: '/traces', label: 'Traces' },
  { href: '/evals', label: 'Evaluations' },
];

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <div className="shell">
          <header className="topbar">
            <Link href="/" className="brand">
              <span className="brand-mark" />
              TraceLab
              <small>Observe. Evaluate. Improve.</small>
            </Link>
            <nav className="nav">
              {nav.map((item) => (
                <Link key={item.href} href={item.href}>
                  {item.label}
                </Link>
              ))}
            </nav>
          </header>
          {children}
          <footer className="footer">
            <span>TraceLab · MIT licensed · self-hostable</span>
            <span className="mono">v0.1.0</span>
          </footer>
        </div>
      </body>
    </html>
  );
}
