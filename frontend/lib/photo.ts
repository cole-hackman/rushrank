import { API_BASE } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";

const MAX_SIDE = 1600;
// The server's limit. Past it the server hangs up, which a browser can only
// report as a lost connection.
const MAX_UPLOAD_BYTES = 8 * 1024 * 1024;
// A photo over a venue's signal, to a server that may be waking up.
const UPLOAD_TIMEOUT_MS = 60000;

/** Width and height scaled to fit inside MAX_SIDE, never enlarged. */
export function fitWithin(width: number, height: number, max = MAX_SIDE) {
  const scale = Math.min(1, max / Math.max(width, height));
  return { width: Math.round(width * scale), height: Math.round(height * scale) };
}

/**
 * A phone photo is often over 8 MB and the server refuses that. Make it smaller
 * here, upright. If this browser cannot read the file, send it as it is and let
 * the server say what is wrong with it.
 */
export async function shrinkPhoto(file: File): Promise<Blob> {
  try {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    const { width, height } = fitWithin(bitmap.width, bitmap.height);
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) return file;
    ctx.fillStyle = "#fff"; // see-through areas would turn black in a JPEG
    ctx.fillRect(0, 0, width, height);
    ctx.drawImage(bitmap, 0, 0, width, height);
    bitmap.close();
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
    return blob ?? file;
  } catch {
    return file;
  }
}

/** What to tell someone whose photo was not saved. */
export function photoError(status: number, detail: unknown): string {
  if (typeof detail === "string" && detail && status < 500) return detail;
  if (status === 401) return "Your session has expired. Please sign in again.";
  return "The photo could not be stored. Try again.";
}

/** Add or replace a PNM's photo. Resolves to its new address once it is saved. */
export async function uploadPnmPhoto(pnmId: string, file: File): Promise<string> {
  const form = new FormData();
  form.append("file", await shrinkPhoto(file), "photo.jpg");
  const token = await getAccessToken();
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/pnms/${pnmId}/upload-photo`, {
      method: "POST",
      body: form,
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      signal: AbortSignal.timeout(UPLOAD_TIMEOUT_MS),
    });
  } catch {
    throw new Error("The photo did not reach the server. Check your connection and try again.");
  }
  const body = await res.json().catch(() => null);
  if (!res.ok || !body?.photo_url) throw new Error(photoError(res.status, body?.detail));
  return body.photo_url;
}

/**
 * Public sign-up with a photo, in one request because a visitor has no account.
 * Resolves once he is signed up; `photoSaved` is false when only the photo failed.
 */
export async function signUpWithPhoto(chapterId: string, details: object, file: File): Promise<{ photoSaved: boolean }> {
  const form = new FormData();
  form.append("data", JSON.stringify(details)); // before the file: the server may stop reading there
  const photo = await shrinkPhoto(file);
  if (photo.size <= MAX_UPLOAD_BYTES) form.append("file", photo, "photo.jpg");
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/public/chapters/${chapterId}/intake-with-photo`, {
      method: "POST",
      body: form,
      signal: AbortSignal.timeout(UPLOAD_TIMEOUT_MS),
    });
  } catch {
    throw new Error("This did not reach the server. Check your connection and try again.");
  }
  const body = await res.json().catch(() => null);
  if (!res.ok || !body?.id) {
    if (res.status === 429) throw new Error("Too many sign-ups at once. Wait a minute and try again.");
    throw new Error(
      typeof body?.detail === "string" && res.status < 500 ? body.detail : "Your sign-up could not be saved. Try again."
    );
  }
  return { photoSaved: body.photo_saved === true };
}
