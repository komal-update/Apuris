import type { Schemas } from "@apuris/api-client";

/**
 * POST a file straight to object storage with a presigned policy, reporting progress.
 * Uses XMLHttpRequest because fetch has no upload progress events.
 */
export function uploadToStorage(
  presigned: Schemas["PresignResponse"],
  file: File,
  onProgress: (fraction: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    for (const [key, value] of Object.entries(presigned.fields)) form.append(key, value);
    form.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", presigned.url);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new Error(`Storage rejected the upload (HTTP ${xhr.status}).`));
    xhr.onerror = () => reject(new Error("The upload was interrupted. Check your connection."));
    xhr.send(form);
  });
}
