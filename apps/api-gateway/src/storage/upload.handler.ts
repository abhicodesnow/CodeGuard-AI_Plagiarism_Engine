/**
 * Streaming uploads to MinIO, in bounded memory.
 *
 *   HTTP multipart request
 *     → busboy (parses the form as it arrives)
 *       → "file" field: the class's ZIP
 *         → first 4 bytes checked: must be a ZIP ("PK\x03\x04")
 *           → PassThrough → MinIO putObject (S3 multipart upload)
 *             → codeguard-submissions/submissions/{jobId}.zip
 *       → "baseCode" field (optional): the starter code the instructor handed
 *         out, a ZIP or one source file (C/C++ or Python), the same way
 *             → codeguard-submissions/submissions/{jobId}-base{.zip|.cpp|...}
 *
 * Memory stays flat whatever the upload size: putObject is given no size, so
 * it cuts the stream into parts of the client's partSize (8 MiB by default,
 * see minio.client.ts) and uploads them one by one; backpressure slows the
 * client down while a part is in flight. Without a fixed partSize, minio-js
 * picks parts big enough for a 5 TiB object and buffers ~550 MB of RAM.
 *
 * Failure handling: the objects are removed whenever the upload does not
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

/** Starter code other than a ZIP: one source file, as the hash worker reads them
 * (services/hash-worker/ast_engine.py LANGUAGE_OF_EXTENSION). */
export const SOURCE_EXTENSIONS = ['.cpp', '.cc', '.cxx', '.c', '.h', '.hpp', '.py'] as const;

/** The form's file fields: the class's ZIP and, optionally, the starter code. */
type FileField = 'file' | 'baseCode';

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

export interface StoredFile {
  /** MinIO key in the submissions bucket */
  objectKey: string;
  /** Bytes received and stored */
  sizeBytes: number;
}

export interface StoredUpload extends StoredFile {
  jobId: string;
  /** submissions/{jobId}.zip */
  objectKey: string;
}

/** A stored upload waiting for the mutation to take it (see index.ts). */
export interface PendingUpload extends StoredUpload {
  /** The starter code sent with it, if any: submissions/{jobId}-base{ext} */
  baseCode: StoredFile | null;
  /** Set by uploadSubmissions once the job is queued; otherwise both are removed */
  claimed: boolean;
}

export interface ReceivedUpload {
  /** The raw "operations" form field (GraphQL request JSON), if sent */
  operations: string | null;
  /** The stored ZIP, or null if the form had no "file" field */
  upload: StoredUpload | null;
  /** The stored starter code, or null if the form had no "baseCode" field */
  baseCode: StoredFile | null;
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

/** The object key of the starter code, or null if *filename* is not a ZIP or a source file. */
export function baseCodeKey(jobId: string, filename: string | undefined): string | null {
  const match = /\.[^./\\]+$/.exec(filename ?? '');
  const ext = match ? match[0].toLowerCase() : '';
  if (ext === '.zip' || (SOURCE_EXTENSIONS as readonly string[]).includes(ext)) {
    return `submissions/${jobId}-base${ext}`;
  }
  return null;
}

interface FileUpload {
  objectKey: string;
  sizeBytes: number;
  source: Readable | null;                   // busboy's stream for the field
  sink: PassThrough | null;                  // what putObject reads
  stored: Promise<unknown> | null;
}

/**
 * Parse a multipart GraphQL request, streaming its "file" field (and its
 * "baseCode" field, if any) to MinIO.
 *
 * Resolves once the whole request was read and the objects are stored.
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

  return new Promise<ReceivedUpload>((resolve, reject) => {
    let operations: string | null = null;
    let error: UploadError | null = null;
    const files = new Map<FileField, FileUpload>();   // the first of each field
    let settled = false;

    /** Record the first error and let putObject finish with what it has. */
    const fail = (err: UploadError) => {
      error ??= err;
      for (const f of files.values()) {
        if (f.source && f.sink) {
          f.source.unpipe(f.sink);
          f.source.resume();                 // keep draining so busboy can finish
        }
        f.sink?.end();
      }
    };

    const finish = async () => {
      if (settled) return;
      settled = true;
      const stored = [...files.values()].filter((f) => f.stored);
      for (const f of stored) {
        try {
          await f.stored;
        } catch (err) {
          error ??= new UploadError(
            'STORAGE_ERROR', `MinIO upload failed: ${(err as Error).message}`,
          );
        }
      }
      if (error) {
        await Promise.all(stored.map((f) => removeStoredUpload(f.objectKey, store, bucket)));
        reject(error);
        return;
      }
      const result = (field: FileField): StoredFile | null => {
        const f = files.get(field);
        return f?.stored ? { objectKey: f.objectKey, sizeBytes: f.sizeBytes } : null;
      };
      const zip = result('file');
      resolve({
        operations,
        upload: zip ? { jobId, ...zip } : null,
        baseCode: result('baseCode'),
      });
    };

    let bb: Busboy.Busboy;
    try {
      bb = Busboy({
        headers: req.headers,
        limits: { files: 2, fileSize: maxBytes, fields: 20, fieldSize: MAX_FIELD_BYTES },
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
      const field: FileField | null =
        name === 'file' ? 'file' : name === 'baseCode' ? 'baseCode' : null;
      if (!field || files.has(field)) {
        file.resume();                       // not ours: discard
        return;
      }

      let objectKey: string;
      let mustBeZip: boolean;
      if (field === 'file') {
        objectKey = `submissions/${jobId}.zip`;
        mustBeZip = true;
      } else {
        const key = baseCodeKey(jobId, info.filename);
        if (!key) {
          files.set(field, { objectKey: '', sizeBytes: 0, source: null, sink: null, stored: null });
          fail(new UploadError(
            'INVALID_FILE_TYPE',
            `The starter code must be a ZIP or one source file (${SOURCE_EXTENSIONS.join(', ')})`,
          ));
          file.resume();
          return;
        }
        objectKey = key;
        mustBeZip = key.endsWith('.zip');
      }

      const upload: FileUpload = { objectKey, sizeBytes: 0, source: file, sink: null, stored: null };
      files.set(field, upload);
      file.on('data', (chunk: Buffer) => { upload.sizeBytes += chunk.length; });
      file.on('limit', () => fail(new UploadError(
        'FILE_TOO_LARGE', `Upload exceeds the ${Math.round(maxBytes / 1024 / 1024)} MB limit`,
      )));

      if (field === 'file' && info.mimeType && !/zip|octet-stream/i.test(info.mimeType)) {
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
        if (mustBeZip && (first.length < ZIP_MAGIC.length || !first.subarray(0, 4).equals(ZIP_MAGIC))) {
          fail(new UploadError(
            'INVALID_FILE_TYPE',
            field === 'file'
              ? 'The uploaded file is not a ZIP archive'
              : 'The starter code ZIP is not a ZIP archive',
          ));
          file.resume();
          return;
        }
        if (first.length === 0) {
          fail(new UploadError('INVALID_FILE_TYPE', 'The starter code file is empty'));
          file.resume();
          return;
        }
        const sink = new PassThrough();
        upload.sink = sink;
        sink.on('error', () => { /* reported through putObject */ });
        sink.write(first);
        file.pipe(sink);
        upload.stored = store.putObject(bucket, objectKey, sink, undefined, {
          'Content-Type': mustBeZip ? 'application/zip' : 'text/plain',
        });
        upload.stored.catch(() => { /* handled in finish() */ });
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
