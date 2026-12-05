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

// Job ids are UUIDs and pair ids short hex digests; this also keeps the object
// key inside reports/{jobId}/ (no "/", no "..").
const SAFE_ID = /^[A-Za-z0-9_-]{1,128}$/;

function json(body: unknown, status: number) {
  return new NextResponse(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}

export async function GET(
  _req: NextRequest,
  { params }: { params: { jobId: string; pairId: string } }
) {
  const { jobId, pairId } = params;
  if (!SAFE_ID.test(jobId) || !SAFE_ID.test(pairId)) {
    return json({ error: 'Invalid job or pair id' }, 400);
  }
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
