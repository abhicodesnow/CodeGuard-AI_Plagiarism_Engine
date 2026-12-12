/**
 * Express middleware for multipart GraphQL requests (file uploads).
 *
 * Apollo 4's expressMiddleware only takes JSON bodies, so this runs first:
 *   1. streams the "file" field (and the optional "baseCode" field, the
 *      starter code) to MinIO (receiveUpload, bounded memory),
 *   2. parses the "operations" field (the GraphQL request),
 *   3. attaches the stored upload to req.__codeguardUpload,
 *   4. rewrites the request as application/json and passes it on to Apollo.
 *
 * Only a signed-in user's upload is stored: anyone else gets 401 before a byte
 * reaches MinIO.
 *
 * The uploadSubmissions mutation claims the stored ZIP and starter code once
 * the job is queued. Uploads nobody claimed (another operation, invalid
 * input, queueing failed, starter code without a ZIP) are removed as soon as
 * the response has been sent.
 */

import type { RequestHandler } from 'express';
import { v4 as uuidv4 } from 'uuid';

import {
  receiveUpload,
  removeStoredUpload,
  UploadError,
  type PendingUpload,
  type ReceivedUpload,
} from './upload.handler.js';
import { sessionToken, userFromToken } from '../auth/accounts.js';

export interface MultipartDeps {
  receive: (req: Parameters<typeof receiveUpload>[0], jobId: string) => Promise<ReceivedUpload>;
  remove: (objectKey: string) => Promise<void>;
  newJobId: () => string;
  /** Whether the request comes from a signed-in user */
  authenticate: (req: Parameters<RequestHandler>[0]) => Promise<boolean>;
}

const defaults: MultipartDeps = {
  receive: (req, jobId) => receiveUpload(req, jobId),
  remove: (objectKey) => removeStoredUpload(objectKey),
  newJobId: () => uuidv4(),
  authenticate: async (req) => (await userFromToken(sessionToken(req))) !== null,
};

export function multipartUpload(deps: Partial<MultipartDeps> = {}): RequestHandler {
  const { receive, remove, newJobId, authenticate } = { ...defaults, ...deps };

  return async (req, res, next) => {
    if (!(req.headers['content-type'] ?? '').includes('multipart/form-data')) {
      next();
      return;
    }
    if (!(await authenticate(req))) {
      // Don't read the body: close the connection once the answer is sent
      res.set('Connection', 'close').status(401).json({
        errors: [{ message: 'Sign in to upload submissions', extensions: { code: 'UNAUTHENTICATED' } }],
      });
      return;
    }

    let received: ReceivedUpload;
    try {
      received = await receive(req, newJobId());
    } catch (err) {
      const e = err instanceof UploadError ? err : new UploadError('PARSE_ERROR', String(err));
      if (e.code === 'CLIENT_ABORTED') {
        console.warn(`[upload] ${e.message}`);
        return;
      }
      console.warn(`[upload] Rejected (${e.code}): ${e.message}`);
      res.status(e.httpStatus).json({
        errors: [{ message: e.message, extensions: { code: e.graphqlCode } }],
      });
      return;
    }

    const { upload, baseCode } = received;
    if (upload) {
      console.log(
        `[upload] ZIP stored | job=${upload.jobId} | key=${upload.objectKey} | size=${upload.sizeBytes}` +
        (baseCode ? ` | starter code=${baseCode.objectKey} (${baseCode.sizeBytes} bytes)` : ''),
      );
      const pending: PendingUpload = { ...upload, baseCode, claimed: false };
      (req as any).__codeguardUpload = pending;
      res.on('close', () => {
        if (pending.claimed) return;
        void remove(pending.objectKey);
        if (baseCode) void remove(baseCode.objectKey);
      });
    } else if (baseCode) {
      res.on('close', () => { void remove(baseCode.objectKey); });   // nothing to compare it with
    }

    let body: unknown = null;
    try {
      body = received.operations ? JSON.parse(received.operations) : null;
    } catch {
      body = null;
    }
    if (!body || typeof body !== 'object') {
      res.status(400).json({
        errors: [{
          message: 'A multipart request needs a JSON "operations" field with the GraphQL request',
          extensions: { code: 'BAD_REQUEST' },
        }],
      });
      return;
    }

    req.body = body;
    req.headers['content-type'] = 'application/json';
    (req as any)._body = true;   // tells express.json() the body is already parsed
    next();
  };
}
