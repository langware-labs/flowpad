/**
 * A text input takes its direction from what is typed in it, by the rule rendered
 * messages follow — so Hebrew typed in an English interface is right-to-left.
 */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';

import { Input } from '@src/components/ui/input';
import { Textarea } from '@src/components/ui/textarea';

const noop = () => {};
const dirOf = (ui: React.ReactElement) => {
  render(ui);
  return screen.getByTestId('f').getAttribute('dir');
};

describe('input text direction', () => {
  it.each([
    ['שלום עולם', 'rtl'],
    ['hello world', 'ltr'],
    ['Persian חתול רגוע מאוד', 'rtl'],
    ['', null],
  ])('a textarea holding %j gets dir %j', (value, dir) => {
    expect(dirOf(<Textarea data-testid="f" value={value} onChange={noop} />)).toBe(dir);
  });

  it('a text input follows its text', () => {
    expect(dirOf(<Input data-testid="f" value="שלום" onChange={noop} />)).toBe('rtl');
  });

  it('a password input keeps the page direction', () => {
    expect(dirOf(<Input data-testid="f" type="password" value="שלום" onChange={noop} />)).toBeNull();
  });

  it('an explicit dir wins', () => {
    expect(dirOf(<Textarea data-testid="f" dir="ltr" value="שלום" onChange={noop} />)).toBe('ltr');
  });
});
