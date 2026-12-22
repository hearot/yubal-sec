import { UrlInput } from "@/components/common/url-input";
import { LogsPanel } from "@/features/logs/logs-panel";
import { JobsPanel } from "@/features/jobs/jobs-panel";
import { useJobs } from "@/features/jobs/jobs-context";
import { LibraryPanel } from "@/features/library/library-panel";
import { isValidUrl } from "@/lib/url";
import { Button, InputGroup, NumberField } from "@heroui/react";
import { DownloadIcon, HashIcon } from "lucide-react";
import { memo, useState } from "react";

const DEFAULT_MAX_ITEMS = 100;

interface DownloadFormProps {
  onDownload: (url: string, maxItems: number) => Promise<boolean>;
}

const DownloadForm = memo(function DownloadForm({
  onDownload,
}: DownloadFormProps) {
  const [url, setUrl] = useState("");
  const [maxItems, setMaxItems] = useState(DEFAULT_MAX_ITEMS);

  const canDownload = isValidUrl(url);

  const handleDownload = async () => {
    if (canDownload) {
      // Keep the URL when the job was not created, so it can be retried
      if (await onDownload(url, maxItems)) setUrl("");
    }
  };

  return (
    <section className="mb-6 grid grid-cols-[6rem_minmax(0,1fr)] gap-2 sm:grid-cols-[minmax(0,1fr)_6rem_auto]">
      <div className="col-span-full min-w-0 sm:col-span-1">
        <UrlInput value={url} onChange={setUrl} />
      </div>
      <NumberField
        className="w-24"
        aria-label="Max number of tracks to download"
        value={maxItems}
        onChange={(value) => {
          if (!Number.isNaN(value) && value >= 1) setMaxItems(value);
        }}
        minValue={1}
        maxValue={10000}
      >
        <InputGroup>
          <InputGroup.Prefix>
            <HashIcon className="text-muted h-4 w-4" />
          </InputGroup.Prefix>
          <InputGroup.Input
            placeholder="Max"
            className="w-full min-w-0 font-mono"
          />
        </InputGroup>
      </NumberField>
      <Button
        variant="primary"
        className="shrink-0"
        onPress={handleDownload}
        isDisabled={!canDownload}
      >
        <DownloadIcon className="h-4 w-4" />
        Download
      </Button>
    </section>
  );
});

export function JobsPage() {
  const { jobs, isLoading, startJob, retryJob, cancelJob, deleteJob } =
    useJobs();

  const handleDeleteJob = async (jobId: string) => {
    await deleteJob(jobId);
  };

  return (
    <>
      {/* Page Title */}
      <h1 className="text-foreground mb-6 text-2xl font-bold">Downloads</h1>

      {/* URL Input Section */}
      <DownloadForm onDownload={startJob} />

      {/* Downloads Panels */}
      <section className="flex flex-col gap-6">
        <LibraryPanel
          lastFinished={jobs.find((job) => job.status === "completed")?.id}
        />
        <JobsPanel
          jobs={jobs}
          isLoading={isLoading}
          onCancel={cancelJob}
          onRetry={retryJob}
          onDelete={handleDeleteJob}
        />
        <LogsPanel jobs={jobs} />
      </section>
    </>
  );
}
