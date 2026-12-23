import type { Config } from 'tailwindcss';
import animate from 'tailwindcss-animate';
import plugin from 'tailwindcss/plugin';
import { DESKTOP_QUERY, MOBILE_QUERY } from './src/hooks/mobile-query';

const below = (px: number) => `@media not all and (min-width: ${px}px)`;

export default {
  darkMode: ['class'],
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  prefix: '',
  theme: {
    container: {
      center: true,
      padding: '2rem',
      screens: {
        '2xl': '1400px',
      },
    },
    extend: {
      // `md` and up exclude a phone on its side; `max-md` — the phone layout — includes it (hooks/mobile-query.ts).
      screens: { md: { raw: DESKTOP_QUERY } },
      // `h-screen` & co. follow the VISIBLE viewport: on a phone `100vh` runs under the browser's own bars.
      // On a desktop the two are the same number.
      height: { screen: '100dvh' },
      minHeight: { screen: '100dvh' },
      maxHeight: { screen: '100dvh' },
      // Text-only shades: the fill colors are too dark to read as text on dark surfaces.
      textColor: {
        primary: { DEFAULT: 'hsl(var(--primary-text))' },
        destructive: { DEFAULT: 'hsl(var(--destructive-text))' },
      },
      colors: {
        border: 'hsl(var(--border))',
        input: 'hsl(var(--input))',
        ring: 'hsl(var(--ring))',
        background: 'hsl(var(--background))',
        foreground: 'hsl(var(--foreground))',
        cloud: 'hsl(var(--cloud-entity))',
        primary: {
          DEFAULT: 'hsl(var(--primary))',
          foreground: 'hsl(var(--primary-foreground))',
        },
        brand: {
          DEFAULT: 'hsl(var(--brand))',
          foreground: 'hsl(var(--brand-foreground))',
          text: 'hsl(var(--brand-text))',
        },
        secondary: {
          DEFAULT: 'hsl(var(--secondary))',
          foreground: 'hsl(var(--secondary-foreground))',
        },
        destructive: {
          DEFAULT: 'hsl(var(--destructive))',
          foreground: 'hsl(var(--destructive-foreground))',
        },
        muted: {
          DEFAULT: 'hsl(var(--muted))',
          foreground: 'hsl(var(--muted-foreground))',
        },
        accent: {
          DEFAULT: 'hsl(var(--accent))',
          foreground: 'hsl(var(--accent-foreground))',
        },
        popover: {
          DEFAULT: 'hsl(var(--popover))',
          foreground: 'hsl(var(--popover-foreground))',
        },
        card: {
          DEFAULT: 'hsl(var(--card))',
          foreground: 'hsl(var(--card-foreground))',
        },
        chart: {
          '1': 'hsl(var(--chart-1))',
          '2': 'hsl(var(--chart-2))',
          '3': 'hsl(var(--chart-3))',
          '4': 'hsl(var(--chart-4))',
          '5': 'hsl(var(--chart-5))',
        },
        sidebar: {
          DEFAULT: 'hsl(var(--sidebar-background))',
          foreground: 'hsl(var(--sidebar-foreground))',
          primary: 'hsl(var(--sidebar-primary))',
          'primary-foreground': 'hsl(var(--sidebar-primary-foreground))',
          accent: 'hsl(var(--sidebar-accent))',
          'accent-foreground': 'hsl(var(--sidebar-accent-foreground))',
          border: 'hsl(var(--sidebar-border))',
          ring: 'hsl(var(--sidebar-ring))',
        },
      },
      borderRadius: {
        lg: 'var(--radius)',
        md: 'calc(var(--radius) - 2px)',
        sm: 'calc(var(--radius) - 4px)',
      },
      keyframes: {
        'accordion-down': {
          from: {
            height: '0',
          },
          to: {
            height: 'var(--radix-accordion-content-height)',
          },
        },
        'accordion-up': {
          from: {
            height: 'var(--radix-accordion-content-height)',
          },
          to: {
            height: '0',
          },
        },
        'fade-in': {
          '0%': {
            opacity: '0',
          },
          '100%': {
            opacity: '1',
          },
        },
        'subtle-float': {
          '0%, 100%': {
            transform: 'translateY(0)',
          },
          '50%': {
            transform: 'translateY(-5px)',
          },
        },
        'subtle-pulse': {
          '0%, 100%': {
            opacity: '1',
          },
          '50%': {
            opacity: '0.8',
          },
        },
        typing: {
          '0%': {
            width: '0%',
          },
          '100%': {
            width: '100%',
          },
        },
        blink: {
          '0%, 100%': {
            borderColor: 'transparent',
          },
          '50%': {
            borderColor: 'hsl(var(--primary))',
          },
        },
        'float-background': {
          '0%': {
            backgroundPosition: '0% 0%',
          },
          '50%': {
            backgroundPosition: '100% 100%',
          },
          '100%': {
            backgroundPosition: '0% 0%',
          },
        },
        'pending-glow': {
          '0%, 100%': {
            boxShadow: '0 0 0 1px hsl(var(--primary) / 0.40), 0 0 4px 0 hsl(var(--primary) / 0.30)',
          },
          '50%': {
            boxShadow: '0 0 0 1px hsl(var(--primary) / 0.65), 0 0 8px 0 hsl(var(--primary) / 0.50)',
          },
        },
        'setup-glow': {
          '0%, 100%': {
            boxShadow: '0 0 0 1px rgb(234 179 8 / 0.35), 0 0 4px 0 rgb(234 179 8 / 0.25)',
          },
          '50%': {
            boxShadow: '0 0 0 2px rgb(234 179 8 / 0.70), 0 0 14px 3px rgb(234 179 8 / 0.55)',
          },
        },
        // The same pulse in blue: updates are waiting, nothing blocks the project.
        'updates-glow': {
          '0%, 100%': {
            boxShadow: '0 0 0 1px rgb(59 130 246 / 0.35), 0 0 4px 0 rgb(59 130 246 / 0.25)',
          },
          '50%': {
            boxShadow: '0 0 0 2px rgb(59 130 246 / 0.70), 0 0 14px 3px rgb(59 130 246 / 0.55)',
          },
        },
        'unfunded-flash': {
          '0%, 100%': {
            backgroundColor: 'rgb(248 113 113 / 0.10)',
          },
          '50%': {
            backgroundColor: 'rgb(248 113 113 / 0.45)',
          },
        },
        'pending-glow-once': {
          '0%': {
            boxShadow: '0 0 0 1px hsl(var(--primary) / 0.40), 0 0 4px 0 hsl(var(--primary) / 0.30)',
          },
          '25%, 75%': {
            boxShadow: '0 0 0 2px hsl(var(--primary) / 0.85), 0 0 12px 2px hsl(var(--primary) / 0.65)',
          },
          '100%': {
            boxShadow: '0 0 0 1px hsl(var(--primary) / 0.40), 0 0 4px 0 hsl(var(--primary) / 0.30)',
          },
        },
      },
      animation: {
        'accordion-down': 'accordion-down 0.2s ease-out',
        'accordion-up': 'accordion-up 0.2s ease-out',
        'fade-in': 'fade-in 0.3s ease-out forwards',
        'subtle-float': 'subtle-float 6s ease-in-out infinite',
        'subtle-pulse': 'subtle-pulse 4s ease-in-out infinite',
        typing: 'typing 1.5s steps(20, end), blink 0.75s step-end infinite',
        'float-background': 'float-background 15s ease infinite',
        'pending-glow': 'pending-glow 3.6s ease-in-out infinite',
        'pending-glow-once': 'pending-glow-once 3s ease-in-out 1 forwards',
        'unfunded-flash': 'unfunded-flash 1.4s ease-in-out infinite',
        'setup-glow': 'setup-glow 2s ease-in-out infinite',
        'updates-glow': 'updates-glow 2s ease-in-out infinite',
      },
    },
  },
  plugins: [
    animate,
    // Touch behaviour is keyed on the pointer, layout on the width (`max-md:`): a narrow desktop window still has hover.
    plugin(({ addVariant }) => addVariant('pointer-coarse', '@media (pointer: coarse)')),
    // Tailwind only derives `max-*` from plain pixel screens; with `md` spelled out above they are declared here.
    plugin(({ addVariant, addBase }) => {
      for (const [name, px] of Object.entries({ sm: 640, lg: 1024, xl: 1280, '2xl': 1536 })) {
        addVariant(`max-${name}`, below(px));
      }
      addVariant('max-md', `@media ${MOBILE_QUERY}`);
      // Mobile Safari zooms the page when a field under 16px takes focus. On a phone every text field is
      // 16px, whatever size its call site asked for. (xterm's hidden input is not a field.)
      addBase({
        [`@media ${MOBILE_QUERY}`]: {
          "input:not([type='checkbox']):not([type='radio']):not([type='range']), textarea:not(.xterm-helper-textarea), select":
            { fontSize: '16px !important' },
        },
      });
    }),
  ],
} satisfies Config;
