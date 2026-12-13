"use client";
import { useEffect, useState } from "react";
type Props = { active: boolean; label: string };

function rainbowHueForProgress(percent: number) {
  const stops = [0, 30, 60, 120, 240, 275, 285];
  const position = Math.min(100, Math.max(0, percent)) / 100 * (stops.length - 1);
  const index = Math.min(stops.length - 2, Math.floor(position));
  const fraction = position - index;
  return stops[index] + (stops[index + 1] - stops[index]) * fraction;
}
export default function ActionProgressBar({ active, label }: Props) {
  const [progress, setProgress] = useState(0);
  useEffect(() => {
    if (!active) { setProgress(0); return; }
    const startedAt = Date.now();
    setProgress(4);
    const timer = window.setInterval(() => {
      const elapsed = Date.now() - startedAt;
      setProgress(Math.min(94, Math.round(4 + 90 * (1 - Math.exp(-elapsed / 18000)))));
    }, 180);
    return () => window.clearInterval(timer);
  }, [active]);
  if (!active) return null;
  const hue = Math.round(rainbowHueForProgress(progress));
  return <div className="my-3 w-full" role="status" aria-live="polite">
    <div className="mb-1 flex items-center justify-between text-xs text-slate-300"><span>{label}</span><span className="tabular-nums">{progress}%</span></div>
    <div className="h-2 overflow-hidden rounded-full bg-slate-700"><div className="h-full rounded-full transition-[width,background-color] duration-200" style={{ width: progress + "%", backgroundColor: `hsl(${hue}, 100%, 50%)` }} /></div>
  </div>;
}