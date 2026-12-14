import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';
import { channelLabel } from '@src/components/conversation/channel-attribution';
import { useProfileChannels } from '@src/hooks/use-participants';

export interface ProfileDraft {
  name: string;
  channel: string;
  address: string;
}

/**
 * One inline row to add a way to reach somebody: channel, address, Save — and a name when it adds a
 * whole contact (`withName`). No dialog: it sits in the list it adds to. With no message channel
 * connected there is nothing to pick: the draft's `channel` is empty and the address is an email.
 */
export function AddProfileRow({
  withName = false,
  onSave,
  onCancel,
  testId,
}: {
  withName?: boolean;
  onSave: (draft: ProfileDraft) => Promise<void>;
  onCancel: () => void;
  testId: string;
}) {
  const { t } = useLingui();
  const channels = useProfileChannels();
  const [name, setName] = useState('');
  const [channel, setChannel] = useState('');
  const [address, setAddress] = useState('');
  const [saving, setSaving] = useState(false);
  const picked = channel || channels[0] || '';
  const ready = !!address.trim() && (!withName || !!name.trim()) && !saving;
  const save = () => {
    setSaving(true);
    void onSave({ name: name.trim(), channel: picked, address: address.trim() }).finally(() => setSaving(false));
  };
  return (
    <div className="flex items-center gap-2 border-b px-3 py-2" data-testid={testId}>
      {withName && (
        <Input
          autoFocus
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder={t`Name`}
          className="h-7 w-28 text-xs"
          data-testid={`${testId}-name`}
        />
      )}
      {channels.length > 0 && (
        <Select value={picked} onValueChange={setChannel}>
          <SelectTrigger className="h-7 w-28 text-xs" data-testid={`${testId}-channel`}>
            <SelectValue placeholder={t`Channel`} />
          </SelectTrigger>
          <SelectContent>
            {channels.map((c) => (
              <SelectItem key={c} value={c}>
                {channelLabel(c)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
      <Input
        autoFocus={!withName}
        value={address}
        onChange={(e) => setAddress(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && ready && save()}
        placeholder={channels.length ? t`Address` : t`Email`}
        className="h-7 min-w-0 flex-1 font-mono text-xs"
        data-testid={`${testId}-address`}
      />
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-7 border-primary px-2 text-xs text-primary"
        disabled={!ready}
        onClick={save}
        title={t`Saved on this machine only`}
        data-testid={`${testId}-save`}
      >
        <Trans>Save</Trans>
      </Button>
      <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={onCancel}>
        <Trans>Cancel</Trans>
      </Button>
    </div>
  );
}
