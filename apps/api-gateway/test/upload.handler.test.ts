/**
 * receiveUpload: multipart request → ZIP (and starter code) in object storage.
 *
 * Requests go through a real HTTP server; storage is an in-memory fake that
 * reads the stream it is given, like MinIO's putObject does.
 */
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import type { Readable } from 'node:stream';
import { afterEach, describe, expect, test } from 'vitest';

import {
  baseCodeKey,
  receiveUpload,
  UploadError,
  type ReceivedUpload,
  type UploadStore,
} from '../src/storage/upload.handler.js';
import { getMinioClient, MINIO_PART_SIZE } from '../src/storage/minio.client.js';

const ZIP = readFileSync(fileURLToPath(new URL('./fixtures/test_upload.zip', import.meta.url)));
const KEY = 'submissions/job-1.zip';
const OPERATIONS = JSON.stringify({
  query: 'mutation ($input: UploadSubmissionsInput) { uploadSubmissions(input: $input) { jobId } }',
  variables: { input: { similarityThreshold: 0.7 } },
});

class FakeStore implements UploadStore {
  objects = new Map<string, Buffer>();
  puts = 0;
  removed: string[] = [];
  aborted: string[] = [];
  failPut: Error | null = null;

  async putObject(_bucket: string, key: string, stream: Readable): Promise<unknown> {
    this.puts += 1;
    const chunks: Buffer[] = [];
    for await (const chunk of stream) chunks.push(chunk as Buffer);
    if (this.failPut) throw this.failPut;
    this.objects.set(key, Buffer.concat(chunks));
    return { etag: 'etag' };
  }

  async removeObject(_bucket: string, key: string): Promise<void> {
    this.objects.delete(key);
    this.removed.push(key);
  }

  async removeIncompleteUpload(_bucket: string, key: string): Promise<void> {
    this.aborted.push(key);
  }
}

interface Harness {
  url: string;
  store: FakeStore;
  /** What receiveUpload returned for the last request */
  outcome: () => Promise<ReceivedUpload>;
}

const servers: http.Server[] = [];

afterEach(async () => {
  await Promise.all(servers.splice(0).map((s) => new Promise((r) => s.close(r))));
});

async function harness(maxBytes = 1024 * 1024): Promise<Harness> {
  const store = new FakeStore();
  let outcome: Promise<ReceivedUpload> | null = null;
  const server = http.createServer((req, res) => {
    outcome = receiveUpload(req, 'job-1', { store, maxBytes, bucket: 'bucket' });
    outcome.then(
      (r) => res.end(JSON.stringify(r)),
      (e: UploadError) => {
        if (res.destroyed) return;
        res.statusCode = e.httpStatus;
        res.end(JSON.stringify({ code: e.code, message: e.message }));
      },
    );
  });
  servers.push(server);
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://127.0.0.1:${port}/graphql`,
    store,
    outcome: () => {
      if (!outcome) throw new Error('no request received');
      return outcome;
    },
  };
}

function form(parts: Array<[string, string | Blob, string?]>): FormData {
  const fd = new FormData();
  for (const [name, value, filename] of parts) {
    if (typeof value === 'string') fd.append(name, value);
    else fd.append(name, value, filename);
  }
  return fd;
}

const zipBlob = (bytes: Buffer = ZIP, type = 'application/zip') => new Blob([bytes], { type });

const BOUNDARY = 'xBOUNDARYx';
const FILE_PART_HEAD =
  `--${BOUNDARY}\r\nContent-Disposition: form-data; name="file"; filename="a.zip"\r\n` +
  'Content-Type: application/zip\r\n\r\n';

/** A raw multipart request, opened up to the file's content: the test writes the rest. */
function rawUpload(url: string): http.ClientRequest {
  const req = http.request(url, {
    method: 'POST',
    headers: { 'content-type': `multipart/form-data; boundary=${BOUNDARY}` },
  });
  req.on('error', () => { /* some tests hang up on purpose */ });
  req.write(FILE_PART_HEAD);
  return req;
}

const pause = (ms = 50) => new Promise((r) => setTimeout(r, ms));

describe('receiveUpload', () => {
  test('streams a ZIP to storage and returns the GraphQL operations', async () => {
    const h = await harness();
    const res = await fetch(h.url, {
      method: 'POST',
      body: form([['operations', OPERATIONS], ['file', zipBlob(), 'subs.zip']]),
    });

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      operations: OPERATIONS,
      upload: { jobId: 'job-1', objectKey: KEY, sizeBytes: ZIP.length },
      baseCode: null,
    });
    expect(h.store.objects.get(KEY)?.equals(ZIP)).toBe(true);
  });

  test('accepts the operations field after the file', async () => {
    const h = await harness();
    await fetch(h.url, {
      method: 'POST',
      body: form([['file', zipBlob(), 'subs.zip'], ['operations', OPERATIONS]]),
    });
    const { operations, upload } = await h.outcome();
    expect(operations).toBe(OPERATIONS);
    expect(upload?.sizeBytes).toBe(ZIP.length);
  });

  test('a form without a file stores nothing', async () => {
    const h = await harness();
    await fetch(h.url, { method: 'POST', body: form([['operations', OPERATIONS]]) });
    expect(await h.outcome()).toEqual({ operations: OPERATIONS, upload: null, baseCode: null });
    expect(h.store.puts).toBe(0);
  });

  test('a file that is not a ZIP is rejected before anything is stored', async () => {
    const h = await harness();
    const res = await fetch(h.url, {
      method: 'POST',
      body: form([
        ['operations', OPERATIONS],
        ['file', zipBlob(Buffer.from('#!/bin/sh\necho not a zip\n'), 'application/octet-stream'), 'x.zip'],
      ]),
    });

    expect(res.status).toBe(415);
    expect(((await res.json()) as { code: string }).code).toBe('INVALID_FILE_TYPE');
    expect(h.store.puts).toBe(0);
  });

  test('a non-ZIP content type is rejected', async () => {
    const h = await harness();
    const res = await fetch(h.url, {
      method: 'POST',
      body: form([['file', zipBlob(ZIP, 'text/plain'), 'x.txt']]),
    });
    expect(res.status).toBe(415);
    expect(h.store.puts).toBe(0);
  });

  test('an upload that goes over the limit while stored is rejected and removed', async () => {
    const h = await harness(4 * 1024);
    const req = rawUpload(h.url);
    req.write(Buffer.concat([ZIP.subarray(0, 4), Buffer.alloc(2 * 1024, 7)]));
    await pause();                                     // storing has started
    req.write(Buffer.alloc(8 * 1024, 7));              // now over the 4 KB limit
    req.end(`\r\n--${BOUNDARY}--\r\n`);

    await expect(h.outcome()).rejects.toMatchObject({ code: 'FILE_TOO_LARGE' });
    expect(h.store.puts).toBe(1);
    expect(h.store.removed).toEqual([KEY]);
    expect(h.store.aborted).toEqual([KEY]);
    expect(h.store.objects.has(KEY)).toBe(false);
  });

  test('an over-limit upload is answered with 413', async () => {
    const h = await harness(4 * 1024);
    const big = Buffer.concat([ZIP.subarray(0, 4), Buffer.alloc(64 * 1024, 7)]);
    const res = await fetch(h.url, {
      method: 'POST',
      body: form([['operations', OPERATIONS], ['file', zipBlob(big), 'big.zip']]),
    });

    expect(res.status).toBe(413);
    expect(((await res.json()) as { code: string }).code).toBe('FILE_TOO_LARGE');
    expect(h.store.objects.has(KEY)).toBe(false);
  });

  test('a storage failure is reported and cleaned up', async () => {
    const h = await harness();
    h.store.failPut = new Error('disk full');
    const res = await fetch(h.url, {
      method: 'POST',
      body: form([['operations', OPERATIONS], ['file', zipBlob(), 'subs.zip']]),
    });

    expect(res.status).toBe(500);
    expect(await res.json()).toEqual({
      code: 'STORAGE_ERROR', message: 'MinIO upload failed: disk full',
    });
    expect(h.store.removed).toEqual([KEY]);
  });

  test('a client that disconnects mid-upload leaves nothing behind', async () => {
    const h = await harness();
    const req = rawUpload(h.url);
    req.write(Buffer.concat([ZIP.subarray(0, 4), Buffer.alloc(32 * 1024, 1)]));
    await pause();                                     // storing has started
    req.destroy();

    await expect(h.outcome()).rejects.toMatchObject({ code: 'CLIENT_ABORTED' });
    expect(h.store.puts).toBe(1);
    expect(h.store.removed).toEqual([KEY]);
    expect(h.store.objects.has(KEY)).toBe(false);
  });

  test('a request that is not multipart is a parse error', async () => {
    const h = await harness();
    const res = await fetch(h.url, {
      method: 'POST',
      headers: { 'content-type': 'multipart/form-data' },     // no boundary
      body: 'x',
    });
    expect(res.status).toBe(400);
    expect(((await res.json()) as { code: string }).code).toBe('PARSE_ERROR');
  });
});

const STARTER = Buffer.from('#include <cstdio>\nint read_table(FILE* in);\n');
const sourceBlob = (bytes: Buffer = STARTER) => new Blob([bytes], { type: 'text/x-c++src' });

describe('receiveUpload with starter code ("baseCode")', () => {
  test('a starter code ZIP is stored next to the upload', async () => {
    const h = await harness();
    await fetch(h.url, {
      method: 'POST',
      body: form([
        ['operations', OPERATIONS],
        ['file', zipBlob(), 'class.zip'],
        ['baseCode', zipBlob(), 'starter.zip'],
      ]),
    });

    expect(await h.outcome()).toEqual({
      operations: OPERATIONS,
      upload: { jobId: 'job-1', objectKey: KEY, sizeBytes: ZIP.length },
      baseCode: { objectKey: 'submissions/job-1-base.zip', sizeBytes: ZIP.length },
    });
    expect(h.store.objects.get('submissions/job-1-base.zip')?.equals(ZIP)).toBe(true);
  });

  test('one source file can be the starter code, before or after the ZIP', async () => {
    const h = await harness();
    await fetch(h.url, {
      method: 'POST',
      body: form([
        ['operations', OPERATIONS],
        ['baseCode', sourceBlob(), 'Table.CPP'],
        ['file', zipBlob(), 'class.zip'],
      ]),
    });

    const { upload, baseCode } = await h.outcome();
    expect(upload?.objectKey).toBe(KEY);
    expect(baseCode).toEqual({ objectKey: 'submissions/job-1-base.cpp', sizeBytes: STARTER.length });
    expect(h.store.objects.get('submissions/job-1-base.cpp')?.equals(STARTER)).toBe(true);
  });

  test('starter code that is not a ZIP or a source file is rejected, and nothing is kept', async () => {
    const h = await harness();
    const res = await fetch(h.url, {
      method: 'POST',
      body: form([
        ['operations', OPERATIONS],
        ['file', zipBlob(), 'class.zip'],
        ['baseCode', sourceBlob(Buffer.from('notes')), 'starter.txt'],
      ]),
    });

    expect(res.status).toBe(415);
    expect(((await res.json()) as { message: string }).message).toMatch(
      /starter code must be a ZIP or one source file \(.*\.py\)/,
    );
    expect(h.store.objects.size).toBe(0);
  });

  test('a starter code ".zip" that is not a ZIP is rejected', async () => {
    const h = await harness();
    const res = await fetch(h.url, {
      method: 'POST',
      body: form([
        ['operations', OPERATIONS],
        ['file', zipBlob(), 'class.zip'],
        ['baseCode', sourceBlob(), 'starter.zip'],
      ]),
    });

    expect(res.status).toBe(415);
    expect(((await res.json()) as { message: string }).message).toBe(
      'The starter code ZIP is not a ZIP archive',
    );
    expect(h.store.objects.size).toBe(0);
  });

  test('an empty starter code file is rejected', async () => {
    const h = await harness();
    const res = await fetch(h.url, {
      method: 'POST',
      body: form([
        ['operations', OPERATIONS],
        ['file', zipBlob(), 'class.zip'],
        ['baseCode', sourceBlob(Buffer.alloc(0)), 'starter.cpp'],
      ]),
    });

    expect(res.status).toBe(415);
    expect(h.store.objects.size).toBe(0);
  });

  test('a second file of the same field is ignored', async () => {
    const h = await harness();
    await fetch(h.url, {
      method: 'POST',
      body: form([
        ['operations', OPERATIONS],
        ['file', zipBlob(), 'class.zip'],
        ['file', zipBlob(Buffer.from('PK\x03\x04 second')), 'other.zip'],
      ]),
    });
    const { upload } = await h.outcome();
    expect(upload?.sizeBytes).toBe(ZIP.length);
    expect(h.store.puts).toBe(1);
  });
});

test('baseCodeKey keeps the extension the hash worker reads the starter code by', () => {
  expect(baseCodeKey('j', 'starter.zip')).toBe('submissions/j-base.zip');
  expect(baseCodeKey('j', 'lab/Table.HPP')).toBe('submissions/j-base.hpp');
  expect(baseCodeKey('j', 'main.c')).toBe('submissions/j-base.c');
  expect(baseCodeKey('j', 'lab4/Inventory.PY')).toBe('submissions/j-base.py');
  expect(baseCodeKey('j', 'starter.tar.gz')).toBeNull();
  expect(baseCodeKey('j', 'Makefile')).toBeNull();
  expect(baseCodeKey('j', undefined)).toBeNull();
});

test('the MinIO client uploads streams in fixed, small parts', () => {
  // Without an explicit partSize, minio-js buffers ~550 MB per part for streams
  const client = getMinioClient() as unknown as { partSize: number; overRidePartSize: boolean };
  expect(MINIO_PART_SIZE).toBe(8 * 1024 * 1024);
  expect(client.partSize).toBe(MINIO_PART_SIZE);
  expect(client.overRidePartSize).toBe(true);
});
