/**
 * Streaming ZIP upload to MinIO, in bounded memory.
 *
 *   HTTP multipart request
 *     → busboy (parses the form as it arrives)
 *       → "file" field stream
 *         → first 4 bytes checked: must be a ZIP ("PK\x03\x04")
 *           → PassThrough → MinIO putObject (S3 multipart upload)
 *             → codeguard-submissions/submissions/{jobId}.zip
 *
 * Memory stays flat whatever the upload size: putObject is given no size, so
 * it cuts the stream into parts of the client's partSize (8 MiB by default,
 * see minio.client.ts) and uploads them one by one; backpressure slows the
 * client down while a part is in flight. Without a fixed partSize, minio-js
 * picks parts big enough for a 5 TiB object and buffers ~550 MB of RAM.
 *
 * Failure handling: the object is removed whenever the upload does not
 * complete cleanly (over the size limit, not a ZIP, client went away, form
 * malformed). On those paths the stream feeding putObject is ended, never
 * destroyed: minio-js does not listen for errors on its source stream, and
 * putObject would wait forever.
 */

import Busboy from 'busboy';
import type { IncomingMessage } from 'http';
import { PassThrough, type Readable } from 'stream';
import { getMinioClient, BUCKET_SUBMISSIONS } from './minio.client.js';

export const DEFAULT_MAX_UPLOAD_BYTES =
  parseInt(process.env.API_MAX_UPLOAD_SIZE_MB ?? '500', 10) * 1024 * 1024;

/** Every ZIP that contains a file starts with a local file header: "PK\x03\x04". */
const ZIP_MAGIC = Buffer.from([0x50, 0x4b, 0x03, 0x04]);

/** Upper bound for the "operations" JSON field (the GraphQL request). */
const MAX_FIELD_BYTES = 64 * 1024;

export type UploadErrorCode =
  | 'FILE_TOO_LARGE'
  | 'INVALID_FILE_TYPE'
  | 'PARSE_ERROR'
  | 'STORAGE_ERROR'
  | 'CLIENT_ABORTED';

export class UploadError extends Error {
  constructor(
    public readonly code: UploadErrorCode,
    message: string,
  ) {
    super(message);
    this.name = 'UploadError';
  }

  /** HTTP status for the error response. */
  get httpStatus(): number {
    switch (this.code) {
      case 'FILE_TOO_LARGE':    return 413;
      case 'INVALID_FILE_TYPE': return 415;
      case 'PARSE_ERROR':       return 400;
      default:                  return 500;
    }
  }

  /** GraphQL error code (extensions.code) for the error response. */
  get graphqlCode(): string {
    switch (this.code) {
      case 'FILE_TOO_LARGE':    return 'FILE_TOO_LARGE';
      case 'INVALID_FILE_TYPE': return 'BAD_USER_INPUT';
      case 'PARSE_ERROR':       return 'BAD_REQUEST';
      default:                  return 'INTERNAL_SERVER_ERROR';
    }
  }
}

export interface StoredUpload {
  jobId: string;
  /** MinIO key: submissions/{jobId}.zip */
  objectKey: string;
  /** Bytes received and stored */
  sizeBytes: number;
}

/** A stored upload waiting for the mutation to take it (see index.ts). */
export interface PendingUpload extends StoredUpload {
  /** Set by uploadSubmissions once the job is queued; otherwise the ZIP is removed */
  claimed: boolean;
}

export interface ReceivedUpload {
  /** The raw "operations" form field (GraphQL request JSON), if sent */
  operations: string | null;
  /** The stored ZIP, or null if the form had no "file" field */
  upload: StoredUpload | null;
}

/** The storage calls receiveUpload needs (the MinIO client in production). */
export interface UploadStore {
  putObject(
    bucket: string,
    key: string,
    stream: Readable,
    size?: number,
    metaData?: Record<string, string>,
  ): Promise<unknown>;
  removeObject(bucket: string, key: string): Promise<void>;
  removeIncompleteUpload(bucket: string, key: string): Promise<void>;
}

export interface ReceiveOptions {
  maxBytes?: number;
  store?: UploadStore;
  bucket?: string;
}

/**
 * Parse a multipart GraphQL request, streaming its "file" field to MinIO.
 *
 * Resolves once the whole request was read and the object is stored.
 * Rejects with an UploadError otherwise; nothing is left in MinIO then.
 */
export function receiveUpload(
  req: IncomingMessage,
  jobId: string,
  options: ReceiveOptions = {},
): Promise<ReceivedUpload> {
  const maxBytes  = options.maxBytes ?? DEFAULT_MAX_UPLOAD_BYTES;
  const store     = options.store ?? (getMinioClient() as unknown as UploadStore);
  const bucket    = options.bucket ?? BUCKET_SUBMISSIONS;
  const objectKey = `submissions/${jobId}.zip`;

  return new Promise<ReceivedUpload>((resolve, reject) => {
    let operations: string | null = null;
    let error: UploadError | null = null;
    let sizeBytes = 0;
    let fileSeen = false;
    let source: Readable | null = null;      // busboy's stream for the "file" field
    let sink: PassThrough | null = null;     // what putObject reads
    let stored: Promise<unknown> | null = null;
    let settled = false;

    /** Record the first error and let putObject finish with what it has. */
    const fail = (err: UploadError) => {
      error ??= err;
      if (source && sink) {
        source.unpipe(sink);
        source.resume();                     // keep draining so busboy can finish
      }
      sink?.end();
    };

    const finish = async () => {
      if (settled) return;
      settled = true;
      if (stored) {
        try {
          await stored;
        } catch (err) {
          error ??= new UploadError(
            'STORAGE_ERROR', `MinIO upload failed: ${(err as Error).message}`,
          );
        }
      }
      if (error) {
        if (stored) await removeStoredUpload(objectKey, store, bucket);
        reject(error);
        return;
      }
      resolve({
        operations,
        upload: fileSeen && stored ? { jobId, objectKey, sizeBytes } : null,
      });
    };

    let bb: Busboy.Busboy;
    try {
      bb = Busboy({
        headers: req.headers,
        limits: { files: 1, fileSize: maxBytes, fields: 20, fieldSize: MAX_FIELD_BYTES },
      });
    } catch (err) {
      reject(new UploadError('PARSE_ERROR', `Invalid multipart request: ${(err as Error).message}`));
      return;
    }

    bb.on('field', (name, value, info) => {
      if (name !== 'operations') return;
      if (info.valueTruncated) {
        fail(new UploadError('PARSE_ERROR', `The "operations" field is larger than ${MAX_FIELD_BYTES} bytes`));
        return;
      }
      operations = value;
    });

    bb.on('file', (name, file, info) => {
      if (name !== 'file' || fileSeen) {
        file.resume();                       // not ours: discard
        return;
      }
      fileSeen = true;
      source = file;
      file.on('data', (chunk: Buffer) => { sizeBytes += chunk.length; });
      file.on('limit', () => fail(new UploadError(
        'FILE_TOO_LARGE', `Upload exceeds the ${Math.round(maxBytes / 1024 / 1024)} MB limit`,
      )));

      if (info.mimeType && !/zip|octet-stream/i.test(info.mimeType)) {
        fail(new UploadError('INVALID_FILE_TYPE', `Expected a ZIP file, got ${info.mimeType}`));
        file.resume();
        return;
      }

      // Hold the first bytes back until the ZIP signature can be checked, so
      // that nothing which isn't a ZIP is ever written to storage.
      const head: Buffer[] = [];
      let headBytes = 0;
      const start = () => {
        file.off('data', onHead);
        file.off('end', start);
        const first = Buffer.concat(head);
        if (error) {                          // e.g. a field error came first
          file.resume();
          return;
        }
        if (first.length < ZIP_MAGIC.length || !first.subarray(0, 4).equals(ZIP_MAGIC)) {
          fail(new UploadError('INVALID_FILE_TYPE', 'The uploaded file is not a ZIP archive'));
          file.resume();
          return;
        }
        sink = new PassThrough();
        sink.on('error', () => { /* reported through putObject */ });
        sink.write(first);
        file.pipe(sink);
        stored = store.putObject(bucket, objectKey, sink, undefined, {
          'Content-Type': 'application/zip',
        });
        stored.catch(() => { /* handled in finish() */ });
      };
      const onHead = (chunk: Buffer) => {
        head.push(chunk);
        headBytes += chunk.length;
        if (headBytes >= ZIP_MAGIC.length) start();
      };
      file.on('data', onHead);
      file.on('end', start);
    });

    bb.on('error', (err: Error) => {
      fail(new UploadError('PARSE_ERROR', `Malformed multipart request: ${err.message}`));
      void finish();
    });

    bb.on('close', () => { void finish(); });

    // The client went away before sending the whole request: busboy will
    // never finish, so wrap up from here.
    req.on('close', () => {
      if (!req.complete && !settled) {
        fail(new UploadError('CLIENT_ABORTED', 'The client closed the connection during the upload'));
        void finish();
      }
    });

    req.pipe(bb);
  });
}

/** Remove a stored upload and any unfinished multipart upload of it (best effort). */
export async function removeStoredUpload(
  objectKey: string,
  store: UploadStore = getMinioClient() as unknown as UploadStore,
  bucket: string = BUCKET_SUBMISSIONS,
): Promise<void> {
  const results = await Promise.allSettled([
    store.removeObject(bucket, objectKey),
    store.removeIncompleteUpload(bucket, objectKey),
  ]);
  const failed = results.find((r) => r.status === 'rejected');
  if (failed) {
    console.warn(`[upload] Could not remove ${objectKey}: ${(failed as PromiseRejectedResult).reason}`);
  } else {
    console.log(`[upload] Removed unclaimed upload ${objectKey}`);
  }
}
