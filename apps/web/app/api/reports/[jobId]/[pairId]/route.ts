import { NextRequest, NextResponse } from 'next/server';
import { Client } from 'minio';

// The MinIO SDK needs Node APIs, and reports change while a job runs.
export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const minioClient = new Client({
  endPoint: (process.env.MINIO_ENDPOINT || 'localhost').trim(),
  port: parseInt(process.env.MINIO_PORT || '9000', 10),
  useSSL: process.env.MINIO_USE_SSL === 'true',
  accessKey: process.env.MINIO_ACCESS_KEY || 'codeguard',
  secretKey: process.env.MINIO_SECRET_KEY || 'codeguard-secret-change-in-prod',
});

const REPORTS_BUCKET =
  process.env.MINIO_BUCKET_REPORTS || process.env.MINIO_BUCKET || 'codeguard-reports';

// Asked whether the visitor may see the job: the gateway owns that rule (only
// the uploader, or an admin). From inside Docker it is http://api-gateway:4000.
const GATEWAY_URL =
  process.env.GATEWAY_INTERNAL_URL || process.env.NEXT_PUBLIC_API_URL || 'http://localhost:4000/graphql';

// Job ids are UUIDs and pair ids short hex digests; this also keeps the object
// key inside reports/{jobId}/ (no "/", no "..").
const SAFE_ID = /^[A-Za-z0-9_-]{1,128}$/;

function json(body: unknown, status: number) {
  return new NextResponse(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}

/** 'yes', or why not: the visitor isn't signed in, or the job isn't theirs (or doesn't exist). */
async function access(req: NextRequest, jobId: string): Promise<'yes' | 'signed-out' | 'not-found'> {
  const res = await fetch(GATEWAY_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', cookie: req.headers.get('cookie') ?? '' },
    body: JSON.stringify({
      query: 'query ($id: ID!) { jobStatus(jobId: $id) { jobId } }',
      variables: { id: jobId },
    }),
    cache: 'no-store',
  });
  const body = await res.json();
  if (body?.errors?.some((e: any) => e?.extensions?.code === 'UNAUTHENTICATED')) return 'signed-out';
  return body?.data?.jobStatus ? 'yes' : 'not-found';
}

export async function GET(
  req: NextRequest,
  { params }: { params: { jobId: string; pairId: string } }
) {
  const { jobId, pairId } = params;
  if (!SAFE_ID.test(jobId) || !SAFE_ID.test(pairId)) {
    return json({ error: 'Invalid job or pair id' }, 400);
  }
  let allowed: Awaited<ReturnType<typeof access>>;
  try {
    allowed = await access(req, jobId);
  } catch (error) {
    console.error('Error asking the gateway about job access:', error);
    return json({ error: "Can't check access to this report" }, 502);
  }
  if (allowed === 'signed-out') return json({ error: 'Sign in to see reports' }, 401);
  if (allowed === 'not-found') return json({ error: 'Report not found' }, 404);
  const objectName = `reports/${jobId}/${pairId}.json`;

  try {
    const dataStream = await minioClient.getObject(REPORTS_BUCKET, objectName);

    const chunks: Buffer[] = [];
    for await (const chunk of dataStream) {
      chunks.push(Buffer.from(chunk));
    }

    return new NextResponse(Buffer.concat(chunks).toString('utf-8'), {
      status: 200,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
    });
  } catch (error: any) {
    if (error?.code === 'NoSuchKey' || error?.code === 'NotFound' || error?.code === 'NoSuchBucket') {
      return json({ error: 'Report not found' }, 404);
    }
    console.error('Error fetching report from MinIO:', error);
    return json({ error: 'Internal Server Error' }, 500);
  }
}
