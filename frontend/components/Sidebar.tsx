"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { BriefcaseIcon, DatabaseIcon, SettingsIcon, PlayIcon, ZapIcon } from "lucide-react";
import clsx from "clsx";
import { useMutation } from "@tanstack/react-query";
import api from "@/lib/api";
import { toast } from "sonner";

const NAV = [
  { href: "/applications", label: "Applications", icon: BriefcaseIcon },
  { href: "/sources", label: "Sources", icon: DatabaseIcon },
  { href: "/settings", label: "Settings", icon: SettingsIcon },
];

export default function Sidebar() {
  const path = usePathname();

  const runPipeline = useMutation({
    mutationFn: () => api.post("/pipeline/run"),
    onSuccess: () => toast.success("Pipeline started — checking emails now"),
    onError: () => toast.error("Failed to start pipeline"),
  });

  return (
    <aside className="w-56 bg-white border-r border-gray-200 flex flex-col">
      <div className="p-5 border-b border-gray-200">
        <div className="flex items-center gap-2">
          <ZapIcon className="w-5 h-5 text-brand" />
          <span className="font-bold text-gray-900">Job Agent</span>
        </div>
      </div>

      <nav className="flex-1 p-3 space-y-1">
        {NAV.map(({ href, label, icon: Icon }) => (
          <Link
            key={href}
            href={href}
            className={clsx(
              "flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors",
              path.startsWith(href)
                ? "bg-indigo-50 text-brand"
                : "text-gray-600 hover:bg-gray-100"
            )}
          >
            <Icon className="w-4 h-4" />
            {label}
          </Link>
        ))}
      </nav>

      <div className="p-3 border-t border-gray-200">
        <button
          onClick={() => runPipeline.mutate()}
          disabled={runPipeline.isPending}
          className="w-full flex items-center justify-center gap-2 px-3 py-2 bg-brand text-white text-sm font-medium rounded-lg hover:bg-indigo-700 disabled:opacity-60 transition-colors"
        >
          <PlayIcon className="w-4 h-4" />
          {runPipeline.isPending ? "Running…" : "Run Now"}
        </button>
      </div>
    </aside>
  );
}
