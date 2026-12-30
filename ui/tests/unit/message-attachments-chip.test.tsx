/** A message's attachment chips: one stays as it is, several fold into one chip with their count. */
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MessageAttachmentsChip } from '@src/components/conversation/MessageAttachmentsChip';

const chip = (name: string) => <span key={name}>{name}</span>;

describe('MessageAttachmentsChip', () => {
  afterEach(cleanup);

  it('shows a single attachment as it is', () => {
    render(<MessageAttachmentsChip chips={[chip('Logs')]} />);
    expect(screen.getByText('Logs')).toBeTruthy();
    expect(screen.queryByTestId('message-attachments-chip')).toBeNull();
  });

  it('folds several into one chip with the count, and opens the strip', () => {
    render(<MessageAttachmentsChip chips={[chip('Diagnosis'), chip('Session'), chip('Logs')]} />);
    const counter = screen.getByTestId('message-attachments-chip');
    expect(counter.textContent).toBe('3');
    expect(screen.queryByTestId('message-attachments-strip')).toBeNull();
    fireEvent.click(counter);
    expect(screen.getByTestId('message-attachments-strip').textContent).toBe('DiagnosisSessionLogs');
  });
});
