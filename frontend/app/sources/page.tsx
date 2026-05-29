"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { PlusIcon, TrashIcon, ToggleLeftIcon, ToggleRightIcon, ShieldCheckIcon, ShieldAlertIcon } from "lucide-react";
import { formatDistanceToNow } from "date-fns";
import api, { Source } from "@/lib/api";

const SOURCE_TYPES = ["indeed", "linkedin", "custom"];

export default function SourcesPage() {
  const qc = useQueryClient();
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({
    name: "",
    type: "indeed",
    gmail_account: "",
    credentials_file: "data/gmail_credentials.json",
    token_file: "data/gmail_token.json",
  });

  const { data: sources = [], isLoading } = useQuery<Source[]>({
    queryKey: ["sources"],
    queryFn: () => api.get("/sources").then((r) => r.data),
  });

  const create = useMutation({
    mutationFn: () => api.post("/sources", form),
    onSuccess: () => {
      toast.success("Source added");
      qc.invalidateQueries({ queryKey: ["sources"] });
      setShowForm(false);
      setForm({ name: "", type: "indeed", gmail_account: "", credentials_file: "data/gmail_credentials.json", token_file: "data/gmail_token.json" });
    },
    onError: () => toast.error("Failed to add source"),
  });

  const toggle = useMutation({
    mutationFn: ({ id, is_active }: { id: string; is_active: boolean }) =>
      api.patch(`/sources/${id}`, { is_active }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["sources"] }),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.delete(`/sources/${id}`),
    onSuccess: () => { toast.success("Source removed"); qc.invalidateQueries({ queryKey: ["sources"] }); },
    onError: () => toast.error("Failed to remove source"),
  });

  const authorize = useMutation({
    mutationFn: (id: string) => api.post(`/sources/${id}/authorize`),
    onSuccess: () => {
      toast.success("OAuth completed — source is now authorized and active");
      qc.invalidateQueries({ queryKey: ["sources"] });
    },
    onError: (err: unknown) => {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? "OAuth failed";
      toast.error(msg);
    },
  });

  return (
    <div className="max-w-3xl space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Sources</h1>
        <button onClick={() => setShowForm(!showForm)}
          className="flex items-center gap-2 px-3 py-1.5 bg-brand text-white text-sm rounded-lg hover:bg-indigo-700">
          <PlusIcon className="w-4 h-4" /> Add Source
        </button>
      </div>

      {showForm && (
        <div className="bg-white border border-gray-200 rounded-xl p-5 space-y-4">
          <h2 className="font-semibold">New Source</h2>
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Name</label>
              <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="e.g. Indeed Alerts"
                className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-brand" />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Type</label>
              <select value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}
                className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-brand">
                {SOURCE_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Gmail Account</label>
              <input value={form.gmail_account} onChange={(e) => setForm({ ...form, gmail_account: e.target.value })}
                placeholder="alerts@gmail.com"
                className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-brand" />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Credentials File Path</label>
              <input value={form.credentials_file} onChange={(e) => setForm({ ...form, credentials_file: e.target.value })}
                placeholder="data/gmail_credentials.json"
                className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-brand" />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-600 mb-1">Token File Path</label>
              <input value={form.token_file} onChange={(e) => setForm({ ...form, token_file: e.target.value })}
                placeholder="data/gmail_token.json"
                className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-brand" />
            </div>
          </div>
          <div className="flex gap-2">
            <button onClick={() => create.mutate()} disabled={!form.name || !form.gmail_account || create.isPending}
              className="px-4 py-2 bg-brand text-white text-sm rounded-lg hover:bg-indigo-700 disabled:opacity-50">
              {create.isPending ? "Adding…" : "Add Source"}
            </button>
            <button onClick={() => setShowForm(false)} className="px-4 py-2 border border-gray-200 text-sm rounded-lg hover:bg-gray-50">Cancel</button>
          </div>
        </div>
      )}

      {isLoading ? (
        <div className="text-gray-400 text-sm">Loading…</div>
      ) : sources.length === 0 ? (
        <div className="bg-white border border-gray-200 rounded-xl p-8 text-center text-gray-400 text-sm">
          No sources yet. Add your first Gmail source above.
        </div>
      ) : (
        <div className="space-y-3">
          {sources.map((s) => (
            <div key={s.id} className={`bg-white border rounded-xl p-4 flex items-center justify-between ${!s.is_authorized ? "border-orange-200 bg-orange-50" : "border-gray-200"}`}>
              <div className="flex items-center gap-4">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-gray-900">{s.name}</span>
                    {s.is_authorized
                      ? <ShieldCheckIcon className="w-4 h-4 text-green-500" />
                      : <ShieldAlertIcon className="w-4 h-4 text-orange-400" />}
                  </div>
                  <div className="text-xs text-gray-500">{s.gmail_account} · <span className="capitalize">{s.type}</span></div>
                </div>
                {s.is_authorized ? (
                  <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${s.is_active ? "bg-green-100 text-green-700" : "bg-gray-100 text-gray-500"}`}>
                    {s.is_active ? "Active" : "Paused"}
                  </span>
                ) : (
                  <span className="px-2 py-0.5 rounded-full text-xs font-medium bg-orange-100 text-orange-700">
                    Not Authorized
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                {s.last_fetched_at && (
                  <span className="text-xs text-gray-400">
                    Last fetched {formatDistanceToNow(new Date(s.last_fetched_at), { addSuffix: true })}
                  </span>
                )}
                {!s.is_authorized ? (
                  <button
                    onClick={() => authorize.mutate(s.id)}
                    disabled={authorize.isPending}
                    className="flex items-center gap-1.5 px-3 py-1.5 bg-orange-500 text-white text-xs font-medium rounded-lg hover:bg-orange-600 disabled:opacity-60"
                  >
                    <ShieldCheckIcon className="w-3.5 h-3.5" />
                    {authorize.isPending ? "Opening browser…" : "Authorize Gmail"}
                  </button>
                ) : (
                  <button onClick={() => toggle.mutate({ id: s.id, is_active: !s.is_active })} className="p-1.5 rounded hover:bg-gray-100">
                    {s.is_active
                      ? <ToggleRightIcon className="w-5 h-5 text-green-500" />
                      : <ToggleLeftIcon className="w-5 h-5 text-gray-400" />}
                  </button>
                )}
                <button onClick={() => remove.mutate(s.id)} className="p-1.5 rounded hover:bg-red-50">
                  <TrashIcon className="w-4 h-4 text-red-400" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="bg-blue-50 border border-blue-200 rounded-xl p-4 text-sm text-blue-800 space-y-1">
        <p className="font-medium">How to add a Gmail source</p>
        <ol className="list-decimal ml-4 space-y-1 text-blue-700">
          <li>Go to Google Cloud Console → create a project → enable Gmail API</li>
          <li>Create OAuth2 credentials (Desktop app) → download JSON</li>
          <li>Save it to <code className="bg-blue-100 px-1 rounded">data/gmail_indeed_credentials.json</code> (or any path)</li>
          <li>Add the source above — first run will open a browser for OAuth consent</li>
        </ol>
      </div>
    </div>
  );
}
