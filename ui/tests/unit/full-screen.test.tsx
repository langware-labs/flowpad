import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useState } from 'react';
import { ESCAPE_MESSAGE } from '@sdk/apps/nano-protocol';
import { FullScreenButton, FullScreenToggle, FullScreenView, useExitOnEscape } from '@src/components/ui/full-screen';
import { ReviewShell } from '@src/components/conversation/asset-review/ReviewShell';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import { hearEscapeFromFrames } from '@src/lib/frame-escape';

afterEach(cleanup);

describe('FullScreenView', () => {
  it('shows the header and the content over the window', () => {
    render(
      <FullScreenView open onExit={() => {}} title="Procurement agent" subtitle="Instructions">
        <p>the body</p>
      </FullScreenView>,
    );
    expect(screen.getByTestId('full-screen-view')).toHaveTextContent('Procurement agent');
    expect(screen.getByText('Instructions')).toBeInTheDocument();
    expect(screen.getByText('the body')).toBeInTheDocument();
  });

  it('exits from the Exit button and from Esc', () => {
    const onExit = vi.fn();
    render(
      <FullScreenView open onExit={onExit} title="T">
        <p>x</p>
      </FullScreenView>,
    );
    fireEvent.click(screen.getByTestId('full-screen-exit'));
    expect(onExit).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(screen.getByTestId('full-screen-view'), { key: 'Escape' });
    expect(onExit).toHaveBeenCalledTimes(2);
  });

  it('renders nothing while closed', () => {
    render(
      <FullScreenView open={false} onExit={() => {}} title="T">
        <p>hidden body</p>
      </FullScreenView>,
    );
    expect(screen.queryByTestId('full-screen-view')).toBeNull();
    expect(screen.queryByText('hidden body')).toBeNull();
  });
});

describe('FullScreenButton', () => {
  it('is labelled and calls onClick', () => {
    const onClick = vi.fn();
    render(<FullScreenButton onClick={onClick} />);
    const button = screen.getByTestId('full-screen-open');
    expect(button).toHaveTextContent('Full screen');
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
  });
});

describe('Esc', () => {
  function Surface({ name, children }: { name: string; children?: React.ReactNode }) {
    const [on, setOn] = useState(false);
    useExitOnEscape(on, setOn);
    return (
      <div data-testid={name} data-on={on}>
        <FullScreenToggle on={on} setOn={setOn} />
        {children}
      </div>
    );
  }
  const on = (name: string) => screen.getByTestId(name).dataset.on;
  const open = (name: string) => fireEvent.click(within(screen.getByTestId(name)).getAllByTestId('full-screen-toggle')[0]);

  it('leaves the innermost full screen first, and only when nothing inside used the key', () => {
    render(
      <Surface name="tab">
        <Surface name="display">
          <input data-testid="menu" onKeyDown={(e) => e.preventDefault()} />
        </Surface>
      </Surface>,
    );
    open('tab');
    open('display');
    fireEvent.keyDown(screen.getByTestId('menu'), { key: 'Escape' });
    expect([on('tab'), on('display')]).toEqual(['true', 'true']);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect([on('tab'), on('display')]).toEqual(['true', 'false']);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(on('tab')).toBe('false');
  });

  it('is not spent on closing a tooltip', () => {
    render(
      <Surface name="display">
        <TooltipProvider>
          <Tooltip defaultOpen>
            <TooltipTrigger>history</TooltipTrigger>
            <TooltipContent>Display history</TooltipContent>
          </Tooltip>
        </TooltipProvider>
      </Surface>,
    );
    open('display');
    expect(screen.getByRole('tooltip')).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(on('display')).toBe('false');
  });

  it('works from inside a framed page, but only the one that has the keyboard', () => {
    hearEscapeFromFrames();
    render(
      <Surface name="display">
        <iframe title="page" />
      </Surface>,
    );
    open('display');
    const pressInPage = () =>
      fireEvent(window, new MessageEvent('message', { data: { type: ESCAPE_MESSAGE } }));
    pressInPage();
    expect(on('display')).toBe('true');
    screen.getByTitle('page').focus();
    pressInPage();
    expect(on('display')).toBe('false');
  });

  it('leaves full screen before it closes the review dialog', () => {
    const onClose = vi.fn();
    render(
      <ReviewShell
        open
        onClose={onClose}
        title="Received file"
        description=""
        actions={null}
        rows={[]}
        selectedId="a"
        onSelect={() => {}}
        selected={{ name: 'a.md', typeWord: 'File', Icon: () => null }}
      >
        <p>body</p>
      </ReviewShell>,
    );
    const press = () => fireEvent.keyDown(screen.getByTestId('asset-review-dialog'), { key: 'Escape' });
    fireEvent.click(screen.getByTestId('full-screen-toggle'));
    press();
    expect(screen.getByTestId('full-screen-toggle')).toHaveAccessibleName('Full screen (Esc to exit)');
    expect(onClose).not.toHaveBeenCalled();
    press();
    expect(onClose).toHaveBeenCalledOnce();
  });
});
