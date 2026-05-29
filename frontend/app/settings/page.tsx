"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, useEffect } from "react";
import { toast } from "sonner";
import { UploadIcon, SaveIcon, CheckCircleIcon } from "lucide-react";
import api from "@/lib/api";

export default function SettingsPage() {
  const qc = useQueryClient();
  const [profile, setProfile] = useState<Record<string, unknown>>({});
  const [skillsInput, setSkillsInput] = useState("");

  const { data: profileData, isLoading } = useQuery({
    queryKey: ["profile"],
    queryFn: () => api.get("/settings/profile").then((r) => r.data),
  });

  const { data: runConfig } = useQuery({
    queryKey: ["run-config"],
    queryFn: () => api.get("/settings/run-config").then((r) => r.data),
  });

  useEffect(() => {
    if (profileData) {
      setProfile(profileData);
      setSkillsInput((profileData.skills as string[] | undefined)?.join(", ") ?? "");
    }
  }, [profileData]);

  const saveProfile = useMutation({
    mutationFn: () =>
      api.put("/settings/profile", {
        ...profile,
        skills: skillsInput.split(",").map((s) => s.trim()).filter(Boolean),
      }),
    onSuccess: () => { toast.success("Profile saved"); qc.invalidateQueries({ queryKey: ["profile"] }); },
    onError: () => toast.error("Failed to save profile"),
  });

  const uploadResume = useMutation({
    mutationFn: (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      return api.post("/settings/resume", fd);
    },
    onSuccess: () => { toast.success("Resume uploaded"); qc.invalidateQueries({ queryKey: ["run-config"] }); },
    onError: () => toast.error("Failed to upload resume"),
  });

  const uploadCoverLetter = useMutation({
    mutationFn: (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      return api.post("/settings/cover-letter-template", fd);
    },
    onSuccess: () => { toast.success("Cover letter template uploaded"); qc.invalidateQueries({ queryKey: ["run-config"] }); },
    onError: () => toast.error("Failed to upload cover letter"),
  });

  const field = (key: string, label: string, placeholder?: string, type = "text") => (
    <div>
      <label className="block text-xs font-medium text-gray-600 mb-1">{label}</label>
      <input
        type={type}
        value={(profile[key] as string) ?? ""}
        onChange={(e) => setProfile({ ...profile, [key]: e.target.value })}
        placeholder={placeholder}
        className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-brand"
      />
    </div>
  );

  if (isLoading) return <div className="text-gray-400 text-sm">Loading…</div>;

  return (
    <div className="max-w-3xl space-y-8">
      <h1 className="text-xl font-semibold">Settings</h1>

      {/* Upload cards */}
      <div className="grid grid-cols-2 gap-4">
        <UploadCard
          title="Resume (PDF)"
          uploaded={runConfig?.resume_uploaded}
          accept=".pdf"
          onUpload={(f) => uploadResume.mutate(f)}
          loading={uploadResume.isPending}
        />
        <UploadCard
          title="Cover Letter Template"
          uploaded={runConfig?.cover_letter_uploaded}
          accept=".docx,.txt"
          onUpload={(f) => uploadCoverLetter.mutate(f)}
          loading={uploadCoverLetter.isPending}
          hint=".docx or .txt"
        />
      </div>

      {/* Profile form */}
      <div className="bg-white border border-gray-200 rounded-xl p-6 space-y-5">
        <h2 className="font-semibold">Your Profile</h2>

        <div className="grid grid-cols-2 gap-4">
          {field("name", "Full Name", "Jane Doe")}
          {field("email", "Email", "jane@example.com", "email")}
          {field("phone", "Phone", "+1 555 000 0000")}
          {field("location", "Location", "San Francisco, CA")}
          {field("current_title", "Current Title", "Senior Software Engineer")}
          {field("years_of_experience", "Years of Experience", "5")}
          {field("linkedin_url", "LinkedIn URL", "https://linkedin.com/in/...")}
          {field("github_url", "GitHub URL", "https://github.com/...")}
          {field("portfolio_url", "Portfolio URL")}
          {field("visa_status", "Visa / Work Authorization", "US Citizen / No sponsorship needed")}
          {field("salary_expectation", "Salary Expectation", "$150,000 – $180,000")}
          {field("notice_period", "Notice Period", "2 weeks")}
        </div>

        <div>
          <label className="block text-xs font-medium text-gray-600 mb-1">Preferred Work Type</label>
          <select
            value={(profile.preferred_work_type as string) ?? ""}
            onChange={(e) => setProfile({ ...profile, preferred_work_type: e.target.value })}
            className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-brand"
          >
            <option value="">Select…</option>
            <option value="remote">Remote</option>
            <option value="hybrid">Hybrid</option>
            <option value="onsite">On-site</option>
            <option value="any">Any</option>
          </select>
        </div>

        <div>
          <label className="block text-xs font-medium text-gray-600 mb-1">Skills (comma separated)</label>
          <input
            value={skillsInput}
            onChange={(e) => setSkillsInput(e.target.value)}
            placeholder="Python, React, TypeScript, AWS, Docker"
            className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-brand"
          />
        </div>

        <div>
          <label className="block text-xs font-medium text-gray-600 mb-1">Professional Summary</label>
          <textarea
            value={(profile.summary as string) ?? ""}
            onChange={(e) => setProfile({ ...profile, summary: e.target.value })}
            rows={4}
            placeholder="A brief professional summary used in cover letters and profile fields…"
            className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm resize-none focus:outline-none focus:ring-2 focus:ring-brand"
          />
        </div>

        <button
          onClick={() => saveProfile.mutate()}
          disabled={saveProfile.isPending}
          className="flex items-center gap-2 px-4 py-2 bg-brand text-white text-sm rounded-lg hover:bg-indigo-700 disabled:opacity-50"
        >
          <SaveIcon className="w-4 h-4" />
          {saveProfile.isPending ? "Saving…" : "Save Profile"}
        </button>
      </div>
    </div>
  );
}

function UploadCard({
  title,
  uploaded,
  accept,
  onUpload,
  loading,
  hint,
}: {
  title: string;
  uploaded?: boolean;
  accept: string;
  onUpload: (f: File) => void;
  loading?: boolean;
  hint?: string;
}) {
  return (
    <label className="bg-white border-2 border-dashed border-gray-200 rounded-xl p-5 flex flex-col items-center justify-center gap-2 cursor-pointer hover:border-brand transition-colors">
      {uploaded ? (
        <CheckCircleIcon className="w-8 h-8 text-green-500" />
      ) : (
        <UploadIcon className="w-8 h-8 text-gray-300" />
      )}
      <span className="font-medium text-sm text-gray-700">{title}</span>
      <span className="text-xs text-gray-400">{uploaded ? "Uploaded ✓ — click to replace" : `Click to upload${hint ? ` (${hint})` : ""}`}</span>
      {loading && <span className="text-xs text-brand">Uploading…</span>}
      <input
        type="file"
        accept={accept}
        className="hidden"
        onChange={(e) => { const f = e.target.files?.[0]; if (f) onUpload(f); }}
      />
    </label>
  );
}
