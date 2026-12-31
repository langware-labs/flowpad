import { Trans } from '@lingui/react/macro';
import { dataContext, User } from '@sdk';
import { usePlansOffer } from '@src/components/billing/plan-format';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@src/components/ui/tabs';
import { BillingSection } from './billing-section';
import { DatabaseSection } from './database-section';
import { LogsSection } from './logs-section';
import { SecretsSection } from './secrets-section';
import { SettingsSection } from './settings-section';
import { UserInfo } from './user-info';
import { OrganizationPanel } from './organization-panel';

interface AccountInfoProps {
  user: User;
  /** Called when a button takes the user somewhere: the dialog closes, or it would stay on top of
   *  the page it opened -- and opening the page already on screen would look like nothing happened. */
  onNavigate?: () => void;
  /** The tab to open on (``database``, ``secrets``); the organization tab when absent. */
  tab?: string;
}

export function AccountInfo({ user, onNavigate, tab }: AccountInfoProps) {
  // Was `desktop_info != null` — a third spelling of "an app server answered",
  // which is what `isDesktop` means. One predicate, one source (runtime.kind).
  const isDesktop = dataContext.isDesktop;
  const { data: offer } = usePlansOffer();

  return (
    <Tabs key={tab} defaultValue={tab ?? 'organization'} className="flex min-h-0 flex-1 flex-col">
      <TabsList className="w-full shrink-0">
        <TabsTrigger value="organization" className="flex-1">
          <Trans>Organization</Trans>
        </TabsTrigger>
        {offer?.sold && (
          <TabsTrigger value="billing" className="flex-1">
            <Trans>Billing</Trans>
          </TabsTrigger>
        )}
        <TabsTrigger value="settings" className="flex-1">
          <Trans>General</Trans>
        </TabsTrigger>
        <TabsTrigger value="database" className="flex-1">
          <Trans>Database</Trans>
        </TabsTrigger>
        <TabsTrigger value="secrets" className="flex-1">
          <Trans>Secrets</Trans>
        </TabsTrigger>
      </TabsList>

      <TabsContent value="organization" className="min-h-0 flex-1 overflow-y-auto">
        <OrganizationPanel user={user} />
        <UserInfo user={user} />
      </TabsContent>

      {offer?.sold && (
        <TabsContent value="billing" className="min-h-0 flex-1 overflow-y-auto">
          <BillingSection organizations={offer.organizations} onNavigate={onNavigate} />
        </TabsContent>
      )}

      <TabsContent value="settings" className="min-h-0 flex-1 overflow-y-auto">
        <div className="flex flex-col gap-4 p-4">
          <SettingsSection />
          {isDesktop && <LogsSection onNavigate={onNavigate} />}
        </div>
      </TabsContent>

      <TabsContent value="database" className="min-h-0 flex-1 overflow-y-auto">
        <div className="flex flex-col gap-4 p-4">
          <DatabaseSection />
        </div>
      </TabsContent>

      <TabsContent value="secrets" className="min-h-0 flex-1 overflow-y-auto">
        <div className="flex flex-col gap-4 p-4">
          <SecretsSection />
        </div>
      </TabsContent>
    </Tabs>
  );
}
