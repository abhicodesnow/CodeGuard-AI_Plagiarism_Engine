/**
 * MinIO client singleton.
 *
 * Provides a configured MinIO SDK client for object storage operations.
 * Used by the upload handler (streaming ZIPs) and resolvers (reading results).
 */
import * as Minio from 'minio';

/**
 * Size of each part of a streamed (multipart) upload, i.e. how much of an
 * upload the gateway holds in memory at a time. minio-js requires 5 MiB or
 * more. Left to itself it sizes parts for a 5 TiB object (~550 MB each) when
 * the length of a stream is unknown, which is always the case for uploads.
 */
export const MINIO_PART_SIZE =
  Math.max(5, parseInt(process.env.MINIO_PART_SIZE_MB ?? '8', 10) || 8) * 1024 * 1024;

const client = new Minio.Client({
  endPoint: (process.env.MINIO_ENDPOINT || 'localhost').trim(),
  port: parseInt((process.env.MINIO_PORT || '9000').toString().trim(), 10),
  useSSL: (process.env.MINIO_USE_SSL || 'false').trim() === 'true',
  accessKey: (process.env.MINIO_ACCESS_KEY || 'codeguard').trim(),
  secretKey: (process.env.MINIO_SECRET_KEY || 'codeguard-secret-change-in-prod').trim(),
  region: 'us-east-1',
  partSize: MINIO_PART_SIZE,
});

export const minioClient = client;

export function getMinioClient(): Minio.Client {
  return client;
}

export const BUCKET_SUBMISSIONS = (process.env.MINIO_BUCKET_SUBMISSIONS || 'codeguard-submissions').trim();
export const BUCKET_REPORTS = (process.env.MINIO_BUCKET_REPORTS || 'codeguard-reports').trim();