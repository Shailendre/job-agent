"use client";

import { use, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { ArrowLeftIcon, ExternalLinkIcon, SendIcon, CheckIcon, XIcon, RotateCwIcon } from "lucide-react";
import Link from "next/link";
import { formatDistanceToNow } from "date-fns";
import api, { Application } from "@/lib/api";
import StatusBadge from "@/components/StatusBadge";

export default function ApplicationDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const qc = useQueryClient();
  const router = useRouter();
  const [feedback, setFeedback] = useState("");

  const { data: app, isLoading } = useQuery<Application>({
    queryKey: ["application", id],
    queryFn: () => api.get(`/applications/${id}`).then((r) => r.data),
  });

  const approve = useMutation({
    mutationFn: () => api.post(`/applications/${id}/approve`),
    onSuccess: () => { toast.success("Application approved"); qc.invalidateQueries({ queryKey: ["application", id] }); },
    onError: () => toast.error("Failed to approve"),
  });

  const reject = useMutation({
    mutationFn: () => api.post(`/applications/${id}/reject`),
    onSuccess: () => { toast.success("Application rejected"); router.push("/applications"); },
    onError: () => toast.error("Failed to reject"),
  });

  const submit = useMutation({
    mutationFn: () => api.post(`/applications/${id}/submit`),
    onSuccess: () => { toast.success("Submission queued — agent is submitting now"); qc.invalidateQueries({ queryKey: ["application", id] }); },
    onError: () => toast.error("Failed to queue submission"),
  });

  const sendFeedback = useMutation({
    mutationFn: () => api.post(`/applications/${id}/feedback`, { feedback }),
    onSuccess: () => {
      toast.success("Feedback sent — agent is revising the application");
      setFeedback("");
      qc.invalidateQueries({ queryKey: ["application", id] });
    },
    onError: () => toast.error("Failed to send feedback"),
  });

  if (isLoading) return <div className="p-8 text-gray-400">Loading…</div>;
  if (!app) return <div className="p-8 text-gray-400">Not found</div>;

  const canApprove = ["mock_applied", "needs_revision"].includes(app.status);
  const canSubmit = app.status === "approved";

  return (
    <div className="max-w-5xl space-y-6">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div className="flex items-center gap-3">
          <Link href="/applications" className="p-1.5 rounded hover:bg-gray-100">
            <ArrowLeftIcon className="w-4 h-4 text-gray-600" />
          </Link>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-lg font-semibold">{app.company ?? "Unknown Company"}</h1>
              <StatusBadge status={app.status} />
            </div>
            <p className="text-gray-500 text-sm">{app.job_title ?? "Unknown Role"} · {app.location ?? "Location unknown"}</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <a href={app.job_url} target="_blank" rel="noopener noreferrer"
            className="flex items-center gap-1.5 px-3 py-1.5 border border-gray-200 rounded-lg text-sm hover:bg-gray-50">
            <ExternalLinkIcon className="w-3.5 h-3.5" /> View Job
          </a>
          {canApprove && (
            <button onClick={() => approve.mutate()} disabled={approve.isPending}
              className="flex items-center gap-1.5 px-3 py-1.5 bg-blue-600 text-white rounded-lg text-sm hover:bg-blue-700 disabled:opacity-60">
              <CheckIcon className="w-3.5 h-3.5" /> Approve
            </button>
          )}
          {canSubmit && (
            <button onClick={() => submit.mutate()} disabled={submit.isPending}
              className="flex items-center gap-1.5 px-3 py-1.5 bg-green-600 text-white rounded-lg text-sm hover:bg-green-700 disabled:opacity-60">
              <SendIcon className="w-3.5 h-3.5" /> Submit Application
            </button>
          )}
          <button onClick={() => reject.mutate()} disabled={reject.isPending}
            className="flex items-center gap-1.5 px-3 py-1.5 border border-red-200 text-red-600 rounded-lg text-sm hover:bg-red-50 disabled:opacity-60">
            <XIcon className="w-3.5 h-3.5" /> Reject
          </button>
        </div>
      </div>

      {/* Agent notes / errors */}
      {app.agent_notes && (
        <div className={`px-4 py-3 rounded-lg text-sm ${app.status === "failed" ? "bg-red-50 text-red-700 border border-red-200" : "bg-gray-50 text-gray-600 border border-gray-200"}`}>
          <span className="font-medium">Agent notes: </span>{app.agent_notes}
        </div>
      )}

      <div className="grid grid-cols-2 gap-6">
        {/* Form data */}
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4">
          <h2 className="font-semibold text-gray-900">Form Data Filled</h2>
          {app.filled_form_data && Object.keys(app.filled_form_data).length > 0 ? (
            <div className="space-y-2">
              {Object.entries(app.filled_form_data).map(([key, val]) => (
                <div key={key} className="flex gap-3 text-sm">
                  <span className="text-gray-500 w-36 shrink-0 capitalize">{key.replace(/_/g, " ")}</span>
                  <span className="text-gray-900 break-all">{String(val)}</span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-gray-400 text-sm">No form data yet</p>
          )}
        </div>

        {/* Cover letter */}
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4">
          <h2 className="font-semibold text-gray-900">Cover Letter</h2>
          {app.cover_letter_content ? (
            <pre className="text-sm text-gray-700 whitespace-pre-wrap font-sans leading-relaxed max-h-80 overflow-y-auto">
              {app.cover_letter_content}
            </pre>
          ) : (
            <p className="text-gray-400 text-sm">No cover letter generated yet</p>
          )}
        </div>
      </div>

      {/* Feedback box */}
      <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-3">
        <h2 className="font-semibold text-gray-900 flex items-center gap-2">
          <RotateCwIcon className="w-4 h-4 text-gray-500" />
          Request Revision
        </h2>
        <p className="text-sm text-gray-500">Describe what needs to change — the agent will refill the form and regenerate the cover letter.</p>
        <textarea
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
          placeholder="e.g. You missed the 'years of React experience' field. Also update the cover letter to mention our product specifically..."
          rows={4}
          className="w-full border border-gray-200 rounded-lg p-3 text-sm resize-none focus:outline-none focus:ring-2 focus:ring-brand"
        />
        <button
          onClick={() => sendFeedback.mutate()}
          disabled={!feedback.trim() || sendFeedback.isPending}
          className="flex items-center gap-2 px-4 py-2 bg-brand text-white text-sm rounded-lg hover:bg-indigo-700 disabled:opacity-50"
        >
          <SendIcon className="w-3.5 h-3.5" />
          {sendFeedback.isPending ? "Sending…" : "Send & Retry"}
        </button>
      </div>

      {/* Feedback history */}
      {app.feedback_history && app.feedback_history.length > 0 && (
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-3">
          <h2 className="font-semibold text-gray-900">Revision History</h2>
          <div className="space-y-3">
            {app.feedback_history.map((f, i) => (
              <div key={f.id} className="flex gap-3 text-sm">
                <div className="w-6 h-6 rounded-full bg-indigo-100 text-brand flex items-center justify-center text-xs font-medium shrink-0">
                  {i + 1}
                </div>
                <div>
                  <p className="text-gray-700">{f.feedback}</p>
                  <p className="text-gray-400 text-xs mt-1">
                    {f.created_at ? formatDistanceToNow(new Date(f.created_at), { addSuffix: true }) : ""}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
