/**
 * Codeguard API Gateway Bootstrap
 *
 * Architecture:
 * - Express handles HTTP (upload mutation via multipart, health check)
 * - Apollo Server handles GraphQL (mutations + queries)
 * - graphql-ws handles WebSocket (subscriptions)
 * - Both share the same port: HTTP on /graphql, WS upgrade on /graphql
 *
 * Multipart upload strategy:
 * Apollo 4's expressMiddleware expects JSON bodies. For multipart file uploads,
 * we run a custom Express middleware BEFORE Apollo that:
 *   1. Detects multipart/form-data requests
 *   2. Streams the "file" field to MinIO in bounded memory (upload.handler.ts)
 *   3. Extracts the GraphQL "operations" JSON field
 *   4. Attaches the upload result + parsed body to req
 *   5. Replaces Content-Type with application/json so Apollo processes it normally
 */

import express from 'express';
import http from 'http';
import { ApolloServer } from '@apollo/server';
import { expressMiddleware } from '@apollo/server/express4';
import { ApolloServerPluginDrainHttpServer } from '@apollo/server/plugin/drainHttpServer';
import { WebSocketServer } from 'ws';
import { useServer } from 'graphql-ws/lib/use/ws';
import { makeExecutableSchema } from '@graphql-tools/schema';
import cors from 'cors';

import { typeDefs } from './graphql/schema.js';
import { resolvers } from './graphql/resolvers/index.js';
import { buildContext, type CodeguardContext } from './graphql/context.js';
import { getRedisClient } from './redis/client.js';
import { getProducer, disconnectProducer } from './kafka/producer.js';
import { startRedisSubscriber, stopRedisSubscriber } from './redis/subscriber.js';
import { getMinioClient, BUCKET_SUBMISSIONS } from './storage/minio.client.js';
import { multipartUpload } from './storage/multipart.middleware.js';
import { sessionToken, userFromToken } from './auth/accounts.js';

const PORT = parseInt(process.env.PORT ?? '4000', 10);

async function bootstrap() {
  // ── 1. Warm up dependencies ───────────────────────────────────────────────
  const redis = getRedisClient();
  await redis.ping();
  console.log('[boot] Redis connected');

  await getProducer();
  console.log('[boot] Kafka producer connected');

  await startRedisSubscriber();
  console.log('[boot] Redis subscriber started');

  // Ensure MinIO bucket exists
  const minio = getMinioClient();
  const bucketExists = await minio.bucketExists(BUCKET_SUBMISSIONS);
  if (!bucketExists) {
    await minio.makeBucket(BUCKET_SUBMISSIONS);
    console.log(`[boot] Created MinIO bucket: ${BUCKET_SUBMISSIONS}`);
  }
  console.log('[boot] MinIO connected');

  // ── 2. Build executable schema ────────────────────────────────────────────
  const schema = makeExecutableSchema({ typeDefs, resolvers });

  // ── 3. Express app ────────────────────────────────────────────────────────
  const app = express();
  const httpServer = http.createServer(app);

  // ── 4. WebSocket server for GraphQL Subscriptions ─────────────────────────
  const wsServer = new WebSocketServer({
    server: httpServer,
    path: '/graphql',
  });

  const serverCleanup = useServer(
    {
      schema,
      // The browser sends the session cookie with the upgrade request
      context: async (ctx) => buildContext(ctx.extra.request),
      onConnect: async (ctx) => {
        if (!(await userFromToken(sessionToken(ctx.extra.request)))) return false;   // 4403 Forbidden
        console.log('[ws] Client connected');
        return true;
      },
      onDisconnect: () => {
        console.log('[ws] Client disconnected');
      },
    },
    wsServer as any,
  );

  // ── 5. Apollo Server ──────────────────────────────────────────────────────
  const apolloServer = new ApolloServer<CodeguardContext>({
    schema,
    plugins: [
      ApolloServerPluginDrainHttpServer({ httpServer }),
      {
        async serverWillStart() {
          return {
            async drainServer() {
              await serverCleanup.dispose();
            },
          };
        },
      },
    ],
    introspection: process.env.NODE_ENV !== 'production',
    formatError: (formattedError) => {
      console.error('[apollo] GraphQL error:', formattedError);
      return formattedError;
    },
  });

  await apolloServer.start();
  console.log('[boot] Apollo Server started');

  // ── 6. Express middleware stack ────────────────────────────────────────────

  const corsOptions = cors<cors.CorsRequest>({
    origin: process.env.CORS_ORIGIN ?? 'http://localhost:3000',
    credentials: true,
  });

  // Health check (before GraphQL middleware)
  app.get('/health', (_req, res) => {
    res.json({
      status: 'ok',
      uptime: process.uptime(),
      timestamp: new Date().toISOString(),
    });
  });

  // ── Multipart upload middleware ─────────────────────────────────────────
  // Streams the ZIP to MinIO and hands the GraphQL operation on to Apollo
  // (see storage/multipart.middleware.ts).
  app.post('/graphql', corsOptions, multipartUpload());

  // Apollo expressMiddleware for JSON requests
  app.use(
    '/graphql',
    corsOptions,
    express.json(),
    expressMiddleware(apolloServer, {
      context: async ({ req, res }) => buildContext(req, res),
    }),
  );

  // ── 7. Start listening ────────────────────────────────────────────────────
  await new Promise<void>((resolve) => httpServer.listen(PORT, resolve));
  console.log(`[boot] Codeguard API Gateway ready at http://localhost:${PORT}/graphql`);
  console.log(`[boot] WebSocket ready at ws://localhost:${PORT}/graphql`);

  // ── 8. Graceful shutdown ──────────────────────────────────────────────────
  const shutdown = async (signal: string) => {
    console.log(`\n[shutdown] ${signal} received — draining...`);
    await apolloServer.stop();
    await disconnectProducer();
    stopRedisSubscriber();
    redis.disconnect();
    process.exit(0);
  };

  process.on('SIGTERM', () => shutdown('SIGTERM'));
  process.on('SIGINT',  () => shutdown('SIGINT'));
}

bootstrap().catch((err) => {
  console.error('[boot] Fatal error during startup:', err);
  process.exit(1);
});
