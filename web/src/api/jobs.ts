import { api } from "./client";
import { errorMessage } from "./errors";
import type { components } from "./schema";

export type Job = components["schemas"]["Job"];
export type JobStatus = components["schemas"]["JobStatus"];

export type JobEvent =
  | components["schemas"]["SnapshotEvent"]
  | components["schemas"]["CreatedEvent"]
  | components["schemas"]["UpdatedEvent"]
  | components["schemas"]["DeletedEvent"]
  | components["schemas"]["ClearedEvent"];

type CreateJobResult =
  | {
      success: true;
      jobId: string;
    }
  | {
      success: false;
      error: string;
    };

export async function createJob(
  url: string,
  maxItems?: number,
): Promise<CreateJobResult> {
  const { data, error, response } = await api.POST("/jobs", {
    body: { url, max_items: maxItems },
  });

  if (error) {
    if (response.status === 409) {
      // Queue is full: show the human-readable message, not the error code
      const conflict = error as { error: string; message?: string };
      return {
        success: false,
        error: conflict.message ?? "Job queue is full",
      };
    }
    if (response.status === 422) {
      // Validation error - extract message from detail
      const validation = error as { detail?: { msg: string }[] };
      const message = validation.detail?.[0]?.msg ?? "Invalid URL";
      return { success: false, error: message };
    }
    return { success: false, error: "Failed to create job" };
  }

  return { success: true, jobId: data.id };
}

export async function retryJob(jobId: string): Promise<CreateJobResult> {
  const { data, error } = await api.POST("/jobs/{job_id}/retry", {
    params: { path: { job_id: jobId } },
  });
  if (error)
    return {
      success: false,
      error: errorMessage(error, "Could not retry this job"),
    };
  return { success: true, jobId: data.id };
}

export async function deleteJob(jobId: string): Promise<void> {
  const { error } = await api.DELETE("/jobs/{job_id}", {
    params: { path: { job_id: jobId } },
  });

  if (error) throw new Error("Failed to delete job");
}

export async function cancelJob(jobId: string): Promise<void> {
  const { error } = await api.POST("/jobs/{job_id}/cancel", {
    params: { path: { job_id: jobId } },
  });

  if (error) throw new Error("Failed to cancel job");
}
