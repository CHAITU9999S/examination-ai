"use client";
import type { CSSProperties } from "react";
import { formatISTDateTime } from "@/lib/utils";
import { getExactScoreStyle } from "@/lib/report-visuals";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type HistoryItem={evaluation_number:number;marks:number;created_at?:string|null};
type QuestionReview={
 question_id:number;question_order:number;question_text:string;question_image_url?:string|null;expected_answer_image_url?:string|null;question_type:string;difficulty:string;
 maximum_marks:number;negative_marks?:number|null;expected_answer?:string|null;model_answer_text?:string|null;
 options:Array<{id:number;option_text:string;is_correct:boolean}>;
 answer_id:number|null;answer_text?:string|null;selected_options?:string[];answer_image_url?:string|null;
 ai_suggested_marks?:number|null;ai_justification?:string|null;ai_matched_points?:string[];ai_missed_points?:string[];awarded_marks?:number|null;
 evaluation_count:number;evaluation_history:HistoryItem[];examiner_feedback?:string|null;is_objective:boolean;
};
type ReviewData={session_id:number;exam_id:number;exam_title:string;mark_revision_count?:number;mark_revisions_remaining?:number;mark_revision_history?:Array<{revision_number:number;revision_type:string;marks_snapshot:Array<{question_id:number;maximum_marks:number|null;awarded_marks:number|null}>;changed_by:number;created_at:string}>;subject?:string|null;exam_details?:{duration_minutes?:number|null;total_questions?:number|null;total_marks?:number|null;negative_marking_enabled?:boolean|null;proctoring_enabled?:boolean|null;max_tab_switch_warnings?:number|null;start_time?:string|null;end_time?:string|null;creator_name?:string|null};positive_marks_earned?:number|null;negative_marks_deducted?:number|null;maximum_positive_marks?:number|null;configured_negative_marks?:number|null;evaluated_questions?:number|null;correct_questions?:number|null;wrong_questions?:number|null;partially_correct_questions?:number|null;creator_name?:string|null;creator_role?:string|null;assigned_by_name?:string|null;assigned_by_role?:string|null;student_id:number;student_name:string;department?:string|null;session_status:string;started_at?:string|null;submitted_at?:string|null;face_photo_url?:string|null;result_published:boolean;result_obtained_marks?:number|null;result_total_marks?:number|null;result_grade?:string|null;questions:QuestionReview[]};
function dateText(value?:string|null){return formatISTDateTime(value, "—");}
function getAnswerScoreStyle(awarded:number|null|undefined,maximum:number,negative:number|null|undefined):CSSProperties{
 if(awarded===null||awarded===undefined)return {backgroundColor:"#1b2938",borderColor:"#526273",color:"#edf3f7"};
 const minimum=-Math.abs(Number(negative??0));
 const range=Math.max(0.0001,Number(maximum)-minimum);
 const ratio=Math.max(0,Math.min(1,(Number(awarded)-minimum)/range));
 const start=[105,32,42],end=[20,83,45];
 const rgb=start.map((value,index)=>Math.round(value+(end[index]-value)*ratio));
 return {backgroundColor:`rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`,borderColor:ratio<0.5?"rgba(248,113,113,.55)":"rgba(74,222,128,.55)",color:"#f8fafc"};
}

function SessionEvaluationPageContent(){
 const params=useParams<{examId:string;sessionId:string}>();
 const router=useRouter();const search=useSearchParams();
 const examId=String(params.examId||"");const sessionId=String(params.sessionId||"");
 const [viewerRole,setViewerRole]=useState<"admin"|"examiner"|null>(null);
 const readOnly=search.get("view")==="1"||viewerRole!=="examiner";
 const dashboardHref=viewerRole==="examiner"?"/examiner/dashboard":"/admin/dashboard";
 useEffect(()=>{
  let cancelled=false;
  const token=localStorage.getItem("examguard_access_token");
  if(!token){router.replace("/login");return;}
  fetch(`${API_URL}/users/me`,{headers:{Authorization:`Bearer ${token}`},cache:"no-store"})
   .then(response=>response.ok?response.json():null)
   .then(profile=>{
    if(cancelled)return;
    if(profile?.role==="admin"||profile?.role==="examiner")setViewerRole(profile.role);
    else if(profile)router.replace("/login");
   })
   .catch(()=>{if(!cancelled)setViewerRole(null);});
  return()=>{cancelled=true;};
 },[router]);
 const requestedReturnTo=search.get("return_to");
 const focusedEvaluation=search.get("evaluate")==="1";
 const safeAdminReturn=readOnly&&requestedReturnTo&&requestedReturnTo.startsWith("/admin/")&&!requestedReturnTo.startsWith("//");
 const safeExaminerReturn=!!requestedReturnTo&&!requestedReturnTo.startsWith("//")&&(requestedReturnTo==="/examiner/results"||(!readOnly&&requestedReturnTo.startsWith("/examiner/student-tracking/")));
 const previousHref=safeAdminReturn||safeExaminerReturn
  ? requestedReturnTo!
  : readOnly? `/admin/exams/${examId}` : `/staff/manage-exams/${examId}`;
 const [data,setData]=useState<ReviewData|null>(null);const [index,setIndex]=useState(0);
 const [marks,setMarks]=useState("");const [feedback,setFeedback]=useState("");const [grade,setGrade]=useState("");
 const [photo,setPhoto]=useState("");const [questionImage,setQuestionImage]=useState("");const [expectedAnswerImage,setExpectedAnswerImage]=useState("");const [answerImage,setAnswerImage]=useState("");const [suggestion,setSuggestion]=useState<{suggested_marks:number;justification:string;matched_points?:string[];missed_points?:string[]}|null>(null);
 const [loading,setLoading]=useState(true);const [working,setWorking]=useState(false);const [error,setError]=useState("");const [message,setMessage]=useState("");
 const headers=()=>{const token=localStorage.getItem("examguard_access_token");if(!token){router.replace("/login");return null;}return {Authorization:`Bearer ${token}`,"Content-Type":"application/json"};};
 const load=useCallback(async(quiet=false)=>{
  if(!quiet)setLoading(true);setError("");
  try{const h=headers();if(!h)return;const response=await fetch(`${API_URL}/grading/sessions/${sessionId}/review`,{headers:h,cache:"no-store"});const result=await response.json().catch(()=>({}));if(!response.ok)throw new Error(result.detail||"Unable to load student answers.");setData(result);setGrade(result.result_grade||"");}
  catch(err){setError(err instanceof Error?err.message:"Unable to load evaluation.");}
  finally{if(!quiet)setLoading(false);}
 },[sessionId]);
 useEffect(()=>{void load();},[load]);
 useEffect(()=>{
  const refresh=()=>{if(document.visibilityState==="visible")void load(true);};
  const timer=window.setInterval(refresh,5000);
  window.addEventListener("focus",refresh);
  return()=>{window.clearInterval(timer);window.removeEventListener("focus",refresh);};
 },[load]);
 const current=data?.questions[index]||null;
 useEffect(()=>{
  if(!data?.face_photo_url){setPhoto("");return;}
  let cancelled=false;let objectUrl:string|null=null;const token=localStorage.getItem("examguard_access_token");if(!token)return;
  fetch(API_URL+data.face_photo_url,{headers:{Authorization:`Bearer ${token}`},cache:"no-store"}).then(r=>{if(!r.ok)throw new Error("Photo unavailable");return r.blob();}).then(blob=>{objectUrl=URL.createObjectURL(blob);if(!cancelled)setPhoto(objectUrl);else URL.revokeObjectURL(objectUrl);}).catch(()=>{if(!cancelled)setPhoto("");});
  return()=>{cancelled=true;if(objectUrl)URL.revokeObjectURL(objectUrl);};
 },[data?.face_photo_url]);
 useEffect(()=>{setMarks(current?.awarded_marks!==null&&current?.awarded_marks!==undefined?String(current.awarded_marks):current?.ai_suggested_marks!==null&&current?.ai_suggested_marks!==undefined?String(current.ai_suggested_marks):"");setFeedback(current?.examiner_feedback||"");setSuggestion(current?.ai_suggested_marks!==null&&current?.ai_suggested_marks!==undefined?{suggested_marks:current.ai_suggested_marks,justification:current.ai_justification||"Saved AI suggestion",matched_points:current.ai_matched_points||[],missed_points:current.ai_missed_points||[]}:null);setError("");setMessage("");},[current?.answer_id,current?.awarded_marks,current?.ai_suggested_marks,current?.examiner_feedback]);
 useEffect(()=>{
  if(!current?.question_image_url){setQuestionImage("");return;}
  let cancelled=false;let objectUrl:string|null=null;const token=localStorage.getItem("examguard_access_token");if(!token)return;
  fetch(API_URL+current.question_image_url,{headers:{Authorization:`Bearer ${token}`},cache:"no-store"}).then(r=>{if(!r.ok)throw new Error("Question image unavailable");return r.blob();}).then(blob=>{objectUrl=URL.createObjectURL(blob);if(!cancelled)setQuestionImage(objectUrl);else URL.revokeObjectURL(objectUrl);}).catch(()=>{if(!cancelled)setQuestionImage("");});
  return()=>{cancelled=true;if(objectUrl)URL.revokeObjectURL(objectUrl);};
 },[current?.question_image_url]);
 useEffect(()=>{
  if(!current?.expected_answer_image_url){setExpectedAnswerImage("");return;}
  let cancelled=false;let objectUrl:string|null=null;const token=localStorage.getItem("examguard_access_token");if(!token)return;
  fetch(API_URL+current.expected_answer_image_url,{headers:{Authorization:`Bearer ${token}`},cache:"no-store"}).then(r=>{if(!r.ok)throw new Error("Expected answer image unavailable");return r.blob();}).then(blob=>{objectUrl=URL.createObjectURL(blob);if(!cancelled)setExpectedAnswerImage(objectUrl);else URL.revokeObjectURL(objectUrl);}).catch(()=>{if(!cancelled)setExpectedAnswerImage("");});
  return()=>{cancelled=true;if(objectUrl)URL.revokeObjectURL(objectUrl);};
 },[current?.expected_answer_image_url]);
 useEffect(()=>{
  if(!current?.answer_image_url){setAnswerImage("");return;}
  let cancelled=false;let objectUrl:string|null=null;const token=localStorage.getItem("examguard_access_token");if(!token)return;
  fetch(API_URL+current.answer_image_url,{headers:{Authorization:`Bearer ${token}`},cache:"no-store"}).then(r=>{if(!r.ok)throw new Error("Unable to load answer image");return r.blob();}).then(blob=>{objectUrl=URL.createObjectURL(blob);if(!cancelled)setAnswerImage(objectUrl);else URL.revokeObjectURL(objectUrl);}).catch(()=>{if(!cancelled)setAnswerImage("");});
  return()=>{cancelled=true;if(objectUrl)URL.revokeObjectURL(objectUrl);};
 },[current?.answer_image_url]);

 async function requestSuggestion(){
  if(!current?.answer_id||readOnly)return;setWorking(true);setError("");setMessage("");
  try{const h=headers();if(!h)return;const response=await fetch(`${API_URL}/grading/answers/${current.answer_id}/ai-suggestion`,{method:"POST",headers:h});const result=await response.json().catch(()=>({}));if(!response.ok)throw new Error(result.detail||"Unable to generate AI suggestion.");setSuggestion(result);setMarks(String(result.suggested_marks));}
  catch(err){setError(err instanceof Error?err.message:"AI suggestion failed.");}finally{setWorking(false);}
 }
 async function saveMarks(){
  if(!current?.answer_id||readOnly)return;const value=Number(marks);if(marks.trim()===""||!Number.isFinite(value)||value<0||value>current.maximum_marks){setError(`Enter marks between 0 and ${current.maximum_marks}.`);return;}
  setWorking(true);setError("");setMessage("");
  try{const h=headers();if(!h)return;const response=await fetch(`${API_URL}/grading/answers/${current.answer_id}/grade`,{method:"POST",headers:h,body:JSON.stringify({awarded_marks:value,examiner_feedback:feedback.trim()||null})});const result=await response.json().catch(()=>({}));if(!response.ok)throw new Error(result.detail||"Unable to save marks.");setMessage("Marks saved. The latest evaluation will be used for the student's result.");await load();}
  catch(err){setError(err instanceof Error?err.message:"Unable to save marks.");}finally{setWorking(false);}
 }
 async function publishResult(){
  if(readOnly||!data)return;setWorking(true);setError("");setMessage("");
  try{const h=headers();if(!h)return;const response=await fetch(`${API_URL}/grading/sessions/${sessionId}/publish`,{method:"POST",headers:h,body:JSON.stringify({grade:grade.trim()||null})});const result=await response.json().catch(()=>({}));if(!response.ok)throw new Error(result.detail||"Unable to publish result.");setMessage(result.published?"Results published to the eligible student group together.":"Evaluation is complete. Student publication is waiting for the cohort completion and timing rules.");await load();}
  catch(err){setError(err instanceof Error?err.message:"Unable to publish result.");}finally{setWorking(false);}
 }
 if(loading)return <main className="min-h-screen bg-slate-950 p-10 text-center text-slate-300">Loading student evaluation...</main>;
 if(!data)return <main className="min-h-screen bg-slate-950 p-10 text-white"><p>{error||"Evaluation unavailable."}</p><Link href={previousHref} className="mt-4 inline-block text-cyan-300">← Previous Section</Link></main>;
 const question=current;
 const allQuestionsEvaluated=Boolean(data.questions.length>0&&data.questions.every(item=>item.is_objective||(item.awarded_marks!==null&&item.awarded_marks!==undefined)));
 const resultPercentage=data.result_total_marks!==null&&data.result_total_marks!==undefined&&Number(data.result_total_marks)>0&&data.result_obtained_marks!==null&&data.result_obtained_marks!==undefined?Number(data.result_obtained_marks)/Number(data.result_total_marks)*100:null;
 const evaluationCount=Number(data.mark_revision_count||0);
 const revisionsRemaining=Number(data.mark_revisions_remaining??Math.max(0,3-evaluationCount));
 const canPublish=data.session_status==="submitted"||data.session_status==="auto_submitted";
 return <main className="min-h-screen bg-slate-950 text-white">
  <header className="border-b border-white/10 bg-slate-900"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
   <div><Link href={dashboardHref} className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">{readOnly?`${viewerRole==="examiner"?"Examiner":"Admin"} / Read-only answer review`:"Examination Evaluation"}</p></div>
   <div className="flex flex-wrap gap-2"><Link href={previousHref} className="inline-flex items-center justify-center rounded-xl border border-white/15 bg-white/5 px-4 py-2.5 text-sm font-semibold text-slate-200 transition hover:border-white/30 hover:bg-white/10 focus:outline-none focus:ring-2 focus:ring-slate-300/50">← Previous Section</Link><Link href={dashboardHref} className="inline-flex items-center justify-center rounded-xl border border-blue-400/30 bg-blue-500/10 px-4 py-2.5 text-sm font-semibold text-blue-200 transition hover:bg-blue-500/20 focus:outline-none focus:ring-2 focus:ring-blue-300/50">Dashboard</Link></div>
  </div></header>
  <div className="mx-auto max-w-6xl px-5 py-8">
   {error&&<div role="alert" className="mb-5 rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">{error}</div>}
   {message&&<div role="status" className="mb-5 rounded-xl border border-green-500/30 bg-green-500/10 p-4 text-sm text-green-300">{message}</div>}
   <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
    <div className="flex flex-wrap items-start justify-between gap-4">
     <div><p className="text-xs font-semibold uppercase tracking-wide text-cyan-300">Examination Details</p><h1 className="mt-1 text-2xl font-bold">{data.exam_title}</h1><p className="mt-1 text-sm text-slate-400">{data.subject||"Subject not available"} · Examination #{data.exam_id}</p></div>
     <span className={`rounded-full px-3 py-1.5 text-xs font-semibold ${readOnly?"bg-slate-700 text-slate-200":focusedEvaluation?"bg-violet-500/15 text-violet-200":"bg-cyan-500/15 text-cyan-200"}`}>{readOnly?"Read-only evaluation":focusedEvaluation?"Re-evaluation":"Evaluation"}</span>
    </div>
    <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Duration</p><p className="mt-1 font-semibold">{data.exam_details?.duration_minutes!=null?`${data.exam_details.duration_minutes} minutes`:"Not available"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Questions in paper</p><p className="mt-1 font-semibold">{data.questions.length}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Maximum marks</p><p className="mt-1 font-semibold">{data.exam_details?.total_marks??data.result_total_marks??"Not available"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Negative marking</p><p className="mt-1 font-semibold">{data.exam_details?.negative_marking_enabled==null?"Not available":data.exam_details.negative_marking_enabled?"Enabled":"Disabled"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">AI proctoring</p><p className="mt-1 font-semibold">{data.exam_details?.proctoring_enabled==null?"Not available":data.exam_details.proctoring_enabled?"Enabled":"Disabled"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Maximum tab-switch warnings</p><p className="mt-1 font-semibold">{data.exam_details?.max_tab_switch_warnings??"Not available"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Scheduled start</p><p className="mt-1 text-sm font-semibold">{data.exam_details?.start_time?dateText(data.exam_details.start_time):"Not available"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Scheduled end</p><p className="mt-1 text-sm font-semibold">{data.exam_details?.end_time?dateText(data.exam_details.end_time):"Not available"}</p></div>
    </div>
    <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
     <p className="text-xs text-slate-400">Created by: {data.creator_name||"Unknown"} · Assigned by: {data.assigned_by_name||"Unknown"}</p>
     <div className="flex flex-wrap gap-2"><Link href={previousHref} className="inline-flex min-h-9 items-center justify-center rounded-lg border border-white/15 px-3 py-2 text-xs font-semibold text-slate-200 hover:bg-white/10">Back to Results</Link><Link href={dashboardHref} className="inline-flex min-h-9 items-center justify-center rounded-lg border border-blue-400/30 bg-blue-500/10 px-3 py-2 text-xs font-semibold text-blue-200 hover:bg-blue-500/20">Dashboard</Link></div>
    </div>
   
     {focusedEvaluation&&<div className="mt-4 rounded-xl border border-violet-400/20 bg-violet-500/5 p-3 text-sm text-violet-200">Re-evaluations remaining: <strong>{revisionsRemaining} / 3</strong></div>}
     {!readOnly&&!focusedEvaluation&&<div className="mt-4 rounded-xl border border-emerald-400/20 bg-emerald-500/5 p-4"><div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="font-semibold text-emerald-200">Examination Result Publication</h2><p className="mt-1 text-xs text-slate-400">Results are released together when examination-wide completion, evaluation and timing conditions are satisfied.</p>{!data.result_published&&<label className="mt-3 block max-w-xs text-sm text-slate-300">Optional grade<input value={grade} onChange={e=>setGrade(e.target.value)} maxLength={20} placeholder="e.g. A, Distinction, Pass" className="mt-1 block w-full rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-white"/></label>}</div><button type="button" onClick={publishResult} disabled={working||data.result_published||!canPublish||!allQuestionsEvaluated} className="inline-flex items-center justify-center rounded-xl bg-gradient-to-r from-emerald-700 to-green-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-emerald-950/30 transition hover:from-emerald-600 hover:to-green-500 disabled:cursor-not-allowed disabled:opacity-50">{data.result_published?"Result Published":working?"Checking...":"Check Cohort Publication"}</button></div>{!allQuestionsEvaluated&&<p className="mt-3 text-xs text-amber-300">Every question in this student's paper must have finalized marks before the cohort can be published.</p>}{data.result_published&&<p className="mt-3 text-sm text-green-300">Published result: {data.result_obtained_marks} / {data.result_total_marks} · Grade {data.result_grade||"—"}</p>}</div>}
    </section>

   <section className="mt-5 rounded-2xl border border-white/10 bg-slate-900 p-5">
    <div className="flex flex-wrap items-start justify-between gap-4">
     <div><p className="text-xs font-semibold uppercase tracking-wide text-cyan-300">Student Details</p><h2 className="mt-1 text-xl font-bold">{data.student_name}</h2><p className="mt-1 text-sm text-slate-400">Student ID: {data.student_id} · {data.department||"Department not set"}</p><p className="mt-1 text-xs text-slate-400">Session: {data.session_status.replaceAll("_"," ")} · Started: {dateText(data.started_at)} · Submitted: {dateText(data.submitted_at)}</p></div>
     {data.face_photo_url&&<figure className="w-24 rounded-lg border border-white/10 bg-slate-800 p-2 text-center">{photo?<img src={photo} alt="Student face captured when examination started" className="h-20 w-full rounded object-cover"/>:<div className="flex h-20 items-center justify-center text-xs text-slate-400">Photo unavailable</div>}<figcaption className="mt-1 text-[10px] text-slate-400">Start photo</figcaption></figure>}
    </div>
    <h3 className="mt-5 text-sm font-semibold text-slate-300">Examination Performance Summary</h3>
    <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Questions in assigned paper</p><p className="mt-1 text-xl font-bold">{data.questions.length}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Final marks</p><p className="mt-1 text-xl font-bold">{data.result_published&&data.result_obtained_marks!==null&&data.result_obtained_marks!==undefined?<><span className="rounded-md px-1.5 py-0.5" style={getExactScoreStyle(data.result_obtained_marks,data.result_total_marks)}>{data.result_obtained_marks}</span> / {data.result_total_marks}</>:"Not published"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Percentage</p><p className="mt-1 text-xl font-bold">{data.result_published&&resultPercentage!==null?`${resultPercentage.toFixed(2)}%`:"Not published"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Grade / status</p><p className="mt-1 text-xl font-bold">{data.result_published?data.result_grade||"—":data.session_status.replaceAll("_"," ")}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Positive marks earned</p><p className="mt-1 text-lg font-bold">{data.positive_marks_earned??"Not evaluated"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Negative marks deducted</p><p className="mt-1 text-lg font-bold">{data.negative_marks_deducted??"Not evaluated"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Correct / Wrong</p><p className="mt-1 text-lg font-bold">{data.correct_questions??"—"} / {data.wrong_questions??"—"}</p></div>
     <div className="rounded-xl bg-slate-800 p-3"><p className="text-xs text-slate-400">Partially correct / evaluated</p><p className="mt-1 text-lg font-bold">{data.partially_correct_questions??"—"} / {data.evaluated_questions??"—"}</p></div>
    </div>
    <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
     <p className="text-xs text-slate-400">{data.result_published?"Published result is shown above.":"The result has not been published; staff can review the current question marks."}</p>
     <Link href={`/staff/proctoring/${sessionId}`} className="inline-flex min-h-10 items-center justify-center rounded-lg border border-rose-400/40 bg-rose-500/10 px-4 py-2 text-sm font-semibold text-rose-200 transition hover:bg-rose-500/20">Proctoring Review</Link>
    </div>
    {(data.mark_revision_history||[]).length>0&&<details className="mt-4 rounded-xl border border-white/10 bg-slate-800/50 p-4"><summary className="cursor-pointer text-sm font-semibold text-slate-200">Evaluation revision history ({data.mark_revision_history?.length||0})</summary><div className="mt-3 space-y-2">{(data.mark_revision_history||[]).map(item=><div key={item.revision_number} className="rounded-lg bg-slate-900 p-3"><p className="text-sm font-semibold">Revision {item.revision_number} · {item.revision_type.replaceAll("_"," ")}</p><p className="mt-1 text-xs text-slate-400">{dateText(item.created_at)}</p><div className="mt-2 grid gap-1 text-xs text-slate-400 sm:grid-cols-2">{item.marks_snapshot.map(mark=><p key={mark.question_id}>Question {mark.question_id}: {mark.awarded_marks??"—"} / {mark.maximum_marks??"—"}</p>)}</div></div>)}</div></details>}
   </section>
   <section className="mt-5 rounded-2xl border border-white/10 bg-slate-900 p-5">
    <div className="flex flex-wrap items-center justify-between gap-3"><div><p className="text-xs text-slate-400">Question {question?index+1:0} of {data.questions.length}</p><h2 className="mt-1 text-xl font-bold">{readOnly?"View Question Evaluation":"Evaluate Question"}</h2></div><p className="text-sm text-slate-400">{question?.question_type} · {question?.difficulty} · {question?.maximum_marks} positive marks · {question?.negative_marks??0} negative marks</p></div>
    
    {question&&<div className="mt-6 space-y-5">
     <div><h3 className="text-sm font-semibold text-slate-400">Published question</h3><p className="mt-2 whitespace-pre-wrap">{question.question_text}</p>{questionImage&&<img src={questionImage} alt="Examination question image" className="mt-3 max-h-64 max-w-full rounded-lg border border-white/10 object-contain"/>}{question.options.length>0&&<ul className="mt-3 space-y-2 text-sm">{question.options.map(o=>{const selected=question.selected_options?.includes(o.option_text)??false;const state=o.is_correct?"border-emerald-500/70 bg-emerald-900/65 text-emerald-50":selected?"border-rose-500/70 bg-rose-950/75 text-rose-50":"border-white/10 bg-slate-800 text-slate-300";const label=o.is_correct?(selected?"Correct selected":"Correct answer"):selected?"Wrong selected":"";return <li key={o.id} className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 ${state}`}><span>{o.option_text}</span>{label&&<span className="rounded-full bg-black/20 px-2.5 py-1 text-xs font-bold">{label}</span>}</li>})}</ul>}</div>
     <div className="rounded-xl border border-slate-500/35 bg-slate-800/80 p-4"><h3 className="text-sm font-semibold text-slate-300">Reference / expected answer</h3><p className="mt-2 whitespace-pre-wrap leading-7 text-slate-100">{question.expected_answer||"No written expected answer provided."}</p>{expectedAnswerImage&&<img src={expectedAnswerImage} alt="Published expected answer image" className="mt-3 max-h-64 max-w-full rounded-lg border border-white/10 object-contain"/>}</div>
     {question.model_answer_text&&<div><h3 className="text-sm font-semibold text-slate-400">Model answer</h3><p className="mt-2 whitespace-pre-wrap text-slate-300">{question.model_answer_text}</p></div>}
     {!focusedEvaluation&&<div className="rounded-xl border border-cyan-400/20 bg-cyan-500/5 p-4"><h3 className="text-sm font-semibold text-cyan-200">Final marks awarded for this question</h3><p className="mt-2 text-xl font-bold tabular-nums"><span className="rounded-md px-1.5 py-0.5" style={getExactScoreStyle(question.awarded_marks,question.maximum_marks)}>{question.awarded_marks!==null&&question.awarded_marks!==undefined?question.awarded_marks:"Not evaluated"}</span> / {question.maximum_marks}</p></div>}
     <div className="rounded-xl border p-4" style={!question.is_objective&&question.answer_text?.trim()?getAnswerScoreStyle(question.awarded_marks,question.maximum_marks,question.negative_marks):undefined}><h3 className="text-sm font-semibold">Student's submitted answer</h3><>{question.selected_options&&question.selected_options.length>0?<ul className="mt-2 list-disc space-y-1 pl-5">{question.selected_options.map((option,i)=><li key={`${i}-${option}`} className="whitespace-pre-wrap">{option}</li>)}</ul>:<p className="mt-2 whitespace-pre-wrap leading-7 text-amber-50">{question.answer_text||"No text answer submitted."}</p>}</>{question.answer_image_url&&<div className="mt-3">{answerImage?<img src={answerImage} alt="Student uploaded answer image" className="max-h-[480px] max-w-full rounded-lg border border-white/10 object-contain"/>:<p className="text-xs text-slate-400">Loading uploaded answer image...</p>}</div>}</div>
     {question.is_objective&&<p className="rounded-lg border border-blue-400/20 bg-blue-500/5 p-3 text-sm text-blue-200">Objective question — automatically evaluated marks: {question.awarded_marks??"Not available"} / {question.maximum_marks}</p>}
     {readOnly&&<div className="rounded-xl border border-cyan-400/20 bg-cyan-500/5 p-4"><h3 className="text-sm font-semibold text-cyan-200">Recorded Evaluation</h3><p className="mt-2 text-lg font-bold tabular-nums">{question.awarded_marks!==null&&question.awarded_marks!==undefined?question.awarded_marks:"Not evaluated"} / {question.maximum_marks} marks</p><p className="mt-3 text-sm font-semibold text-slate-300">Examiner feedback</p><p className="mt-1 whitespace-pre-wrap text-sm leading-6 text-slate-200">{question.examiner_feedback||"No examiner feedback recorded."}</p></div>}

     {!readOnly&&<div className="space-y-4 rounded-xl border border-white/10 bg-slate-800/50 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3"><h3 className="font-semibold">{question.is_objective?"Examiner mark revision":"AI suggestion and Examiner evaluation"}</h3><span className="text-xs text-slate-400">Paper revisions {evaluationCount}/3 · {revisionsRemaining} remaining</span></div>
      {!question.is_objective&&suggestion&&<div className="rounded-xl border border-violet-400/30 bg-violet-950/30 p-4 text-sm"><div className="flex flex-wrap items-center justify-between gap-2"><p className="font-semibold text-violet-200">AI analysis suggestion</p><p className="rounded-lg bg-violet-400/15 px-3 py-1.5 text-base font-bold tabular-nums text-violet-100">{suggestion.suggested_marks} / {question.maximum_marks} marks</p></div><p className="mt-3 leading-6 text-slate-200">{suggestion.justification||"No justification available."}</p><div className="mt-4 grid gap-3 sm:grid-cols-2"><div className="rounded-lg border border-emerald-400/20 bg-emerald-950/30 p-3"><p className="text-xs font-semibold uppercase tracking-wide text-emerald-300">Matched points</p>{suggestion.matched_points?.length?<ul className="mt-2 list-disc space-y-1 pl-5 text-emerald-100">{suggestion.matched_points.map((point,i)=><li key={`matched-${i}`}>{point}</li>)}</ul>:<p className="mt-2 text-sm text-slate-400">No matched points returned.</p>}</div><div className="rounded-lg border border-rose-400/20 bg-rose-950/25 p-3"><p className="text-xs font-semibold uppercase tracking-wide text-rose-300">Missing / incorrect points</p>{suggestion.missed_points?.length?<ul className="mt-2 list-disc space-y-1 pl-5 text-rose-100">{suggestion.missed_points.map((point,i)=><li key={`missed-${i}`}>{point}</li>)}</ul>:<p className="mt-2 text-sm text-slate-400">No missed points returned.</p>}</div></div><p className="mt-3 text-xs text-violet-200/80">AI marks are suggestions only. Review the answer and approve or change the marks before saving.</p></div>}
      <div className="flex flex-wrap gap-2">{!question.is_objective&&<button type="button" onClick={requestSuggestion} disabled={working||revisionsRemaining<=0||!question.answer_id} className="inline-flex items-center gap-2 rounded-xl border border-violet-400/40 bg-violet-500/10 px-4 py-2.5 text-sm font-semibold text-violet-200 shadow-sm transition hover:border-violet-300/70 hover:bg-violet-500/20 focus:outline-none focus:ring-2 focus:ring-violet-400/60 disabled:cursor-not-allowed disabled:opacity-50">{working?"Working...":"Get AI Suggestion"}</button>}</div>
       <label className="block text-sm">Final marks<input type="number" min="0" max={question.maximum_marks} step="0.01" value={marks} onChange={e=>setMarks(e.target.value)} disabled={working||revisionsRemaining<=0} className="mt-2 block w-full rounded-lg border border-white/15 bg-slate-900 px-3 py-2 text-white disabled:opacity-50"/></label>
       <label className="block text-sm">Optional feedback<textarea value={feedback} onChange={e=>setFeedback(e.target.value)} disabled={working||revisionsRemaining<=0} rows={3} className="mt-2 block w-full rounded-lg border border-white/15 bg-slate-900 px-3 py-2 text-white disabled:opacity-50"/></label>
       <button type="button" onClick={saveMarks} disabled={working||revisionsRemaining<=0||!question.answer_id} className="rounded-xl bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-emerald-950/30 transition hover:bg-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-300/60 disabled:cursor-not-allowed disabled:opacity-50">{working?"Saving...":revisionsRemaining<=0?"Revision limit reached":"Save Marks / Revision"}</button>
     </div>}
     {readOnly&&<p className="mt-4 text-xs text-slate-400">Read-only: marks, feedback, and complete paper revision history are visible here.</p>}
    </div>}
    <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4"><button type="button" onClick={()=>setIndex(i=>Math.max(0,i-1))} disabled={index===0} className="inline-flex items-center justify-center rounded-xl border border-white/15 bg-white/5 px-4 py-2.5 text-sm font-semibold text-slate-200 transition hover:bg-white/10 focus:outline-none focus:ring-2 focus:ring-slate-300/50 disabled:cursor-not-allowed disabled:opacity-40">Previous Question</button><button type="button" onClick={()=>{if(!readOnly&&question&&question.answer_id&&(question.awarded_marks===null||question.awarded_marks===undefined)){setError("Finalize the marks for this question before proceeding to the next question.");return;}setError("");setIndex(i=>Math.min(data.questions.length-1,i+1));}} disabled={index>=data.questions.length-1} className="inline-flex items-center justify-center rounded-xl bg-gradient-to-r from-blue-700 to-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-md shadow-blue-950/30 transition hover:from-blue-600 hover:to-indigo-500 focus:outline-none focus:ring-2 focus:ring-blue-300/60 disabled:cursor-not-allowed disabled:opacity-40">Next Question</button></div>
   </section>

  </div>
 </main>;
}

export default function SessionEvaluationPage() {
 return (
  <Suspense fallback={<main className="min-h-screen bg-slate-950 p-8 text-center text-slate-400">Loading student evaluation...</main>}>
   <SessionEvaluationPageContent />
  </Suspense>
 );
}
