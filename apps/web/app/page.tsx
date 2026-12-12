"use client";

import { useState, useRef } from "react";
import { useRouter } from "next/navigation";

// What the hash-worker reads from the ZIP (services/hash-worker/ast_engine.py)
const SOURCE_EXTENSIONS = [".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".py"];
// Starter code: a ZIP or one source file (apps/api-gateway/src/storage/upload.handler.ts)
const STARTER_ACCEPT = [".zip", ...SOURCE_EXTENSIONS].join(",");

export default function Home() {
  const [isUploading, setIsUploading] = useState(false);
  const [starterFile, setStarterFile] = useState<File | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const starterInputRef = useRef<HTMLInputElement>(null);
  const router = useRouter();

  const clearStarter = () => {
    setStarterFile(null);
    if (starterInputRef.current) {
      starterInputRef.current.value = "";
    }
  };

  const uploadFile = async (file: File) => {
    setIsUploading(true);
    const formData = new FormData();

    // 1. Attach the GraphQL mutation expected by Busboy ('operations' field)
    formData.append(
      "operations",
      JSON.stringify({
        query: `
          mutation UploadSubmissions($input: UploadSubmissionsInput) {
            uploadSubmissions(input: $input) {
              jobId
              status
              progress
              message
            }
          }
        `,
        // No similarityThreshold: the hash-worker's default is calibrated
        // (services/hash-worker/calibration)
        variables: {
          input: {
            label: file.name,
          },
        },
      })
    );

    // 2. Attach the ZIP archive ('file' field) and the starter code ('baseCode')
    formData.append("file", file);
    if (starterFile) {
      formData.append("baseCode", starterFile);
    }

    const uploadUrl =
      process.env.NEXT_PUBLIC_UPLOAD_URL || "http://localhost:4000/graphql";

    try {
      const res = await fetch(uploadUrl, {
        method: "POST",
        body: formData,
        credentials: "include",   // the session cookie
      });

      if (res.status === 401) {   // the session ended: sign in again
        router.push("/login?next=/");
        return;
      }
      const result = await res.json();

      // GraphQL returns HTTP 200 even on errors, so check result.errors first
      if (result.errors && result.errors.length > 0) {
        console.error("GraphQL upload error:", result.errors);
        alert(`Upload error: ${result.errors[0].message}`);
        return;
      }

      const jobId = result?.data?.uploadSubmissions?.jobId;

      if (res.ok && jobId) {
        router.push(`/jobs/${jobId}`);
      } else {
        console.error("Unexpected upload response:", result);
        alert("Upload succeeded, but no Job ID was returned. Check console.");
      }
    } catch (error) {
      console.error("Upload error:", error);
      alert("Network error. Is the API Gateway running?");
    } finally {
      setIsUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const handleFileChange = async (
    event: React.ChangeEvent<HTMLInputElement>
  ) => {
    const file = event.target.files?.[0];
    if (!file) return;
    await uploadFile(file);
  };

  const handleDrop = async (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    if (isUploading) return;
    const file = event.dataTransfer.files?.[0];
    if (!file) return;
    await uploadFile(file);
  };

  const handleDragOver = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
  };

  return (
    <main className="min-h-screen bg-black text-zinc-100 flex flex-col justify-center items-center px-6 py-12">
      <div className="max-w-4xl w-full space-y-10">
        {/* Header Section */}
        <div className="space-y-3">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 text-xs font-mono uppercase tracking-wider">
            CodeGuard-AI Forensics
          </div>
          <h1 className="text-4xl md:text-5xl font-bold tracking-tight text-white">
            Structural Plagiarism Engine
          </h1>
          <p className="text-zinc-400 text-base md:text-lg max-w-2xl">
            Every student&apos;s submission is compared with every other by AST
            fingerprints, with the starter code and common boilerplate left out.
            An LLM then reviews each suspicious pair on its own, the most similar
            first; any it doesn&apos;t reach are marked for human review.
          </p>
        </div>

        {/* Main Grid: Upload Zone + what the scan does */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
          {/* Upload Dropzone */}
          <div
            onClick={() => !isUploading && fileInputRef.current?.click()}
            onDrop={handleDrop}
            onDragOver={handleDragOver}
            className={`md:col-span-2 rounded-2xl border border-zinc-800 bg-zinc-950/80 p-10 flex flex-col items-center justify-center text-center transition-all cursor-pointer hover:border-emerald-500/50 hover:bg-zinc-900/40 ${
              isUploading ? "opacity-60 pointer-events-none" : ""
            }`}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".zip"
              onChange={handleFileChange}
              className="hidden"
              data-testid="submissions-input"
            />

            <div className="w-12 h-12 rounded-xl bg-emerald-500/10 border border-emerald-500/30 flex items-center justify-center mb-4 text-emerald-400">
              <svg
                xmlns="http://www.w3.org/2000/svg"
                className="w-6 h-6"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
                strokeWidth={2}
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  d="M9 13h6m-3-3v6m5 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
                />
              </svg>
            </div>

            <h2 className="text-lg font-semibold text-white mb-1">
              {isUploading ? "Transmitting..." : "Initialize Scan"}
            </h2>
            <p className="text-xs text-zinc-500 max-w-xs">
              Drop the ZIP of the class&apos;s submissions here, or click to
              choose it. The scan starts as soon as it is uploaded.
            </p>
          </div>

          {/* Right column: what the scan does with the upload */}
          <div className="flex flex-col gap-6 justify-between">
            <div className="rounded-2xl border border-zinc-800 bg-zinc-950/80 p-6 flex flex-col justify-center">
              <span className="text-xs text-zinc-500 font-medium mb-2">
                What to upload
              </span>
              <span className="text-2xl font-bold text-white tracking-tight">
                A .zip of C/C++ or Python
              </span>
              <span className="text-xs text-zinc-500 mt-2">
                One folder or .zip per student; a file on its own is one
                student too. {SOURCE_EXTENSIONS.join(" ")} files are compared;
                anything else is skipped.
              </span>
            </div>

            <div
              className="rounded-2xl border border-zinc-800 bg-zinc-950/80 p-6 flex flex-col justify-center"
              data-testid="starter-card"
            >
              <span className="text-xs text-zinc-500 font-medium mb-2">
                Starter code (optional)
              </span>
              <input
                ref={starterInputRef}
                type="file"
                accept={STARTER_ACCEPT}
                onChange={(e) => setStarterFile(e.target.files?.[0] ?? null)}
                className="hidden"
                data-testid="starter-input"
              />
              {starterFile ? (
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className="font-mono text-sm text-emerald-400 truncate"
                    title={starterFile.name}
                    data-testid="starter-name"
                  >
                    {starterFile.name}
                  </span>
                  <button
                    type="button"
                    onClick={clearStarter}
                    disabled={isUploading}
                    className="shrink-0 text-xs text-zinc-400 hover:text-white underline"
                  >
                    remove
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => starterInputRef.current?.click()}
                  disabled={isUploading}
                  className="self-start rounded-lg border border-zinc-700 px-3 py-1.5 text-sm text-zinc-200 hover:border-emerald-500/50 hover:text-white transition-colors"
                >
                  Choose starter code
                </button>
              )}
              <span className="text-xs text-zinc-500 mt-2">
                The code handed out with the assignment, as a .zip or one
                source file. Students sharing it is not flagged. Choose it
                before the submissions.
              </span>
            </div>
          </div>
        </div>
      </div>
    </main>
  );
}