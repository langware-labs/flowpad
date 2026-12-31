import { Button, type ButtonProps } from '@src/components/ui/button';
import { cn } from '@src/lib/utils';

const TONES = {
  /** Does it: an answer, Send, Set. */
  action: 'bg-blue-600 text-white hover:bg-blue-500',
  /** Takes it off the list. */
  dismiss: 'bg-green-600 text-white hover:bg-green-500',
  /** The rest: Reply, Later and its times. White in the dark theme too. */
  plain: 'border border-input bg-white text-neutral-900 hover:bg-neutral-200',
};

/** The buttons of "needs you", in the lists and in a tab's card: one size and shape, and a colour for what each does. */
export function ToneButton({ tone, className, ...props }: ButtonProps & { tone: keyof typeof TONES }) {
  return <Button size="sm" className={cn('h-6 gap-1 px-2 [&_svg]:size-3.5', TONES[tone], className)} {...props} />;
}
