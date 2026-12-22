import type { SmartPlaylists, Subscription } from "@/api/subscriptions";
import { SmartPlaylistEditor } from "./smart-playlists";
import { useTimeAgo } from "@/hooks/use-time-ago";
import { Button, EmptyState, Spinner, Switch, Table } from "@heroui/react";
import {
  InboxIcon,
  ListMusicIcon,
  RefreshCwIcon,
  Trash2Icon,
} from "lucide-react";
import { useCallback, useSyncExternalStore } from "react";

const compactQuery = "(width < 48rem)";

function watchWidth(notify: () => void) {
  const media = window.matchMedia(compactQuery);
  media.addEventListener("change", notify);
  return () => media.removeEventListener("change", notify);
}

type ColumnKey = "name" | "lastSynced" | "limit" | "enabled" | "actions";

function TimeAgo({ dateString }: { dateString: string | null | undefined }) {
  return useTimeAgo(dateString);
}

const columns: { name: string; id: ColumnKey }[] = [
  { name: "Playlist", id: "name" },
  { name: "Last synced", id: "lastSynced" },
  { name: "Limit", id: "limit" },
  { name: "Enabled", id: "enabled" },
  { name: "Actions", id: "actions" },
];

type SubscriptionsTableProps = {
  subscriptions: Subscription[];
  isLoading?: boolean;
  isSchedulerEnabled?: boolean;
  onToggleEnabled: (id: string, enabled: boolean) => void;
  onSetPresets: (id: string, presets: SmartPlaylists) => Promise<boolean>;
  onSync: (id: string) => void;
  onDelete: (id: string) => void;
};

export function SubscriptionsTable({
  subscriptions,
  isLoading,
  isSchedulerEnabled,
  onToggleEnabled,
  onSetPresets,
  onSync,
  onDelete,
}: SubscriptionsTableProps) {
  const compact = useSyncExternalStore(
    watchWidth,
    () => window.matchMedia(compactQuery).matches,
    () => false,
  );
  const renderCell = useCallback(
    (
      subscription: Subscription,
      isSchedulerEnabled: boolean,
      columnKey: ColumnKey,
    ) => {
      switch (columnKey) {
        case "name":
          return (
            <div className="flex items-center gap-3">
              {subscription.thumbnail_url ? (
                <img
                  alt=""
                  src={subscription.thumbnail_url}
                  className="size-10 shrink-0 rounded-md object-cover max-md:hidden"
                />
              ) : (
                <div className="bg-surface-tertiary flex size-10 shrink-0 items-center justify-center rounded-md max-md:hidden">
                  <ListMusicIcon className="text-muted size-5" />
                </div>
              )}
              <div className="flex min-w-0 flex-col items-start">
                <span className="max-w-40 truncate sm:max-w-64 md:max-w-80">
                  {subscription.name}
                </span>
                <SmartPlaylistEditor
                  subscription={subscription}
                  onSave={onSetPresets}
                />
              </div>
            </div>
          );
        case "lastSynced":
          return <TimeAgo dateString={subscription.last_synced_at} />;
        case "limit":
          return subscription.max_items ?? "∞";
        case "enabled":
          return (
            <Switch
              size="sm"
              isDisabled={!isSchedulerEnabled}
              isSelected={subscription.enabled}
              onChange={(enabled) => onToggleEnabled(subscription.id, enabled)}
              aria-label="Toggle auto-sync"
            >
              <Switch.Content>
                <Switch.Control>
                  <Switch.Thumb />
                </Switch.Control>
              </Switch.Content>
            </Switch>
          );
        case "actions":
          return (
            <div className="flex items-center gap-1">
              <Button
                variant="ghost"
                size="sm"
                isIconOnly
                aria-label="Sync now"
                className="icon-action"
                onPress={() => onSync(subscription.id)}
              >
                <RefreshCwIcon className="size-4" />
              </Button>
              <Button
                variant="ghost"
                size="sm"
                isIconOnly
                aria-label="Delete playlist"
                className="icon-action hover:text-danger"
                onPress={() => onDelete(subscription.id)}
              >
                <Trash2Icon className="size-4" />
              </Button>
            </div>
          );
      }
    },
    [onToggleEnabled, onSetPresets, onSync, onDelete],
  );

  if (compact && !isLoading && subscriptions.length > 0) {
    return (
      <ul aria-label="Subscribed playlists" className="space-y-3">
        {subscriptions.map((subscription) => (
          <li
            key={subscription.id}
            className="bg-surface space-y-2 rounded-2xl p-4"
          >
            <div className="flex items-start justify-between gap-2">
              {renderCell(subscription, !!isSchedulerEnabled, "name")}
              {renderCell(subscription, !!isSchedulerEnabled, "actions")}
            </div>
            <div className="text-muted flex flex-wrap items-center justify-between gap-2 text-xs">
              <span>
                Last synced{" "}
                {renderCell(subscription, !!isSchedulerEnabled, "lastSynced")}
                {" · "}Limit{" "}
                {renderCell(subscription, !!isSchedulerEnabled, "limit")}
              </span>
              <span className="flex items-center gap-2">
                Auto-sync{" "}
                {renderCell(subscription, !!isSchedulerEnabled, "enabled")}
              </span>
            </div>
          </li>
        ))}
      </ul>
    );
  }

  return (
    <Table>
      <Table.ScrollContainer>
        <Table.Content aria-label="Subscribed playlists">
          <Table.Header columns={columns}>
            {(column) => (
              <Table.Column id={column.id} isRowHeader={column.id === "name"}>
                {column.name}
              </Table.Column>
            )}
          </Table.Header>
          <Table.Body
            items={isLoading ? [] : subscriptions}
            renderEmptyState={() =>
              isLoading ? (
                <EmptyState className="flex min-h-[160px] w-full flex-col items-center justify-center gap-4 text-center">
                  <Spinner size="sm" />
                  <span className="text-muted text-sm">Loading...</span>
                </EmptyState>
              ) : (
                <EmptyState className="flex min-h-[160px] w-full flex-col items-center justify-center gap-4 text-center">
                  <InboxIcon className="text-muted size-6" />
                  <span className="text-muted text-sm">
                    No playlists registered
                  </span>
                </EmptyState>
              )
            }
          >
            {(subscription) => (
              <Table.Row id={subscription.id}>
                {columns.map((column) => (
                  <Table.Cell key={column.id}>
                    {renderCell(subscription, !!isSchedulerEnabled, column.id)}
                  </Table.Cell>
                ))}
              </Table.Row>
            )}
          </Table.Body>
        </Table.Content>
      </Table.ScrollContainer>
    </Table>
  );
}
