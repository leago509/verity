import { describe, expect, it } from 'vitest';
import { PieceUploader } from './liveRecorder';

const blob = (s: string) => new Blob([s]);
const noWait = () => Promise.resolve();

describe('PieceUploader', () => {
  it('sends pieces in order', async () => {
    const got: number[] = [];
    const up = new PieceUploader(async (i) => { got.push(i); }, undefined, [0], noWait);
    up.add(0, blob('a'));
    up.add(1, blob('b'));
    up.add(2, blob('c'));
    await up.drained();
    expect(got).toEqual([0, 1, 2]);
    expect(up.sent).toBe(3);
    expect(up.waiting).toBe(0);
  });

  it('retries a failed piece before moving on, and keeps the order', async () => {
    const got: number[] = [];
    let failures = 2;
    const up = new PieceUploader(
      async (i) => {
        if (i === 1 && failures-- > 0) throw new Error('offline');
        got.push(i);
      },
      undefined,
      [0],
      noWait,
    );
    up.add(0, blob('a'));
    up.add(1, blob('b'));
    up.add(2, blob('c'));
    await up.drained();
    expect(got).toEqual([0, 1, 2]);
    expect(up.lastError).toBeNull();
  });

  it('drained() resolves at once when nothing is waiting', async () => {
    const up = new PieceUploader(async () => {}, undefined, [0], noWait);
    await expect(up.drained()).resolves.toBeUndefined();
  });

  it('reports the error while retrying', async () => {
    let calls = 0;
    const seen: (string | null)[] = [];
    const up = new PieceUploader(
      async () => {
        calls += 1;
        if (calls === 1) throw new Error('Network error');
      },
      () => seen.push(up.lastError),
      [0],
      noWait,
    );
    up.add(0, blob('a'));
    await up.drained();
    expect(seen).toContain('Network error');
    expect(up.lastError).toBeNull();
  });
});
