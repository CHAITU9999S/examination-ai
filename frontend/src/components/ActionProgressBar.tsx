"use client";
import { useEffect, useState } from "react";
type Props = { active: boolean; completed?: boolean; label?: string; progress?: number };
function rainbowHueForProgress(percent: number) {
  const stops = [0, 30, 60, 120, 240, 275, 285];
  const position = Math.min(100, Math.max(0, percent)) / 100 * (stops.length - 1);
  const index = Math.min(stops.length - 2, Math.floor(position));
  const fraction = position - index;
  return stops[index] + (stops[index + 1] - stops[index]) * fraction;
}
export default function ActionProgressBar({ active, completed = false, label = "Loading...", progress }: Props) {
  const [simulatedProgress, setSimulatedProgress] = useState(0);
  useEffect(() => {
    if (!active || progress !== undefined) {
      if (!active && !completed) setSimulatedProgress(0);
      return;
    }
    const startedAt = Date.now();
    setSimulatedProgress(1);
    const timer = window.setInterval(() => {
      const elapsed = Date.now() - startedAt;
      // Linear progression keeps every 10% interval at the same pace.
      // Hold at 99% until the operation actually succeeds.
      setSimulatedProgress(Math.min(99, Math.floor(1 + elapsed / 1000 * 9.8)));
    }, 100);
    return () => window.clearInterval(timer);
  }, [active, completed, progress]);
  if (!active && !completed) return null;
  const currentProgress = completed ? 100 : progress === undefined ? simulatedProgress : Math.min(99, Math.max(0, progress));
  const hue = Math.round(rainbowHueForProgress(currentProgress));
  return (
    <div className="my-3 w-full" role="status" aria-live="polite">
      <div className="mb-1 flex items-center justify-between text-xs text-slate-300">
        <span>{label}</span><span className="tabular-nums">{currentProgress}%</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-slate-700" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={currentProgress}>
        <div className="h-full rounded-full transition-[width,background-color] duration-200" style={{ width: currentProgress + "%", backgroundColor: `hsl(${hue}, 100%, 50%)` }} />
      </div>
    </div>
  );
}
