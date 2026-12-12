// @vitest-environment node
import { beforeEach, expect, test, vi } from 'vitest';
import { NextRequest } from 'next/server';

const storage = vi.hoisted(() => ({ objects: new Map<string, string>(), asked: [] as string[] }));
vi.mock('minio', () => ({
  Client: class {
    async getObject(_bucket: string, key: string) {
      storage.asked.push(key);
      const body = storage.objects.get(key);
      if (body === undefined) throw Object.assign(new Error('missing'), { code: 'NoSuchKey' });
      return (async function* () { yield Buffer.from(body); })();
    }
  },
}));

import { GET } from './route';

const REPORT = JSON.stringify({ pairId: 'p1', verdict: 'LIKELY_PLAGIARISM' });

function gatewaySays(body: unknown) {
  global.fetch = vi.fn().mockResolvedValue({ json: async () => body });
}

const get = (cookie?: string) =>
  GET(new NextRequest('http://localhost:3000/api/reports/job-1/p1', {
    headers: cookie ? { cookie } : {},
  }), { params: { jobId: 'job-1', pairId: 'p1' } });

beforeEach(() => {
  storage.objects.clear();
  storage.asked.length = 0;
  storage.objects.set('reports/job-1/p1.json', REPORT);
});

test("the owner's session cookie is passed to the gateway, and the report served", async () => {
  gatewaySays({ data: { jobStatus: { jobId: 'job-1' } } });

  const res = await get('codeguard_session=tok');

  expect(res.status).toBe(200);
  expect(await res.text()).toBe(REPORT);
  const [, request] = (global.fetch as any).mock.calls[0];
  expect(request.headers.cookie).toBe('codeguard_session=tok');
  expect(JSON.parse(request.body).variables).toEqual({ id: 'job-1' });
});

test('signed out: 401, and storage is never read', async () => {
  gatewaySays({ errors: [{ message: 'Sign in', extensions: { code: 'UNAUTHENTICATED' } }], data: null });

  const res = await get();

  expect(res.status).toBe(401);
  expect(storage.asked).toEqual([]);
});

test("someone else's job: 404, like a job that doesn't exist", async () => {
  gatewaySays({ data: { jobStatus: null } });

  const res = await get('codeguard_session=other');

  expect(res.status).toBe(404);
  expect(storage.asked).toEqual([]);
});

test('gateway unreachable: 502, nothing served', async () => {
  global.fetch = vi.fn().mockRejectedValue(new Error('ECONNREFUSED'));

  const res = await get('codeguard_session=tok');

  expect(res.status).toBe(502);
  expect(storage.asked).toEqual([]);
});
