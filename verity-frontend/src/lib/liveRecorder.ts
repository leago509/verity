// Records a meeting while it happens, for meetings whose platform cannot save a recording.
//
// The meeting runs in another browser tab (Google Meet, Zoom web, Teams web ...). We capture
// that tab's sound (everyone else) with getDisplayMedia, the user's microphone (themselves)
// with getUserMedia, mix both into one track with the Web Audio API and record it with
// MediaRecorder. Every few seconds the recorder hands over a piece, which is uploaded right
// away, so closing the tab or losing the network costs at most the last few seconds.
//
// Tab audio capture works in Chrome and Edge (and other Chromium browsers). Firefox and
// Safari cannot capture another tab's sound, so supported() returns false there.

export const MIME_TYPE = 'audio/webm;codecs=opus';
export const PIECE_MS = 15_000;
const BITRATE = 32_000; // speech at 32 kbit/s: about 14 MB per hour

export function supported(): boolean {
  return (
    typeof navigator !== 'undefined' &&
    !!navigator.mediaDevices?.getDisplayMedia &&
    typeof MediaRecorder !== 'undefined' &&
    MediaRecorder.isTypeSupported(MIME_TYPE)
  );
}

// ---------------------------------------------------------------------------
// Upload queue: sends pieces in order, retries failures with a growing pause.
// ---------------------------------------------------------------------------

export type SendPiece = (index: number, piece: Blob) => Promise<void>;

export class PieceUploader {
  private queue: { index: number; piece: Blob }[] = [];
  private running = false;
  private idle: (() => void)[] = [];
  sent = 0;
  /** Last error, shown while retrying; cleared after the next success. */
  lastError: string | null = null;

  constructor(
    private send: SendPiece,
    private onChange: () => void = () => {},
    private retryDelays = [1000, 2000, 5000, 10000, 20000],
    private wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms)),
  ) {}

  get waiting(): number {
    return this.queue.length;
  }

  add(index: number, piece: Blob) {
    this.queue.push({ index, piece });
    this.onChange();
    void this.run();
  }

  /** Resolves once every piece added so far has been sent. */
  drained(): Promise<void> {
    if (!this.running && this.queue.length === 0) return Promise.resolve();
    return new Promise((r) => this.idle.push(r));
  }

  private async run() {
    if (this.running) return;
    this.running = true;
    let attempt = 0;
    while (this.queue.length > 0) {
      const { index, piece } = this.queue[0];
      try {
        await this.send(index, piece);
        this.queue.shift();
        this.sent += 1;
        this.lastError = null;
        attempt = 0;
      } catch (e) {
        this.lastError = e instanceof Error ? e.message : 'Upload failed';
        const pause = this.retryDelays[Math.min(attempt, this.retryDelays.length - 1)];
        attempt += 1;
        this.onChange();
        await this.wait(pause); // keep trying: the piece stays first in line
      }
      this.onChange();
    }
    this.running = false;
    this.idle.splice(0).forEach((r) => r());
  }
}

// ---------------------------------------------------------------------------
// Capture
// ---------------------------------------------------------------------------

export class NoTabAudioError extends Error {
  constructor() {
    super('No sound was shared. Pick the meeting tab and turn on "Share tab audio", then try again.');
  }
}

export interface Capture {
  recorder: MediaRecorder;
  /** 0..1 loudness of each source, for the level meters. */
  levels: () => { tab: number; mic: number | null };
  micError: string | null;
  /** Fires when the user ends sharing from the browser's own "Stop sharing" bar. */
  onShareEnded: (fn: () => void) => void;
  stop: () => void;
}

function meter(ctx: AudioContext, node: AudioNode) {
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 512;
  node.connect(analyser);
  const buf = new Uint8Array(analyser.fftSize);
  return () => {
    analyser.getByteTimeDomainData(buf);
    let sum = 0;
    for (const v of buf) sum += ((v - 128) / 128) ** 2;
    return Math.min(1, Math.sqrt(sum / buf.length) * 4);
  };
}

export async function startCapture(withMic: boolean): Promise<Capture> {
  // Chrome only shares audio together with video; the video track is simply not recorded.
  const display = await navigator.mediaDevices.getDisplayMedia({
    video: true,
    audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    // Hints for Chromium's picker; other browsers ignore them.
    ...({ preferCurrentTab: false, selfBrowserSurface: 'exclude', systemAudio: 'include' } as object),
  } as DisplayMediaStreamOptions);
  if (display.getAudioTracks().length === 0) {
    display.getTracks().forEach((t) => t.stop());
    throw new NoTabAudioError();
  }

  let mic: MediaStream | null = null;
  let micError: string | null = null;
  if (withMic) {
    try {
      mic = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch {
      micError = 'Microphone not available, so only the meeting tab is recorded. Your own voice is missing unless the tab plays it.';
    }
  }

  const ctx = new AudioContext();
  const mix = ctx.createMediaStreamDestination();
  const tabSource = ctx.createMediaStreamSource(new MediaStream(display.getAudioTracks()));
  tabSource.connect(mix);
  const tabLevel = meter(ctx, tabSource);
  let micLevel: (() => number) | null = null;
  if (mic) {
    const micSource = ctx.createMediaStreamSource(mic);
    micSource.connect(mix);
    micLevel = meter(ctx, micSource);
  }

  const recorder = new MediaRecorder(mix.stream, { mimeType: MIME_TYPE, audioBitsPerSecond: BITRATE });
  const endedHandlers: (() => void)[] = [];
  display.getAudioTracks()[0].addEventListener('ended', () => endedHandlers.forEach((f) => f()));

  return {
    recorder,
    micError,
    levels: () => ({ tab: tabLevel(), mic: micLevel ? micLevel() : null }),
    onShareEnded: (fn) => endedHandlers.push(fn),
    stop: () => {
      display.getTracks().forEach((t) => t.stop());
      mic?.getTracks().forEach((t) => t.stop());
      void ctx.close();
    },
  };
}
