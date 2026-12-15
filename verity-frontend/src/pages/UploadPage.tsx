import { useRef, useState, type DragEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api';
import Alert from '../components/Alert';
import Icon from '../components/Icon';
import { usePageTitle } from '../hooks/usePageTitle';
import { validateRecording, MAX_FILE_MB } from '../lib/validation';

export default function UploadPage() {
  usePageTitle('Upload');
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);
  const [title, setTitle] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [progress, setProgress] = useState<number[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);

  function addFiles(list: FileList | File[]) {
    const ok: File[] = [];
    const bad: string[] = [];
    Array.from(list).forEach((f) => {
      const problem = validateRecording(f);
      if (problem) bad.push(problem);
      else ok.push(f);
    });
    setFiles((prev) => [...prev, ...ok]);
    setErrors(bad);
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    if (!uploading) addFiles(e.dataTransfer.files);
  }

  function move(i: number, dir: -1 | 1) {
    setFiles((prev) => {
      const j = i + dir;
      if (j < 0 || j >= prev.length) return prev;
      const next = [...prev];
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    });
  }

  async function submit() {
    if (!title.trim()) return setErrors(['Please give the meeting a title.']);
    if (files.length === 0) return setErrors(['Add at least one recording.']);
    setErrors([]);
    setUploading(true);
    setProgress(files.map(() => 0));
    try {
      let meetingId: string | undefined;
      for (let i = 0; i < files.length; i++) {
        const res = await api.uploadSegment(
          files[i],
          { title: title.trim(), meetingId, index: i, total: files.length },
          (p) => setProgress((prev) => prev.map((v, k) => (k === i ? p : v))),
        );
        meetingId = res.meeting_id; // every later segment joins the same meeting
      }
      navigate(`/meetings/${meetingId}`);
    } catch (e) {
      setErrors([e instanceof Error ? e.message : 'Upload failed.']);
      setUploading(false);
    }
  }

  return (
    <div className="mx-auto max-w-2xl">
      <h1 className="text-3xl font-bold">Upload a recording</h1>
      <p className="mt-1 text-muted">Verity transcribes it, writes the minutes and checks each statement against the transcript.</p>

      <label className="mt-5 block font-semibold">
        Meeting title
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          disabled={uploading}
          className="field mt-1.5 font-normal"
          placeholder="For example, Sprint planning"
        />
      </label>

      <div
        onDragOver={(e) => { e.preventDefault(); if (!uploading) setDragging(true); }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false); }}
        onDrop={onDrop}
        className={`mt-4 flex flex-col items-center rounded-xl border-2 border-dashed px-6 py-5 text-center transition-colors ${dragging ? 'border-primary bg-ok-soft' : 'border-line-strong/60 bg-surface'} ${uploading ? 'opacity-50' : ''}`}
      >
        <Icon name="upload" className="h-8 w-8 text-primary" />
        <p className="mt-1.5 text-lg font-semibold">{dragging ? 'Drop to add the recording' : 'Drag recordings here'}</p>
        <button type="button" disabled={uploading} onClick={() => inputRef.current?.click()} className="btn btn-secondary mt-2">
          Choose files
        </button>
        <p className="mt-2.5 text-muted">MP3, MP4 or WAV, up to {MAX_FILE_MB} MB each. If a meeting was recorded in parts, add them all.</p>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept=".mp3,.mp4,.wav,audio/mpeg,audio/wav,video/mp4"
          hidden
          onChange={(e) => { if (e.target.files) addFiles(e.target.files); e.target.value = ''; }}
        />
      </div>

      {errors.length > 0 && (
        <Alert tone="bad" className="mt-4">
          <ul className="space-y-1">{errors.map((er) => <li key={er}>{er}</li>)}</ul>
        </Alert>
      )}

      {files.length > 0 && (
        <ol className="panel mt-4 divide-y divide-line">
          {files.map((f, i) => {
            const percent = Math.round((progress[i] ?? 0) * 100);
            return (
              <li key={`${f.name}-${i}`} className="px-4 py-3">
                <div className="flex items-center gap-3">
                  <Icon name="file" className="h-5 w-5 text-muted" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-semibold" title={f.name}>{f.name}</p>
                    <p className="text-sm text-muted">
                      {files.length > 1 && `Part ${i + 1}, `}{(f.size / 1024 / 1024).toFixed(1)} MB
                    </p>
                  </div>
                  {uploading ? (
                    <span className="font-semibold tabular-nums">{percent}%</span>
                  ) : (
                    <span className="flex shrink-0">
                      {files.length > 1 && (
                        <>
                          <button type="button" onClick={() => move(i, -1)} disabled={i === 0} className="btn-icon" aria-label={`Move ${f.name} up`}><Icon name="up" className="h-4 w-4" /></button>
                          <button type="button" onClick={() => move(i, 1)} disabled={i === files.length - 1} className="btn-icon" aria-label={`Move ${f.name} down`}><Icon name="down" className="h-4 w-4" /></button>
                        </>
                      )}
                      <button type="button" onClick={() => setFiles(files.filter((_, k) => k !== i))} className="btn-icon hover:text-bad" aria-label={`Remove ${f.name}`}><Icon name="close" className="h-4 w-4" /></button>
                    </span>
                  )}
                </div>
                {uploading && (
                  <div role="progressbar" aria-label={`Uploading ${f.name}`} aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100} className="mt-3 h-1.5 overflow-hidden rounded-full bg-sunken">
                    <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${percent}%` }} />
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}

      <button type="button" onClick={submit} disabled={uploading} className="btn btn-primary mt-4 min-h-12 w-full">
        {uploading ? 'Uploading…' : 'Upload and process'}
      </button>
      {uploading && <p className="mt-3 text-center text-muted">Keep this page open until the upload finishes.</p>}
    </div>
  );
}