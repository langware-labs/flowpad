import * as React from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { KeyRound, KeySquare } from 'lucide-react';
import type { Credential, OAuthProvider } from '@sdk';
import { lucideByName } from '@src/lib/lucide-by-name';
import { flowIconComponent } from '@sdk/react/FlowIcon';
import { brandRef, providerIcon } from '@src/components/oauth/provider-icon';
import { DesktopTile, TileSection } from '@src/components/quick-create/QuickCreatePanel';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@src/components/ui/dialog';

/**
 * The connection catalogue, as tiles.
 *
 * The table lists what EXISTS; everything you could add lives here — the same
 * split the desktop makes between your files and "New …".
 *
 * `DesktopTile` and `TileSection` are the project-home tiles, imported rather
 * than restyled: they are exported precisely "so sibling surfaces present the
 * same shape rather than inventing a second look for the same kind of act", and
 * adding a connection is the same kind of act as adding an asset.
 */
export interface AddableSignIn {
  /** The provider's name, or `<provider>:<group>` for one of its sign-ins (`google:gmail`). */
  id: string;
  label: string;
  provider: OAuthProvider;
}

export interface AddConnectionDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The sign-ins with no credential held yet. */
  signIns: AddableSignIn[];
  /** Credential definitions with nothing declared or detected yet. */
  specs: Credential[];
  onPickSignIn: (id: string) => void;
  onPickCredential: (spec: Credential) => void;
  /** Declare your own set of environment variables. */
  onPickCustom: () => void;
  /** Set while a pick is in flight, so the tile can spell "working". */
  busyKey?: string | null;
}

/** A credential definition's glyph — `icon_name` is asset data, not a TYPE
 *  icon, so `iconForType` is the wrong registry here. */
function specIcon(iconName?: string) {
  return iconName ? lucideByName(iconName) : KeyRound;
}

/** A credential definition's glyph, brand first.
 *
 *  Same order as a provider's, because the two sections show the same companies:
 *  "Anthropic" and "Anthropic API key" are one brand and must not wear two
 *  different colours one row apart. */
function credentialIcon(spec: Credential) {
  const ref = brandRef(String(spec.name ?? ''), spec.icon_name);
  return ref ? flowIconComponent(ref) : KeyRound;
}

export function AddConnectionDialog({
  open,
  onOpenChange,
  signIns,
  specs,
  onPickSignIn,
  onPickCredential,
  onPickCustom,
  busyKey,
}: AddConnectionDialogProps) {
  const { t } = useLingui();

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl" data-testid="add-connection-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>Add connection</Trans>
          </DialogTitle>
          <DialogDescription>
            <Trans>Values stay on this machine — in a .env.local file or the encrypted vault. Nothing is sent anywhere.</Trans>
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-5">
          {signIns.length > 0 && (
            <TileSection title={<Trans>Sign in with a provider</Trans>}>
              {signIns.map(({ id, label, provider }) => (
                <DesktopTile
                  key={id}
                  Icon={providerIcon(provider)}
                  label={label}
                  loading={busyKey === id}
                  data-testid={`add-connection-${id}`}
                  onClick={() => onPickSignIn(id)}
                />
              ))}
            </TileSection>
          )}

          <TileSection title={<Trans>Use an API key</Trans>}>
            {specs.map((spec) => (
              <DesktopTile
                key={spec.name}
                Icon={credentialIcon(spec)}
                label={spec.title || String(spec.name ?? '')}
                loading={busyKey === spec.name}
                data-testid={`add-connection-${spec.name}`}
                onClick={() => onPickCredential(spec)}
              />
            ))}
            <DesktopTile
              Icon={KeySquare}
              label={t`Custom credential`}
              data-testid="add-connection-custom"
              onClick={onPickCustom}
            />
          </TileSection>
        </div>
      </DialogContent>
    </Dialog>
  );
}
