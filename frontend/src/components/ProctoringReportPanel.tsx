"use client";

import Image from "next/image";

import { useEffect, useState } from "react";
import { formatISTDateTime } from "@/lib/utils";
import { getRiskScoreStyle, getReviewTone, getReviewToneClass } from "@/lib/report-visuals";
import type { CSSProperties } from "react";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

type ProctorEvent = {
  event_id: number;
  event_type: string;
  description?: string | null;
  suspicion_points?: number | null;
  cumulative_suspicion_score?: number | null;
  created_at?: string | null;
  snapshot_data?: string | null;
};

type ProctoringHistory = {
  session_id: number;
  exam_title?: string;
  student_name?: string;
  session_status?: string;
  suspicion_score?: number;
  last_heartbeat_at?: string | null;
  last_heartbeat_signals?: {
    event_counts?: Record<string, number>;
    total_event_count?: number;
    tab_switch_count?: number;
    auto_flagged?: boolean;
    client_reported_monitoring_metrics?: {
      monitoring_seconds?: number;
      face_present_seconds?: number;
      multiple_face_seconds?: number;
      face_missing_seconds?: number;
      gaze_measured_seconds?: number;
      gaze_on_screen_seconds?: number;
      gaze_away_seconds?: number;
    };
  } | null;
  tab_switch_count?: number;
  tab_switch_threshold?: number | null;
  auto_flagged?: boolean;
  total_events?: number;
  event_counts?: Record<string, number>;
  events?: ProctorEvent[];
  webcam_snapshots_available?: boolean;
  integrity_decision?: { decision: "pass" | "disqualify"; reason?: string | null; decided_by_name?: string; decided_at?: string } | null;
  integrity_decision_history?: Array<{ decision: "pass" | "disqualify"; reason?: string | null; decided_by_name?: string; decided_at?: string }>;
};

function dateText(value?: string | null) {
  return formatISTDateTime(value, "Not available");
}

function pauseDurationText(events: ProctorEvent[], index: number): string {
  const event = events[index];
  const resumeType = event.event_type === "network_disconnect"
    ? "network_reconnected"
    : event.event_type === "manual_pause"
      ? "manual_resume"
      : null;
  if (!resumeType) return "";

  const resumeEvent = events.slice(index + 1).find(
    (candidate) => candidate.event_type === resumeType
  );
  if (!resumeEvent) return "Still paused";

  const startedAt = event.created_at ? Date.parse(event.created_at) : NaN;
  const resumedAt = resumeEvent.created_at ? Date.parse(resumeEvent.created_at) : NaN;
  if (!Number.isFinite(startedAt) || !Number.isFinite(resumedAt)) return "Not available";

  const totalSeconds = Math.max(0, Math.round((resumedAt - startedAt) / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) return `${hours}h ${minutes}m ${seconds}s`;
  if (minutes > 0) return `${minutes}m ${seconds}s`;
  return `${seconds}s`;
}

function Metric({ label, value, detail, valueStyle }: { label: string; value: string | number; detail?: string; valueStyle?: CSSProperties }) {
  return (
    <div className="rounded-xl bg-slate-800 p-4">
      <p className="text-xs text-slate-400">{label}</p>
      <p className="mt-1 inline-block rounded-md px-1.5 py-0.5 text-2xl font-bold tabular-nums" style={valueStyle}>{value}</p>
      {detail && <p className="mt-1 text-xs text-slate-500">{detail}</p>}
    </div>
  );
}

export default function ProctoringReportPanel({ sessionId, showCharts = true }: { sessionId: number | null | undefined; showCharts?: boolean }) {
  const [history, setHistory] = useState<ProctoringHistory | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [decisionReason, setDecisionReason] = useState("");
  const [decisionBusy, setDecisionBusy] = useState(false);
  const [decisionMessage, setDecisionMessage] = useState("");
  const [showAllReviews, setShowAllReviews] = useState(false);

  useEffect(() => {
    if (!sessionId || !Number.isInteger(sessionId) || sessionId <= 0) {
      setHistory(null);
      return;
    }
    let cancelled = false;
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      setError("Staff sign-in is required to view proctoring details.");
      return;
    }
    setLoading(true);
    setError("");
    fetch(`${API_URL}/exam-sessions/${sessionId}/proctoring/history`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    })
      .then(async (response) => {
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || "Unable to load proctoring details.");
        return data as ProctoringHistory;
      })
      .then((data) => {
        if (!cancelled) setHistory(data);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Unable to load proctoring details.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
  }, [sessionId]);

  if (!sessionId) {
    return (
      <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
        <h2 className="text-lg font-bold">AI Proctoring Report</h2>
        <p className="mt-2 text-sm text-slate-400">No examination session was created, so there are no individual proctoring records.</p>
      </section>
    );
  }

  const submitIntegrityDecision = async (decision: "pass" | "disqualify") => {
    if (!sessionId || decisionBusy) return;
    if (decision === "disqualify" && !decisionReason.trim()) {
      setError("Enter a reason before disqualifying this session.");
      return;
    }
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      setError("Staff sign-in is required to record an integrity decision.");
      return;
    }
    setDecisionBusy(true);
    setError("");
    setDecisionMessage("");
    try {
      const response = await fetch(`${API_URL}/exam-sessions/${sessionId}/proctoring/integrity-decision`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ decision, reason: decisionReason.trim() || null }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to record the integrity decision.");
      setHistory((current) => current ? {
        ...current,
        integrity_decision: data.integrity_decision,
        integrity_decision_history: data.integrity_decision_history,
      } : current);
      setDecisionReason("");
      setDecisionMessage("Integrity decision recorded. Marks and result publication remain unchanged.");
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : "Unable to record the integrity decision.");
    } finally {
      setDecisionBusy(false);
    }
  };

  const counts = history?.event_counts || history?.last_heartbeat_signals?.event_counts || {};
  const events = history?.events || [];
  const chronologicalEvents = [...events].sort((a, b) =>
    String(a.created_at || "").localeCompare(String(b.created_at || "")) || a.event_id - b.event_id
  );
  const reviewGroups = chronologicalEvents.reduce<Array<{ key: string; eventType: string; events: ProctorEvent[] }>>((groups, event) => {
    const descriptionKey = (event.description || "").trim().toLocaleLowerCase().replace(/\s+/g, " ");
    const previous = groups[groups.length - 1];
    const previousDescriptionKey = (previous?.events[previous.events.length - 1]?.description || "").trim().toLocaleLowerCase().replace(/\s+/g, " ");
    if (previous && previous.eventType === event.event_type && previousDescriptionKey === descriptionKey) {
      previous.events.push(event);
    } else {
      groups.push({ key: String(event.event_id), eventType: event.event_type, events: [event] });
    }
    return groups;
  }, []);
  const visibleReviewGroups = showAllReviews ? reviewGroups.slice().reverse() : reviewGroups.slice(-3).reverse();
  const suspicion = Number(history?.suspicion_score || 0);
  const sampled = history?.last_heartbeat_signals?.client_reported_monitoring_metrics;
  const percent = (part?: number, whole?: number) =>
    whole && whole > 0 && typeof part === "number" ? `${Math.round(part / whole * 1000) / 10}%` : "Not available";
  const eventBars = Object.entries(counts).filter(([, value]) => typeof value === "number" && value > 0).map(([label, value]) => ({ label: label.replaceAll("_", " "), value: Number(value) }));
  const sampledBars = [
    { label: "Face present", value: Number(sampled?.face_present_seconds || 0) },
    { label: "Multiple faces", value: Number(sampled?.multiple_face_seconds || 0) },
    { label: "Face missing", value: Number(sampled?.face_missing_seconds || 0) },
    { label: "Gaze on screen", value: Number(sampled?.gaze_on_screen_seconds || 0) },
    { label: "Gaze away", value: Number(sampled?.gaze_away_seconds || 0) },
  ].filter((item) => item.value > 0);
  const metrics = [
    { label: "Single face present", value: percent(sampled?.face_present_seconds, sampled?.monitoring_seconds) },
    { label: "Gaze on screen", value: percent(sampled?.gaze_on_screen_seconds, sampled?.gaze_measured_seconds) },
    { label: "Monitoring sampled", value: sampled?.monitoring_seconds ? `${sampled.monitoring_seconds}s` : "Not available" },
    { label: "Tab switches", value: counts.tab_switch ?? history?.tab_switch_count ?? 0 },
    { label: "Face not detected", value: counts.face_not_detected ?? 0 },
    { label: "Multiple faces", value: counts.multiple_faces ?? 0 },
    { label: "Gaze away", value: counts.gaze_away ?? 0 },
    { label: "Window lost focus", value: counts.window_blur ?? 0 },
    { label: "Webcam errors", value: counts.webcam_error ?? 0 },
  ];

  return (
    <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold">AI Proctoring Report</h2>
          <p className="mt-1 text-sm text-slate-400">Session #{sessionId} · Server-recorded signals and event history</p>
        </div>
        {history && (
          <span className={`rounded-full px-3 py-1 text-xs font-semibold ${suspicion > 60 ? "bg-red-500/15 text-red-300" : suspicion >= 50 ? "bg-amber-500/15 text-amber-300" : "bg-emerald-500/15 text-emerald-300"}`}>
            {suspicion.toFixed(0)} / 100 suspicion
          </span>
        )}
      </div>

      {loading && <p className="mt-4 text-sm text-slate-400">Loading proctoring report...</p>}
      {error && <p role="alert" className="mt-4 rounded-lg border border-red-500/20 bg-red-500/10 p-3 text-sm text-red-300">{error}</p>}

      {history && (
        <>
          <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Metric label="Suspicion score" value={`${suspicion.toFixed(0)} / 100`} valueStyle={getRiskScoreStyle(suspicion, 100)} detail={suspicion > 60 ? "High suspicion (>60)" : "Score recorded by the server"} />
            <Metric label="Total recorded events" value={history.total_events ?? events.length} />
            <Metric label="Tab-switch threshold" value={history.tab_switch_threshold ?? "Not configured"} detail={history.auto_flagged ? "Automatic tab-switch flag triggered" : "No automatic tab-switch flag"} />
            {metrics.map((metric) => <Metric key={metric.label} label={metric.label} value={metric.value} />)}
          </div>

          {showCharts && (
          <div className="mt-5 grid gap-4 lg:grid-cols-2">
            <section className="rounded-xl border border-white/10 bg-slate-800/60 p-4">
              <h3 className="font-semibold text-white">Proctoring event activity</h3><p className="mt-1 text-xs text-slate-400">Recorded event counts for this session only.</p>
              {eventBars.length ? <div className="mt-4 space-y-3">{eventBars.map((item) => { const max = Math.max(...eventBars.map((bar) => bar.value), 1); return <div key={item.label}><div className="mb-1 flex justify-between gap-3 text-xs"><span className="capitalize text-slate-300">{item.label}</span><strong className="tabular-nums text-white">{item.value}</strong></div><div className="h-2.5 overflow-hidden rounded-full bg-slate-700"><div className="h-full rounded-full bg-cyan-400" style={{ width: (Math.max(3, item.value / max * 100)) + "%" }} /></div></div>; })}</div> : <p className="mt-4 text-sm text-slate-400">No event-count data was recorded.</p>}
            </section>
            <section className="rounded-xl border border-white/10 bg-slate-800/60 p-4">
              <h3 className="font-semibold text-white">Face and gaze activity</h3><p className="mt-1 text-xs text-slate-400">Browser monitoring samples reported for this session.</p>
              {sampledBars.length ? <div className="mt-4 space-y-3">{sampledBars.map((item) => { const max = Math.max(...sampledBars.map((bar) => bar.value), 1); return <div key={item.label}><div className="mb-1 flex justify-between gap-3 text-xs"><span className="text-slate-300">{item.label}</span><strong className="tabular-nums text-white">{item.value}s</strong></div><div className="h-2.5 overflow-hidden rounded-full bg-slate-700"><div className="h-full rounded-full bg-emerald-400" style={{ width: (Math.max(3, item.value / max * 100)) + "%" }} /></div></div>; })}</div> : <p className="mt-4 text-sm text-slate-400">No face/gaze monitoring sample data was recorded.</p>}
            </section>
          </div>
          )}
          <div className="mt-4 rounded-xl bg-slate-800/70 p-4 text-sm text-slate-300">
            <p>Last heartbeat: {dateText(history.last_heartbeat_at)}</p>
            <p className="mt-1">Session status: {(history.session_status || "unknown").replaceAll("_", " ")}</p>
            <p className="mt-1">Automatic flag: {history.auto_flagged ? "Yes" : "No"}</p>
            <p className="mt-1">Event-triggered snapshots: {history.webcam_snapshots_available ? "Available for review" : "None recorded"}</p>
          </div>

          <section className="mt-6 rounded-xl border border-white/10 bg-slate-800/70 p-4">
            <h3 className="font-semibold">Examiner integrity decision</h3>
            {history.integrity_decision ? (
              <div className={`mt-2 rounded-lg border p-3 text-sm ${getReviewToneClass(history.integrity_decision.decision === "disqualify" ? "negative" : "positive")}`}>
                <p className={history.integrity_decision.decision === "disqualify" ? "font-semibold text-red-300" : "font-semibold text-emerald-300"}>
                  {history.integrity_decision.decision === "disqualify" ? "Session disqualified" : "Integrity passed"}
                </p>
                {history.integrity_decision.reason && <p className="mt-1 text-slate-300">Reason: {history.integrity_decision.reason}</p>}
                <p className="mt-1 text-xs text-slate-500">Recorded by {history.integrity_decision.decided_by_name || "staff"} · {dateText(history.integrity_decision.decided_at)}</p>
              </div>
            ) : <p className="mt-2 text-sm text-slate-400">No integrity decision has been recorded.</p>}
            {!!history.integrity_decision_history?.length && (
              <div className="mt-3 space-y-2">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">Decision audit history</p>
                {history.integrity_decision_history.map((item, index) => (
                  <div key={`${item.decided_at || "decision"}-${index}`} className={`rounded-lg border p-3 text-xs ${getReviewToneClass(item.decision === "disqualify" ? "negative" : "positive")}`}>
                    <p className={item.decision === "disqualify" ? "font-semibold text-red-300" : "font-semibold text-emerald-300"}>{item.decision === "disqualify" ? "Disqualified" : "Passed"} · {item.decided_by_name || "Staff"}</p>
                    {item.reason && <p className="mt-1 text-slate-300">{item.reason}</p>}
                    <p className="mt-1 text-slate-500">{dateText(item.decided_at)}</p>
                  </div>
                ))}
              </div>
            )}
            {history.session_status !== "in_progress" && (
              <>
                <label className="mt-3 block text-xs text-slate-400" htmlFor={`integrity-reason-${sessionId}`}>Decision reason (required for disqualification)</label>
                <textarea id={`integrity-reason-${sessionId}`} value={decisionReason} onChange={(event) => setDecisionReason(event.target.value)} maxLength={2000} rows={2} className="mt-1 w-full rounded-lg border border-white/10 bg-slate-900 p-3 text-sm text-white" placeholder="Enter the reason or review notes..." />
                <div className="mt-3 flex flex-wrap gap-2">
                  <button type="button" disabled={decisionBusy} onClick={() => void submitIntegrityDecision("pass")} className="inline-flex items-center justify-center rounded-xl border border-emerald-400/30 bg-gradient-to-r from-emerald-700 to-emerald-600 px-4 py-2.5 text-sm font-semibold text-white shadow-md shadow-emerald-950/30 transition hover:from-emerald-600 hover:to-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-300/60 disabled:cursor-not-allowed disabled:opacity-50">Mark integrity passed</button>
                  <button type="button" disabled={decisionBusy || !decisionReason.trim()} onClick={() => void submitIntegrityDecision("disqualify")} className="inline-flex items-center justify-center rounded-xl border border-rose-400/30 bg-gradient-to-r from-rose-800 to-rose-700 px-4 py-2.5 text-sm font-semibold text-white shadow-md shadow-rose-950/30 transition hover:from-rose-700 hover:to-rose-600 focus:outline-none focus:ring-2 focus:ring-rose-300/60 disabled:cursor-not-allowed disabled:opacity-50">Disqualify session</button>
                </div>
                <p className="mt-2 text-xs text-slate-500">The decision is auditable. A disqualified session cannot have its result published; a passed session continues through the existing examiner grading and result-publication workflow. Awarded marks are not changed.</p>
              </>
            )}
            {decisionMessage && <p role="status" className="mt-2 text-sm text-emerald-300">{decisionMessage}</p>}
          </section>

          <section className="mt-6 rounded-xl border border-cyan-400/20 bg-slate-800/50 p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="font-semibold text-white">Proctoring review summaries</h3>
                <p className="mt-1 text-xs text-slate-400">Consecutive matching events are grouped into one review with a time range.</p>
              </div>
              <span className="rounded-full bg-cyan-400/10 px-3 py-1 text-xs font-semibold text-cyan-200">{reviewGroups.length} review(s)</span>
            </div>
            {reviewGroups.length === 0 ? (
              <p className="mt-3 text-sm text-slate-400">No proctoring review summaries are available.</p>
            ) : (
              <>
                <div className="mt-3 space-y-3">
                  {visibleReviewGroups.map((group) => {
                    const first = group.events[0];
                    const last = group.events[group.events.length - 1];
                    const descriptions = Array.from(new Set(group.events.map((item) => item.description?.trim()).filter((value): value is string => Boolean(value))));
                    const range = group.events.length > 1
                      ? `From ${dateText(first.created_at)} to ${dateText(last.created_at)}`
                      : dateText(first.created_at);
                    return (
                      <article key={group.key} className={`rounded-lg border p-3 ${getReviewToneClass(getReviewTone(group.eventType, first.description))}`}>
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <p className="font-semibold capitalize text-white">{group.eventType.replaceAll("_", " ")}</p>
                          <span className="rounded-full bg-slate-950/50 px-2.5 py-1 text-xs font-semibold text-cyan-100">{group.events.length} event(s)</span>
                        </div>
                        <p className="mt-2 text-xs font-medium text-slate-300">{range}</p>
                        {descriptions.map((description) => <p key={description} className="mt-2 text-sm text-slate-200">{description}</p>)}
                        <p className="mt-2 text-xs text-slate-400">Total suspicion points: {group.events.reduce((sum, item) => sum + Number(item.suspicion_points || 0), 0)} · Latest cumulative score: {last.cumulative_suspicion_score ?? 0}</p>
                      </article>
                    );
                  })}
                </div>
                {reviewGroups.length > 3 && (
                  <button type="button" onClick={() => setShowAllReviews((value) => !value)} className="mt-4 rounded-lg border border-cyan-300/30 bg-cyan-500/10 px-4 py-2 text-sm font-semibold text-cyan-100 transition hover:bg-cyan-500/20">
                    {showAllReviews ? "Show latest 3 reviews" : `View all ${reviewGroups.length} reviews`}
                  </button>
                )}
              </>
            )}
          </section>

          <h3 className="mt-6 font-semibold">Recorded proctoring events</h3>
          {events.length === 0 ? (
            <p className="mt-2 text-sm text-slate-400">No individual violation events were recorded for this session.</p>
          ) : (
            <div className="mt-3 max-h-96 space-y-2 overflow-y-auto">
              {chronologicalEvents.slice().reverse().map((event, index) => {
                const chronologicalIndex = chronologicalEvents.findIndex((item) => item.event_id === event.event_id);
                return (
                  <article key={event.event_id} className={`rounded-lg border p-3 ${getReviewToneClass(getReviewTone(event.event_type, event.description))}`}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-sm font-semibold capitalize">{event.event_type.replaceAll("_", " ")}</p>
                      <time className="text-xs text-slate-500">{dateText(event.created_at)}</time>
                    </div>
                    <p className={`mt-2 rounded-lg border p-3 text-sm ${getReviewToneClass(getReviewTone(event.event_type, event.description))}`}>{event.description || "No additional description."}</p>
                    {(event.event_type === "network_disconnect" || event.event_type === "manual_pause") && (
                      <p className="mt-1 text-xs font-medium text-amber-200">Pause duration: {pauseDurationText(chronologicalEvents, chronologicalIndex)}</p>
                    )}
                    <p className="mt-1 text-xs text-slate-500">Points: {event.suspicion_points ?? 0} · Cumulative score: {event.cumulative_suspicion_score ?? 0}</p>
                    {event.snapshot_data && (
                      <div className="mt-3">
                        <p className="mb-2 text-xs font-semibold text-amber-200">Event-triggered evidence snapshot</p>
                        <Image src={event.snapshot_data} alt={`Webcam evidence for ${event.event_type.replaceAll("_", " ")} event`} width={320} height={240} unoptimized className="max-h-60 w-auto rounded-lg border border-white/10 object-contain" />
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}

          <p className="mt-4 rounded-lg border border-blue-400/20 bg-blue-500/5 p-3 text-xs text-slate-400">
            Only low-resolution snapshots captured when multiple faces or gaze-away events are detected are stored (maximum eight per session). Continuous video and routine camera frames are never uploaded. Face/gaze percentages are browser-side detector estimates from one-second samples; they are indicative and not tamper-proof proof of candidate conduct.
          </p>
        </>
      )}
    </section>
  );
}
