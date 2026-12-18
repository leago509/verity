import { formatDate, formatTime } from './format';
import { MAX_FILE_MB, validateRecording } from './validation';

const file = (name: string, bytes = 10) => new File([new Uint8Array(bytes)], name);

describe('formatTime', () => {
  it('formats minutes and seconds', () => {
    expect(formatTime(0)).toBe('0:00');
    expect(formatTime(65)).toBe('1:05');
    expect(formatTime(599.9)).toBe('9:59');
  });
  it('adds hours past one hour', () => {
    expect(formatTime(3725)).toBe('1:02:05');
  });
  it('never goes negative', () => {
    expect(formatTime(-5)).toBe('0:00');
  });
});

describe('formatDate', () => {
  it('falls back for invalid dates', () => {
    expect(formatDate('not a date')).toBe('—');
  });
  it('formats a real date', () => {
    expect(formatDate('2026-11-16T08:14:00Z')).toMatch(/2026/);
  });
});

describe('validateRecording', () => {
  it('accepts mp3, mp4 and wav in any case', () => {
    expect(validateRecording(file('a.mp3'))).toBeNull();
    expect(validateRecording(file('B.MP4'))).toBeNull();
    expect(validateRecording(file('c.wav'))).toBeNull();
  });
  it('rejects other types, empty files and oversized files', () => {
    expect(validateRecording(file('notes.txt'))).toMatch(/unsupported/);
    expect(validateRecording(file('a.mp3', 0))).toMatch(/empty/);
    const big = { name: 'big.mp3', size: (MAX_FILE_MB + 1) * 1024 * 1024 } as File;
    expect(validateRecording(big)).toMatch(/larger than/);
  });
});
