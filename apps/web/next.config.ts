import type { NextConfig } from 'next';

const config: NextConfig = {
  reactStrictMode: true,
  // Emits a self-contained server bundle for the Docker image.
  output: 'standalone',
  poweredByHeader: false,
};

export default config;
