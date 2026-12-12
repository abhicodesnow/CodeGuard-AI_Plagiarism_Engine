/**
 * GraphQL context — services injected into every resolver.
 */

import type { IncomingHttpHeaders } from 'node:http';
import type { Request, Response } from 'express';
import type * as Minio from 'minio';
import type { Producer } from 'kafkajs';
import type { Redis } from 'ioredis';

import { getRedisClient } from '../redis/client.js';
import { getMinioClient } from '../storage/minio.client.js';
import { getProducer } from '../kafka/producer.js';
import { sessionToken, userFromToken, type SessionUser } from '../auth/accounts.js';

export interface CodeguardContext {
  redis: Redis;
  minio: Minio.Client;
  kafkaProducer: Producer;
  req?: Request;
  /** Set for HTTP requests: login and logout set the session cookie on it */
  res?: Response;
  /** Who is signed in (from the session cookie), or null */
  user: SessionUser | null;
  sessionToken: string | null;
}

/** For an HTTP request (with its response) or a WebSocket upgrade request. */
export async function buildContext(
  req?: { headers?: IncomingHttpHeaders },
  res?: Response,
): Promise<CodeguardContext> {
  const token = sessionToken(req);
  return {
    redis:         getRedisClient(),
    minio:         getMinioClient(),
    kafkaProducer: await getProducer(),
    req:           req as Request | undefined,
    res,
    user:          await userFromToken(token),
    sessionToken:  token,
  };
}
