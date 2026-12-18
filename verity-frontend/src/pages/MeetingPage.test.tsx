import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { api } from '../api';
import { mockApi } from '../api/mock';
import MeetingPage from './MeetingPage';

const open = () =>
  render(
    <MemoryRouter initialEntries={['/meetings/m1']}>
      <Routes><Route path="/meetings/:id" element={<MeetingPage />} /></Routes>
    </MemoryRouter>,
  );

beforeEach(() => {
  window.matchMedia = vi.fn().mockReturnValue({ matches: true }) as unknown as typeof window.matchMedia;
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  Element.prototype.scrollTo = vi.fn() as unknown as typeof Element.prototype.scrollTo;
});
afterEach(() => vi.restoreAllMocks());

it('opens the claims tab filtered, and highlights evidence in the transcript (FR-07)', async () => {
  vi.spyOn(api, 'getMeeting').mockResolvedValue(await mockApi.getMeeting('m1'));
  open();
  fireEvent.click(await screen.findByRole('button', { name: '2 supported' }));
  expect(screen.getByText('The team agreed to launch on March 28.')).toBeInTheDocument();
  expect(screen.queryByText('The team decided to hire two more testers.')).not.toBeInTheDocument();
  fireEvent.click(screen.getAllByRole('button', { name: /Show evidence at 0:32/ })[0]);
  expect(document.getElementById('seg-s3')).toHaveClass('bg-ok-soft');
});

it('still shows the transcript when a completed meeting has no minutes', async () => {
  const full = await mockApi.getMeeting('m1');
  vi.spyOn(api, 'getMeeting').mockResolvedValue({ ...full, minutes: null, claims: [], action_items: [] });
  open();
  expect(await screen.findByText('No minutes for this meeting')).toBeInTheDocument();
  expect(screen.getByText(/Welcome everyone/)).toBeInTheDocument();
});

it('says why a transcript has no speakers', async () => {
  const full = await mockApi.getMeeting('m1');
  vi.spyOn(api, 'getMeeting').mockResolvedValue({ ...full, speaker_notice: 'Speaker detection did not work for this recording.' });
  open();
  expect(await screen.findByRole('alert')).toHaveTextContent('Speaker detection did not work');
});
