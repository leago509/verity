import type {
  AuthResponse, GoogleMeetStatus, MeetingDetail, MeetingSummary, ProgressEvent, UploadMeta, UploadResult,
} from '../types';

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export interface Api {
  register(name: string, email: string, password: string): Promise<AuthResponse>;
  login(email: string, password: string): Promise<AuthResponse>;
  logout(): Promise<void>;
  listMeetings(): Promise<MeetingSummary[]>;
  getMeeting(id: string): Promise<MeetingDetail>;
  uploadSegment(file: File, meta: UploadMeta, onProgress: (fraction: number) => void): Promise<UploadResult>;
  downloadTranscript(id: string): Promise<void>;
  downloadPdf(id: string): Promise<void>;
  getGoogleMeetStatus(): Promise<GoogleMeetStatus>;
  /** Returns the Google consent URL; the caller sends the browser there. */
  getGoogleMeetConnectUrl(): Promise<string>;
  syncGoogleMeet(): Promise<void>;
  disconnectGoogleMeet(): Promise<void>;
  /** Live recording from the browser (see pages/RecordPage.tsx). */
  startRecording(title: string): Promise<{ meeting_id: string }>;
  /** Pieces are numbered 0, 1, 2 ... Sending the same index again replaces it. */
  uploadRecordingChunk(meetingId: string, index: number, chunk: Blob): Promise<void>;
  finishRecording(meetingId: string): Promise<UploadResult>;
  cancelRecording(meetingId: string): Promise<void>;
  /** Returns an unsubscribe function. */
  subscribeProgress(
    id: string,
    onEvent: (e: ProgressEvent) => void,
    onConnection: (connected: boolean) => void,
  ): () => void;
}
