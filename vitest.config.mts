import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

const src = (path: string): string => fileURLToPath(new URL(path, import.meta.url));

export default defineConfig({
  resolve: {
    // Tests exercise source, not build output, so `npm test` works on a clean
    // checkout without a prior `npm run build`.
    alias: {
      '@tracelab/core': src('./packages/core/src/index.ts'),
      '@tracelab/evaluators': src('./packages/evaluators/src/index.ts'),
      '@tracelab/sdk': src('./packages/sdk/src/index.ts'),
    },
  },
  test: {
    include: ['packages/*/test/**/*.test.ts', 'apps/*/test/**/*.test.ts'],
    environment: 'node',
    reporters: 'default',
    coverage: {
      provider: 'v8',
      reporter: ['text', 'lcov'],
      include: ['packages/*/src/**/*.ts', 'apps/api/src/**/*.ts'],
      exclude: ['**/dist/**', '**/*.test.ts'],
    },
  },
});
