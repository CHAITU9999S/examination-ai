import type { CSSProperties } from "react";

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

function mix(start: number, end: number, amount: number): number {
  return Math.round(start + (end - start) * amount);
}

/** Dark red at zero, transitioning proportionally to dark green at the maximum. */
export function getExactScoreStyle(score: number | null | undefined, maximum: number | null | undefined): CSSProperties {
  if (score == null || maximum == null || !Number.isFinite(score) || !Number.isFinite(maximum) || maximum <= 0) return {};
  const progress = clamp(score / maximum, 0, 1);
  const red = [105, 32, 42];
  const green = [20, 83, 45];
  const rgb = red.map((value, index) => mix(value, green[index], progress));
  const foreground = progress > 0.55 ? "#dcfce7" : "#fee2e2";
  return {
    color: foreground,
    backgroundColor: `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, 0.28)`,
    border: `1px solid rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, 0.85)`,
    borderRadius: "0.5rem",
    padding: "0.15rem 0.45rem",
    display: "inline-block",
    fontVariantNumeric: "tabular-nums",
  };
}

/** Risk/suspicion scores use the inverse scale: green at zero, red at the maximum. */
export function getRiskScoreStyle(score: number | null | undefined, maximum: number | null | undefined): CSSProperties {
  if (score == null || maximum == null || !Number.isFinite(score) || !Number.isFinite(maximum) || maximum <= 0) return {};
  const progress = clamp(score / maximum, 0, 1);
  const green = [20, 83, 45];
  const red = [105, 32, 42];
  const rgb = green.map((value, index) => mix(value, red[index], progress));
  return {
    color: progress < 0.45 ? "#dcfce7" : "#fee2e2",
    backgroundColor: `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, 0.28)`,
    border: `1px solid rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, 0.85)`,
    borderRadius: "0.5rem",
    padding: "0.15rem 0.45rem",
    display: "inline-block",
    fontVariantNumeric: "tabular-nums",
  };
}

export type ReviewTone = "positive" | "negative" | "neutral";

/** Classify recorded review/event context without changing the stored review text. */
export function getReviewTone(...values: Array<string | null | undefined>): ReviewTone {
  const text = values.filter(Boolean).join(" ").toLowerCase().replaceAll("_", " ");

  if (/suspicious|disqualif|blocked|failed|failure|not resumed|still paused|face not detected|multiple faces|gaze away|tab switch|window blur|context menu attempt|copy attempt|cut attempt|paste attempt|text selection attempt|critical|rejected|denied|exceeded|limit reached|violation|unresolved/.test(text)) return "negative";
  if (/resumed|reconnected|restored|successful|success|passed|approved|verified|cleared|healthy|normal operation|no issue|within limits|no suspicious/.test(text)) return "positive";

  // Network interruptions and manual pauses are operational events, not misconduct by themselves.
  if (/network|server|connection|manual pause|student initiated pause|paused|pause/.test(text)) return "neutral";
  return "neutral";
}

export function getReviewToneClass(tone: ReviewTone): string {
  if (tone === "positive") return "border-emerald-400/35 bg-emerald-950/35 text-emerald-100";
  if (tone === "negative") return "border-rose-400/35 bg-rose-950/35 text-rose-100";
  return "border-slate-600/50 bg-slate-800/70 text-slate-200";
}
