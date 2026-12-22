import {
  libraryStats,
  libraryStatus,
  rescanLibrary,
  type LibraryStats,
  type LibraryStatus,
} from "@/api/library";
import { showErrorToast } from "@/lib/toast";
import { useState, useEffect } from "react";
import { LibrarySummary } from "./library-summary";

export function LibraryPanel({ lastFinished }: { lastFinished?: string }) {
  const [stats, setStats] = useState<LibraryStats | null>();
  const [status, setStatus] = useState<LibraryStatus | null>();
  const [requesting, setRequesting] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    libraryStats(signal)
      .then((data) => {
        if (!signal.aborted) setStats(data);
      })
      .catch(() => {
        if (!signal.aborted) setStats(null);
      });
    return () => controller.abort();
  }, [lastFinished]);

  useEffect(() => {
    if (requesting) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      const state = await libraryStatus(signal).catch(() => null);
      if (signal.aborted) return;
      setStatus(state);
      if (state?.enabled !== false) {
        timer = setTimeout(refresh, state?.pending ? 5000 : 60000);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [lastFinished, requesting]);

  async function rescan() {
    setRequesting(true);
    try {
      setStatus(await rescanLibrary());
    } catch {
      showErrorToast("Rescan failed", "Could not request a library scan");
    } finally {
      setRequesting(false);
    }
  }

  if (
    stats === undefined ||
    status === undefined ||
    (!stats && !status?.enabled)
  )
    return null;
  return (
    <LibrarySummary
      stats={stats}
      status={status}
      requesting={requesting}
      onRescan={rescan}
    />
  );
}
