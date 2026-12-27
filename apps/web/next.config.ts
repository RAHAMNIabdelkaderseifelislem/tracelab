import type { NextConfig } from 'next';

const config: NextConfig = {
  reactStrictMode: true,
  // `standalone` produces a self-contained bundle for the Docker image.
  // Vercel builds its own output, so leave it off there.
  output: process.env.VERCEL ? undefined : 'standalone',
  poweredByHeader: false,
};

export default config;
