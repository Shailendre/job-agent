"use client";

import { useState, useEffect } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { toast } from "sonner";
import { ExternalLinkIcon, RefreshCwIcon } from "lucide-react";
import { formatDistanceToNow } from "date-fns";
import api, { Application, AppStatus, STATUS_LABELS } from "@/lib/api";
import StatusBadge from "@/components/StatusBadge";
import { onWsEvent } from "@/lib/ws";

const STATUSES: { value: string; label: string }[] = [
  { value: "", label: "All" },
  { value: "mock_applied", label: "Pending Review" },
  { value: "needs_revision", label: "Needs Revision" },
  { value: "approved", label: "Approved" },
  { value: "submitted", label: "Submitted" },
  { value: "failed", label: "Failed" },
  { value: "rejected", label: "Rejected" },
];

export default function ApplicationsPage() {
  const qc = useQueryClient();
  const [status, setStatus] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [page, setPage] = useState(1);

  const { data, isLoading } = useQuery({
    queryKey: ["applications", status, page],
    queryFn: () =>
      api.get("/applications", { params: { status: status || undefined, page, page_size: 20 } }).then((r) => r.data),
  });

  useEffect(() => {
    const unsub = onWsEvent((event) => {
      if (["new_job", "mock_applied", "retry_complete", "submitted"].includes(event.event as string)) {
        qc.invalidateQueries({ queryKey: ["applications"] });
        toast.info(`Job update: ${event.event}`);
      }
    });
    return () => { unsub(); };
  }, [qc]);

  const bulkAction = useMutation({
    mutationFn: (action: string) =>
      api.post("/applications/bulk-action", { ids: Array.from(selected), action }),
    onSuccess: () => {
      toast.success("Action applied");
      setSelected(new Set());
      qc.invalidateQueries({ queryKey: ["applications"] });
    },
    onError: () => toast.error("Action failed"),
  });

  const apps: Application[] = data?.items ?? [];
  const total: number = data?.total ?? 0;
  const totalPages = Math.ceil(total / 20);

  const toggleAll = () => {
    if (selected.size === apps.length) {
      setSelected(new Set());
    } else {
      setSelected(new Set(apps.map((a) => a.id)));
    }
  };

  const toggle = (id: string) => {
    const next = new Set(selected);
    next.has(id) ? next.delete(id) : next.add(id);
    setSelected(next);
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Applications <span className="text-gray-400 font-normal text-base">({total})</span></h1>
        <button onClick={() => qc.invalidateQueries({ queryKey: ["applications"] })} className="p-2 rounded hover:bg-gray-100">
          <RefreshCwIcon className="w-4 h-4 text-gray-500" />
        </button>
      </div>

      {/* Status tabs */}
      <div className="flex gap-1 flex-wrap">
        {STATUSES.map((s) => (
          <button
            key={s.value}
            onClick={() => { setStatus(s.value); setPage(1); setSelected(new Set()); }}
            className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
              status === s.value ? "bg-brand text-white" : "bg-white text-gray-600 border border-gray-200 hover:bg-gray-50"
            }`}
          >
            {s.label}
          </button>
        ))}
      </div>

      {/* Bulk actions */}
      {selected.size > 0 && (
        <div className="flex items-center gap-3 bg-indigo-50 border border-indigo-200 rounded-lg px-4 py-2">
          <span className="text-sm text-indigo-700 font-medium">{selected.size} selected</span>
          <button onClick={() => bulkAction.mutate("approve")} className="px-3 py-1 bg-blue-600 text-white text-sm rounded hover:bg-blue-700">Approve All</button>
          <button onClick={() => bulkAction.mutate("submit")} className="px-3 py-1 bg-green-600 text-white text-sm rounded hover:bg-green-700">Submit All</button>
          <button onClick={() => bulkAction.mutate("reject")} className="px-3 py-1 bg-gray-500 text-white text-sm rounded hover:bg-gray-600">Reject All</button>
        </div>
      )}

      {/* Table */}
      <div className="bg-white rounded-xl border border-gray-200 overflow-hidden">
        {isLoading ? (
          <div className="p-8 text-center text-gray-400">Loading…</div>
        ) : apps.length === 0 ? (
          <div className="p-8 text-center text-gray-400">No applications yet. Hit "Run Now" to start.</div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-gray-50 border-b border-gray-200">
              <tr>
                <th className="px-4 py-3 text-left w-10">
                  <input type="checkbox" checked={selected.size === apps.length && apps.length > 0} onChange={toggleAll} className="rounded" />
                </th>
                <th className="px-4 py-3 text-left font-medium text-gray-600">Company / Role</th>
                <th className="px-4 py-3 text-left font-medium text-gray-600">Source</th>
                <th className="px-4 py-3 text-left font-medium text-gray-600">Status</th>
                <th className="px-4 py-3 text-left font-medium text-gray-600">Retries</th>
                <th className="px-4 py-3 text-left font-medium text-gray-600">Date</th>
                <th className="px-4 py-3 text-left font-medium text-gray-600"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {apps.map((app) => (
                <tr key={app.id} className="hover:bg-gray-50 transition-colors">
                  <td className="px-4 py-3">
                    <input type="checkbox" checked={selected.has(app.id)} onChange={() => toggle(app.id)} className="rounded" />
                  </td>
                  <td className="px-4 py-3">
                    <div className="font-medium text-gray-900">{app.company ?? "—"}</div>
                    <div className="text-gray-500 text-xs">{app.job_title ?? "Unknown role"}</div>
                  </td>
                  <td className="px-4 py-3">
                    <span className="capitalize text-gray-600">{app.source_name ?? app.source_type ?? "—"}</span>
                  </td>
                  <td className="px-4 py-3">
                    <StatusBadge status={app.status} />
                  </td>
                  <td className="px-4 py-3 text-gray-500">{app.retry_count}</td>
                  <td className="px-4 py-3 text-gray-400 text-xs">
                    {app.created_at ? formatDistanceToNow(new Date(app.created_at), { addSuffix: true }) : "—"}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-2">
                      <Link href={`/applications/${app.id}`} className="px-2 py-1 text-xs bg-gray-100 rounded hover:bg-gray-200 transition-colors">Review</Link>
                      <a href={app.job_url} target="_blank" rel="noopener noreferrer" className="p-1 text-gray-400 hover:text-gray-600">
                        <ExternalLinkIcon className="w-3.5 h-3.5" />
                      </a>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* Pagination */}
      {totalPages > 1 && (
        <div className="flex justify-center gap-2">
          <button disabled={page === 1} onClick={() => setPage(page - 1)} className="px-3 py-1 border rounded disabled:opacity-40 text-sm">Prev</button>
          <span className="px-3 py-1 text-sm text-gray-600">{page} / {totalPages}</span>
          <button disabled={page === totalPages} onClick={() => setPage(page + 1)} className="px-3 py-1 border rounded disabled:opacity-40 text-sm">Next</button>
        </div>
      )}
    </div>
  );
}
