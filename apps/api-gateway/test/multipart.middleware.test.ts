/**
 * multipartUpload middleware: hands the operation to the next handler and
 * removes stored ZIPs (and starter code) that the mutation did not claim.
 */
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import express from 'express';
import { afterEach, expect, test } from 'vitest';

import { multipartUpload } from '../src/storage/multipart.middleware.js';
import { UploadError, type PendingUpload, type ReceivedUpload } from '../src/storage/upload.handler.js';

const OPERATIONS = JSON.stringify({ query: '{ __typename }' });
const STORED = { jobId: 'job-1', objectKey: 'submissions/job-1.zip', sizeBytes: 10 };
const BASE = { objectKey: 'submissions/job-1-base.cpp', sizeBytes: 4 };

const servers: http.Server[] = [];
afterEach(async () => {
  await Promise.all(servers.splice(0).map((s) => new Promise((r) => s.close(r))));
});

async function app(
  outcome: () => Promise<ReceivedUpload>,
  claim: boolean,
  signedIn = true,
): Promise<{ url: string; removed: string[]; seen: () => unknown }> {
  const removed: string[] = [];
  let seenBody: unknown = null;
  const a = express();
  a.post('/graphql', multipartUpload({
    receive: async (req) => { req.resume(); return outcome(); },
    remove: async (key) => { removed.push(key); },
    newJobId: () => 'job-1',
    authenticate: async () => signedIn,
  }), express.json(), (req, res) => {
    seenBody = req.body;
    const upload = (req as any).__codeguardUpload as PendingUpload | undefined;
    if (upload && claim) upload.claimed = true;
    res.json({ ok: true });
  });
  const server = http.createServer(a);
  servers.push(server);
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
  const { port } = server.address() as AddressInfo;
  return { url: `http://127.0.0.1:${port}/graphql`, removed, seen: () => seenBody };
}

const post = (url: string) => fetch(url, { method: 'POST', body: new FormData() });
const settle = () => new Promise((r) => setTimeout(r, 20));

test('passes the operation on as a JSON body and keeps a claimed upload', async () => {
  const h = await app(async () => ({ operations: OPERATIONS, upload: STORED, baseCode: null }), true);
  const res = await post(h.url);

  expect(await res.json()).toEqual({ ok: true });
  expect(h.seen()).toEqual(JSON.parse(OPERATIONS));
  await settle();
  expect(h.removed).toEqual([]);
});

test('removes an upload nobody claimed once the response is sent', async () => {
  const h = await app(async () => ({ operations: OPERATIONS, upload: STORED, baseCode: null }), false);
  await (await post(h.url)).json();
  await settle();
  expect(h.removed).toEqual(['submissions/job-1.zip']);
});

test('rejects a form without operations and removes its upload', async () => {
  const h = await app(async () => ({ operations: null, upload: STORED, baseCode: null }), true);
  const res = await post(h.url);

  expect(res.status).toBe(400);
  const body = (await res.json()) as { errors: Array<{ extensions: { code: string } }> };
  expect(body.errors[0].extensions.code).toBe('BAD_REQUEST');
  await settle();
  expect(h.removed).toEqual(['submissions/job-1.zip']);
});

test('reports upload errors as GraphQL errors with a matching status', async () => {
  const h = await app(async () => { throw new UploadError('FILE_TOO_LARGE', 'too big'); }, true);
  const res = await post(h.url);

  expect(res.status).toBe(413);
  expect(await res.json()).toEqual({
    errors: [{ message: 'too big', extensions: { code: 'FILE_TOO_LARGE' } }],
  });
});

test('leaves JSON requests to the next handler', async () => {
  const h = await app(async () => { throw new Error('must not be called'); }, true);
  const res = await fetch(h.url, {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: OPERATIONS,
  });
  expect(await res.json()).toEqual({ ok: true });
  expect(h.seen()).toEqual(JSON.parse(OPERATIONS));
});

test('hands the starter code to the mutation with the upload', async () => {
  let seen: PendingUpload | undefined;
  const a = express();
  a.post('/graphql', multipartUpload({
    receive: async (req) => { req.resume(); return { operations: OPERATIONS, upload: STORED, baseCode: BASE }; },
    remove: async () => {},
    newJobId: () => 'job-1',
    authenticate: async () => true,
  }), (req, res) => {
    seen = (req as any).__codeguardUpload;
    res.json({ ok: true });
  });
  const server = http.createServer(a);
  servers.push(server);
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
  const { port } = server.address() as AddressInfo;
  await (await post(`http://127.0.0.1:${port}/graphql`)).json();
  expect(seen).toEqual({ ...STORED, baseCode: BASE, claimed: false });
});

test('removes unclaimed starter code with the ZIP', async () => {
  const h = await app(async () => ({ operations: OPERATIONS, upload: STORED, baseCode: BASE }), false);
  await (await post(h.url)).json();
  await settle();
  expect(h.removed.sort()).toEqual(['submissions/job-1-base.cpp', 'submissions/job-1.zip']);
});

test('keeps claimed starter code', async () => {
  const h = await app(async () => ({ operations: OPERATIONS, upload: STORED, baseCode: BASE }), true);
  await (await post(h.url)).json();
  await settle();
  expect(h.removed).toEqual([]);
});

test('removes starter code sent without a ZIP', async () => {
  const h = await app(async () => ({ operations: OPERATIONS, upload: null, baseCode: BASE }), true);
  await (await post(h.url)).json();
  await settle();
  expect(h.removed).toEqual(['submissions/job-1-base.cpp']);
});


test('an upload from someone not signed in is refused before anything is stored', async () => {
  let received = false;
  const h = await app(async () => {
    received = true;
    return { operations: OPERATIONS, upload: STORED, baseCode: null };
  }, true, false);

  const res = await post(h.url);

  expect(res.status).toBe(401);
  expect((await res.json()).errors[0].extensions.code).toBe('UNAUTHENTICATED');
  expect(received).toBe(false);
  expect(h.seen()).toBeNull();
});
