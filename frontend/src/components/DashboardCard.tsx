import Link from "next/link";
import type { ReactNode } from "react";

interface DashboardCardProps {
  title: string;
  value: string | number;
  description?: string;
  icon?: ReactNode;
  href?: string;
  className?: string;
  accent?: "blue" | "green" | "purple" | "orange" | "red";
}

const accentStyles = {
  blue: "bg-blue-500/10 text-blue-300 ring-blue-400/15",
  green: "bg-emerald-500/10 text-emerald-300 ring-emerald-400/15",
  purple: "bg-violet-500/10 text-violet-300 ring-violet-400/15",
  orange: "bg-orange-500/10 text-orange-300 ring-orange-400/15",
  red: "bg-rose-500/10 text-rose-300 ring-rose-400/15",
};

export default function DashboardCard({
  title, value, description, icon, href, className = "", accent = "blue",
}: DashboardCardProps) {
  const cardContent = (
    <div className={`eg-stat-card h-full ${href ? "transition duration-200 hover:-translate-y-1 hover:border-blue-400/40 hover:shadow-xl" : ""} ${className}`}>
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-slate-400">{title}</p>
          <p className="mt-3 break-words text-3xl font-extrabold tracking-tight text-white tabular-nums">{value}</p>
          {description && <p className="mt-2 text-xs leading-5 text-slate-400">{description}</p>}
        </div>
        {icon && <div className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ring-1 ${accentStyles[accent]}`} aria-hidden="true">{icon}</div>}
      </div>
      {href && <p className="mt-5 flex items-center gap-2 border-t border-white/10 pt-3 text-xs font-bold text-blue-300">View details <span aria-hidden="true">→</span></p>}
    </div>
  );
  return href ? <Link href={href} className="block h-full rounded-2xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500">{cardContent}</Link> : cardContent;
}
