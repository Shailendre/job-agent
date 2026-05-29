import clsx from "clsx";
import { AppStatus, STATUS_COLORS, STATUS_LABELS } from "@/lib/api";

export default function StatusBadge({ status }: { status: AppStatus }) {
  return (
    <span className={clsx("px-2 py-0.5 rounded-full text-xs font-medium", STATUS_COLORS[status])}>
      {STATUS_LABELS[status]}
    </span>
  );
}
