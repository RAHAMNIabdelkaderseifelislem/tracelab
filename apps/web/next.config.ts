import type { NextConfig } from 'next';

const config: NextConfig = {
  reactStrictMode: true,
  // `standalone` produces a self-contained bundle for the Docker image.
  // Vercel builds its own output, so leave it off there.
  output: process.env.VERCEL ? undefined : 'standalone',
  poweredByHeader: false,
  // Baseline security headers (SECURITY_MODEL §3.4). `frame-ancestors`
  // alone is a complete clickjacking defence and cannot break hydration;
  // a script-src policy needs nonce plumbing through middleware and is
  // tracked as post-RC work in docs/security/gaps.md.
  async headers() {
    return [
      {
        source: '/(.*)',
        headers: [
          { key: 'X-Content-Type-Options', value: 'nosniff' },
          { key: 'Referrer-Policy', value: 'no-referrer' },
          { key: 'Content-Security-Policy', value: "frame-ancestors 'none'" },
        ],
      },
    ];
  },
};

export default config;
