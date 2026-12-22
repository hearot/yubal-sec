import type { LibraryStats, LibraryStatus } from "@/api/library";
import { Button, Card } from "@heroui/react";
import { LibraryIcon, RefreshCwIcon } from "lucide-react";

type Props = {
  status: LibraryStatus | null;
  stats: LibraryStats | null;
  requesting: boolean;
  onRescan: () => void;
};

function scanLabel(status: LibraryStatus) {
  switch (status.status) {
    case "pending":
      return "Scan pending";
    case "scanning":
      return "Scanning…";
    case "failed":
      return "Scan failed";
    case "scanned":
      return "Scan complete";
    default:
      return "Idle";
  }
}

function count(n: number, label: string) {
  return `${n.toLocaleString()} ${label}${n === 1 ? "" : "s"}`;
}

export function LibrarySummary({ status, stats, requesting, onRescan }: Props) {
  return (
    <Card>
      <Card.Content className="flex-row flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <div className="bg-secondary/10 text-secondary grid size-10 shrink-0 place-items-center rounded-full max-sm:hidden">
            <LibraryIcon size={20} aria-hidden />
          </div>
          <div>
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <h2 className="text-sm font-semibold">Indexed library</h2>
              {stats && (
                <span className="text-sm tabular-nums">
                  {[
                    count(stats.tracks, "track"),
                    count(stats.albums, "album"),
                    count(stats.artists, "artist"),
                  ].join(" · ")}
                </span>
              )}
            </div>
            <p className="text-muted mt-1 text-xs tabular-nums">
              {stats
                ? `${stats.missing} missing · ${stats.without_lyrics} without lyrics · ${stats.without_cover} without cover art`
                : "Statistics unavailable"}
            </p>
          </div>
        </div>
        {!status && (
          <span className="text-muted text-xs" role="status">
            Scan status unavailable
          </span>
        )}
        {status?.enabled && (
          <div className="flex flex-wrap items-center gap-3">
            <span
              role="status"
              className={
                status.status === "failed"
                  ? "text-danger text-xs"
                  : "text-muted text-xs"
              }
            >
              Navidrome · {scanLabel(status)}
            </span>
            <Button
              size="sm"
              variant="secondary"
              isDisabled={status.pending && status.status !== "failed"}
              isPending={requesting}
              onPress={onRescan}
            >
              <RefreshCwIcon size={14} /> Rescan
            </Button>
          </div>
        )}
      </Card.Content>
    </Card>
  );
}
