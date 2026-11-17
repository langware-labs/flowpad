import { useLingui } from '@lingui/react/macro';

interface FusionSpinnerProps {
  size?: 'xs' | 'sm' | 'md' | 'lg' | number;
  className?: string;
}

const SIZE_MAP = {
  xs: 16,
  sm: 24,
  md: 40,
  lg: 80,
};

const COLOR = '#d4a574';

/** Each ray's pulse — duration, start offset and opacity keyframes — the same at every size. */
const RAYS: [dur: string, begin: string, opacity: string][] = [
  ['0.85s', '0.15s', '0.5;1;0.5'],
  ['1.0s', '0.4s', '0.4;0.95;0.4'],
  ['0.75s', '0.7s', '0.45;1;0.45'],
  ['1.15s', '0.25s', '0.5;0.9;0.5'],
  ['0.9s', '0.55s', '0.4;1;0.4'],
  ['1.25s', '0.1s', '0.5;0.85;0.5'],
  ['0.8s', '0.8s', '0.45;1;0.45'],
  ['1.05s', '0.35s', '0.5;0.9;0.5'],
  ['0.95s', '0.6s', '0.4;1;0.4'],
  ['0.7s', '0.2s', '0.5;0.95;0.5'],
  ['1.1s', '0.5s', '0.45;0.9;0.45'],
  ['0.85s', '0.75s', '0.4;1;0.4'],
  ['0.65s', '0.05s', '0.5;1;0.5'],
  ['1.2s', '0.45s', '0.4;0.85;0.4'],
  ['0.78s', '0.9s', '0.5;1;0.5'],
  ['1.0s', '0.3s', '0.45;0.95;0.45'],
];

/**
 * One hand-tuned drawing per size: its view box, the weight of the dot and the rays, and where
 * each ray's tip travels (`x2` / `y2` keyframes). Tuned by eye, not scaled from one another.
 */
interface Variant {
  box: number;
  weight: string;
  tips: [x2: string, y2: string][];
}

const VARIANTS: Variant[] = [
  {
    box: 16,
    weight: '1',
    tips: [
      ['7.8;7.5;7.8', '5.5;3.5;5.5'],
      ['9.5;11;9.5', '6;4.5;6'],
      ['10.5;12;10.5', '7;6.5;7'],
      ['11;12.5;11', '8.5;9;8.5'],
      ['10;11.5;10', '10;11.5;10'],
      ['9;9.5;9', '10.5;12;10.5'],
      ['7;6.5;7', '10.5;12;10.5'],
      ['6;4.5;6', '10;11.5;10'],
      ['5;3.5;5', '8.5;9;8.5'],
      ['5.5;4;5.5', '7;6.5;7'],
      ['6;4.5;6', '6;4.5;6'],
      ['6.5;5.5;6.5', '6.5;5;6.5'],
      ['8.5;9;8.5', '5;3.5;5'],
      ['11.5;13;11.5', '7.5;7;7.5'],
      ['9.5;11;9.5', '11;12.5;11'],
      ['4.5;3;4.5', '9.5;10;9.5'],
    ],
  },
  {
    box: 24,
    weight: '1',
    tips: [
      ['11.7;11.4;11.7', '8.5;5.5;8.5'],
      ['14.5;16.5;14.5', '9;6.5;9'],
      ['15.5;18;15.5', '11;10;11'],
      ['16;18.5;16', '12.5;13;12.5'],
      ['15;17.5;15', '15;17;15'],
      ['13;14.5;13', '15.5;18;15.5'],
      ['11;9.5;11', '15.5;18;15.5'],
      ['9;6.5;9', '15;17;15'],
      ['8;5.5;8', '12.5;13;12.5'],
      ['8.5;6;8.5', '11;10;11'],
      ['9;6.5;9', '9;6.5;9'],
      ['10;8.5;10', '9.5;8;9.5'],
      ['12.5;14;12.5', '8;5.5;8'],
      ['17;19.5;17', '11.5;11;11.5'],
      ['14.5;16.5;14.5', '16;18.5;16'],
      ['7;4.5;7', '14;15;14'],
    ],
  },
  {
    box: 40,
    weight: '1.5',
    tips: [
      ['19.5;19;19.5', '14;9;14'],
      ['24;27;24', '15;11;15'],
      ['26;30;26', '18;16;18'],
      ['27;31;27', '21;22;21'],
      ['25;29;25', '25;28;25'],
      ['22;24;22', '26;30;26'],
      ['18;16;18', '26;30;26'],
      ['15;11;15', '25;28;25'],
      ['13;9;13', '21;22;21'],
      ['14;10;14', '18;16;18'],
      ['15;11;15', '15;11;15'],
      ['17;14;17', '16;13;16'],
      ['21;23;21', '13;9;13'],
      ['28;32;28', '19;18;19'],
      ['24;27;24', '27;31;27'],
      ['12;8;12', '23;25;23'],
    ],
  },
  {
    box: 80,
    weight: '2',
    tips: [
      ['39;38;39', '28;18;28'],
      ['48;54;48', '30;22;30'],
      ['52;60;52', '36;32;36'],
      ['54;62;54', '42;44;42'],
      ['50;58;50', '50;56;50'],
      ['44;48;44', '52;60;52'],
      ['36;32;36', '52;60;52'],
      ['30;22;30', '50;56;50'],
      ['26;18;26', '42;44;42'],
      ['28;20;28', '36;32;36'],
      ['30;22;30', '30;22;30'],
      ['34;28;34', '32;26;32'],
      ['42;46;42', '26;18;26'],
      ['56;64;56', '38;36;38'],
      ['48;54;48', '54;62;54'],
      ['24;16;24', '46;50;46'],
    ],
  },
];

/**
 * Animated fusion/spark spinner icon.
 * Shows radiating lines from center with staggered animations.
 * Each size has a hand-crafted SVG for optimal visual quality.
 */
export function FusionSpinner({ size = 'sm', className }: FusionSpinnerProps) {
  const { t } = useLingui();
  const dimension = typeof size === 'number' ? size : SIZE_MAP[size];
  // The smallest drawing the requested size fits in; anything larger uses the biggest.
  const { box, weight, tips } = VARIANTS.find((v) => dimension <= v.box) ?? VARIANTS[VARIANTS.length - 1];
  const center = box / 2;
  return (
    <svg
      width={dimension}
      height={dimension}
      viewBox={`0 0 ${box} ${box}`}
      className={className}
      aria-label={t`Loading`}
    >
      <circle cx={center} cy={center} r={weight} fill={COLOR} />
      {tips.map(([x2, y2], i) => {
        const [dur, begin, opacity] = RAYS[i];
        return (
          <line key={i} x1={center} y1={center} stroke={COLOR} strokeWidth={weight} strokeLinecap="round">
            <animate attributeName="x2" values={x2} dur={dur} begin={begin} repeatCount="indefinite" />
            <animate attributeName="y2" values={y2} dur={dur} begin={begin} repeatCount="indefinite" />
            <animate attributeName="opacity" values={opacity} dur={dur} begin={begin} repeatCount="indefinite" />
          </line>
        );
      })}
    </svg>
  );
}
