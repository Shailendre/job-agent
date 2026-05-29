import axios from "axios";

const api = axios.create({ baseURL: "/api" });

export default api;

export type AppStatus =
  | "scraped"
  | "mock_applied"
  | "needs_revision"
  | "approved"
  | "submitted"
  | "failed"
  | "rejected";

export interface Application {
  id: string;
  job_url: string;
  job_title: string | null;
  company: string | null;
  location: string | null;
  status: AppStatus;
  source_id: string;
  source_name: string | null;
  source_type: string | null;
  email_subject: string | null;
  filled_form_data: Record<string, string> | null;
  cover_letter_content: string | null;
  screenshot_path: string | null;
  agent_notes: string | null;
  user_feedback: string | null;
  retry_count: number;
  created_at: string | null;
  updated_at: string | null;
  submitted_at: string | null;
  feedback_history?: { id: string; feedback: string; created_at: string }[];
}

export interface Source {
  id: string;
  name: string;
  type: string;
  gmail_account: string;
  credentials_file: string;
  is_active: boolean;
  is_authorized: boolean;
  last_fetched_at: string | null;
  created_at: string | null;
}

export const STATUS_LABELS: Record<AppStatus, string> = {
  scraped: "Scraped",
  mock_applied: "Pending Review",
  needs_revision: "Needs Revision",
  approved: "Approved",
  submitted: "Submitted",
  failed: "Failed",
  rejected: "Rejected",
};

export const STATUS_COLORS: Record<AppStatus, string> = {
  scraped: "bg-gray-100 text-gray-700",
  mock_applied: "bg-yellow-100 text-yellow-800",
  needs_revision: "bg-orange-100 text-orange-800",
  approved: "bg-blue-100 text-blue-800",
  submitted: "bg-green-100 text-green-800",
  failed: "bg-red-100 text-red-800",
  rejected: "bg-gray-200 text-gray-500",
};
