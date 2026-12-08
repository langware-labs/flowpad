/**
 * The assistant's questions in a Remote control conversation: their options are buttons, a click
 * answers with the option, and the owner's next line decides which one reads as picked.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  RemoteControlOptions,
  remoteControlQuestionsOf,
} from '@src/components/remote-control/RemoteControlOptions';

afterEach(cleanup);

const BOT = 'Flowpad Assistant';
const question = (id: string, options: string[]) => ({
  id,
  text: 'Which tests?',
  sender_name: BOT,
  metadata: { rc: { kind: 'question', options, message_id: 'q' } },
});
const mine = (id: string, text: string) => ({ id, text, sender_name: 'Shlomo', metadata: null });
const bot = (id: string, text: string) => ({ id, text, sender_name: BOT, metadata: { rc: { kind: 'text' } } });

describe('remote control questions', () => {
  it("a question is answered by the owner's next line, when that line is one of its options", () => {
    const questions = remoteControlQuestionsOf([
      bot('m1', 'You are connected.'),
      mine('m2', 'Run the tests'),
      question('m3', ['Unit', 'All']),
      mine('m4', ' All '),
      bot('m5', 'Running all tests…'),
    ]);
    expect([...questions.keys()]).toEqual(['m3']);
    expect(questions.get('m3')).toEqual({ options: ['Unit', 'All'], picked: 'All' });
  });

  it('an unanswered question has nothing picked; the assistant\'s own lines do not answer it', () => {
    const questions = remoteControlQuestionsOf([question('m1', ['Unit', 'All']), bot('m2', 'All')]);
    expect(questions.get('m1')?.picked).toBeNull();
  });

  it('a typed answer that is not an option closes the question with nothing picked', () => {
    const questions = remoteControlQuestionsOf([question('m1', ['Unit', 'All']), mine('m2', 'neither'), mine('m3', 'All')]);
    expect(questions.get('m1')?.picked).toBeNull();
  });

  it('a line with no options, or no rc side, is not a question', () => {
    expect(remoteControlQuestionsOf([question('m1', []), mine('m2', 'hi')]).size).toBe(0);
  });
});

describe('RemoteControlOptions', () => {
  it('draws each option as a button; a click answers with it', () => {
    const onPick = vi.fn();
    render(<RemoteControlOptions question={{ options: ['Unit', 'All'], picked: null }} onPick={onPick} />);
    const buttons = screen.getAllByTestId('remote-control-option');
    expect(buttons.map((b) => b.textContent)).toEqual(['Unit', 'All']);
    fireEvent.click(buttons[1]);
    expect(onPick).toHaveBeenCalledWith('All');
  });

  it('once answered the picked option is filled and none can be pressed', () => {
    const onPick = vi.fn();
    render(<RemoteControlOptions question={{ options: ['Unit', 'All'], picked: 'All' }} onPick={onPick} />);
    const [unit, all] = screen.getAllByTestId<HTMLButtonElement>('remote-control-option');
    expect(all.getAttribute('aria-pressed')).toBe('true');
    expect(all.className).toContain('bg-primary');
    expect(unit.getAttribute('aria-pressed')).toBe('false');
    expect(unit.disabled && all.disabled).toBe(true);
    fireEvent.click(unit);
    expect(onPick).not.toHaveBeenCalled();
  });

  it('on a locked machine (no onPick) the options cannot be pressed', () => {
    render(<RemoteControlOptions question={{ options: ['Unit'], picked: null }} />);
    expect(screen.getByTestId<HTMLButtonElement>('remote-control-option').disabled).toBe(true);
  });
});
