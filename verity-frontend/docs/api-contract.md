# Verity API contract (frontend <-> backend)

Endpoints come from Table 3.3 of the project report. Request/response shapes marked
**(proposed)** are the frontend's assumptions: agree them with Person A and edit this file.

Auth: every protected call sends `Authorization: Bearer <token>`. A `401` means the session
expired (FR-01) and the frontend returns the user to the login page.
Errors: FastAPI style `{ "detail": "message" }`.

| Method | Path | Body / response (proposed) |
|---|---|---|
| POST | /auth/register | `{name?,email,password}` -> **201** `{token, access_token, token_type, user:{id,user_id,name,email}}`. `name` is optional (defaults to the email prefix). 409 if the email exists |
| POST | /auth/login | `{email,password}` -> same shape as register. 401 on bad credentials. After 5 wrong passwords the account is locked for 15 minutes (**423**, UC-01) |
| POST | /auth/logout | -> 204 (tokens are stateless; the client discards its token) |
| GET | /auth/me | -> `{id,user_id,name,email}` |
| POST | /upload | multipart: `file`, `title`, `segment_index`, `segment_total`, optional `meeting_id` -> **202** `{job_id, meeting_id}`. Part 0 creates the meeting; later parts send its `meeting_id`. Processing starts when all `segment_total` parts have arrived. 415 for unsupported types, 413 over `MAX_UPLOAD_MB` |
| GET | /meetings | -> `MeetingSummary[]` (only the caller's meetings, newest first) |
| GET | /meetings/{id} | -> `MeetingDetail` (see `src/types.ts`): minutes, action_items, claims (+evidence), transcript. `media_url` is always `null` for now. 404 for other people's meetings |
| GET | /meetings/{id}/transcript/download | -> text file, one line per segment: `[mm:ss] Speaker: text` |
| GET | /meetings/{id}/pdf | **501** until PDF export is built |
| WSS | /ws/meetings/{id} | client sends `{type:"auth", token}` first; server streams `ProgressEvent` `{status, segments_total?, message?}` whenever the status changes, then closes on `COMPLETE`/`FAILED`. Close codes: 4401 not authenticated, 4404 not found |

Live recording from the browser (`src/pages/RecordPage.tsx`, `backend/app/recordings.py`), for
meetings the platform cannot record:

| Method | Path | Body / response |
|---|---|---|
| POST | /recordings | `{title?}` -> **201** `{meeting_id}`. The meeting shows as `WAITING_RECORDING` until finished |
| PUT | /recordings/{id}/chunks/{index} | raw bytes of one MediaRecorder piece (WebM/Opus), index 0, 1, 2 ... -> 204. Re-sending an index replaces it. 413 over `MAX_CHUNK_MB` or `MAX_UPLOAD_MB` in total |
| POST | /recordings/{id}/finish | -> **202** `{job_id, meeting_id}`: joins the pieces in order and queues processing. 400 if nothing was recorded, 409 if a piece is missing or it already finished |
| DELETE | /recordings/{id} | -> 204: cancels and deletes the recording |

IDs are numeric in the database and sent to the frontend as strings (`"12"`).

Meeting `status` values reported by the API (internal pipeline names such as `uploading`, `processing`, `done` are mapped in `backend/app/meetings.py`):
`WAITING_RECORDING, DOWNLOADING, PENDING, TRANSCRIBING, GENERATING, VERIFYING, COMPLETE, FAILED`

Claim `classification`: `SUPPORTED | PARTIALLY_SUPPORTED | UNSUPPORTED`.

How the worker fills `MeetingDetail` (stages 7-9, `backend/app/pipeline/`):
- `minutes` comes from the local LLM, written as short one-fact statements. For each statement
  the model also cites the [mm:ss] transcript times it used; the checker compares the statement
  with about 40 seconds of transcript around those times and around the closest search matches.
- `claims` holds every summary sentence, discussion point, decision and action item, in that
  order. Open questions are shown in `minutes` but not checked, so they have no claim entry.
- `claims[].nli_label` is the NLI model's (nli-deberta-v3-base) verdict on the best evidence. `claims[].ragas_score`
  currently holds the best NLI entailment probability (0..1), not a Ragas score: Ragas is not run
  in the pipeline yet. The field name is kept so the frontend does not change.
- Labels: entailment >= 0.7 is SUPPORTED; >= 0.3 is PARTIALLY_SUPPORTED; anything lower, a strong
  contradiction, or no transcript evidence at all is UNSUPPORTED. Thresholds are settings
  (`VERIFY_SUPPORTED_AT`, `VERIFY_PARTIAL_AT`).
- `evidence[].similarity_score` is the cosine similarity between the claim and that segment.
- Action item `owner`, `deadline` and `priority` are `null` unless the transcript states them.

Speakers: `transcript[].speaker` is "Speaker 1", "Speaker 2"... in order of first appearance, or
"Unknown speaker" when no detected voice matches the line. A transcript line is cut where the
speaker changes.

If a claim has no evidence, return `evidence: []`: the UI will say "evidence unavailable" (UC-06).

Google Meet integration (`MeetingSummary.source` is `UPLOAD` or `GOOGLE_MEET`):

| Method | Path | Notes |
|---|---|---|
| GET | /integrations/google-meet/status | -> `GoogleMeetStatus` (see `src/types.ts`) |
| GET | /integrations/google-meet/connect | -> `{url}`: Google consent URL; the browser navigates there |
| GET | /integrations/google-meet/callback | Google redirects here; backend then redirects to `FRONTEND_URL/?google=connected\|denied\|no_refresh_token` |
| POST | /integrations/google-meet/sync | **202**: check for new recordings now |
| DELETE | /integrations/google-meet | disconnect (**204**) |
| POST | /integrations/google-meet/events | Pub/Sub push endpoint (Google only, not the frontend) |

Meetings imported from Meet start as `DOWNLOADING` while the recording is fetched from Drive.
