/**
 * Process entry point.
 *
 * Configuration is read from the environment only — never from argv, so
 * secrets do not leak into shell history or process listings.
 */
import { buildServer } from './server.js';
import { MemoryStore, type Store } from './store.js';

async function main(): Promise<void> {
  const port = Number.parseInt(process.env.PORT ?? '8787', 10);
  const host = process.env.HOST ?? '0.0.0.0';
  const apiKey = process.env.TRACELAB_API_KEY;
  const storeKind = process.env.TRACELAB_STORE ?? 'memory';

  let store: Store;
  if (storeKind === 'postgres') {
    if (!process.env.DATABASE_URL) {
      console.error('[tracelab] TRACELAB_STORE=postgres requires DATABASE_URL');
      process.exit(1);
    }
    const { PostgresStore } = await import('./store-postgres.js');
    store = new PostgresStore({ connectionString: process.env.DATABASE_URL });
  } else {
    store = new MemoryStore();
  }

  const app = buildServer({
    store,
    apiKey,
    logger: process.env.NODE_ENV !== 'test',
    corsOrigin: process.env.TRACELAB_CORS_ORIGIN ?? '*',
  });

  if (!apiKey) {
    console.warn(
      '[tracelab] TRACELAB_API_KEY is not set — the API is running in open development mode. Do not expose this to a network.',
    );
  }

  const shutdown = async (signal: string): Promise<void> => {
    console.log(`[tracelab] ${signal} received, closing`);
    await app.close();
    process.exit(0);
  };
  process.on('SIGTERM', () => void shutdown('SIGTERM'));
  process.on('SIGINT', () => void shutdown('SIGINT'));

  await app.listen({ port, host });
  console.log(`[tracelab] api listening on http://${host}:${port} (store=${store.kind})`);
}

main().catch((error: unknown) => {
  console.error('[tracelab] failed to start:', error instanceof Error ? error.message : error);
  process.exit(1);
});
