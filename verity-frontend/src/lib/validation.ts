/** Keep in step with MAX_UPLOAD_MB on the backend (default 500). */
export const MAX_FILE_MB = 500;

const ALLOWED_EXTENSIONS = ['.mp3', '.mp4', '.wav'];

/** Returns a message describing the problem, or null if the file is fine to upload. */
export function validateRecording(file: File): string | null {
  const name = file.name.toLowerCase();
  if (!ALLOWED_EXTENSIONS.some((ext) => name.endsWith(ext))) {
    return `${file.name}: unsupported file type. Use MP3, MP4 or WAV.`;
  }
  if (file.size === 0) return `${file.name}: the file is empty.`;
  if (file.size > MAX_FILE_MB * 1024 * 1024) {
    return `${file.name}: larger than ${MAX_FILE_MB} MB.`;
  }
  return null;
}
