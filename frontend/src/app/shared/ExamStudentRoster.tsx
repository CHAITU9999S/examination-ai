"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import AdminSectionNavigation from "../admin/components/AdminSectionNavigation";
import { formatISTDateTime } from "@/lib/utils";
import ActionProgressBar from "@/components/ActionProgressBar";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type Exam = { id:number; title:string; subject?:string|null; duration_minutes:number; total_questions:number; start_time?:string|null; end_time?:string|null; max_marks?:number|null; total_marks?:number|null; negative_marking?:boolean; proctoring_enabled?:boolean; gaze_tracking_sensitivity?:string|null; max_tab_switch_warnings?:number|null; selection_rules?:Record<string,unknown>; suspicious_activity_limits?:Record<string,number>; created_by?:number; created_by_name?:string|null; created_by_role?:string|null };
type Student = { student_id:number; full_name:string; email:string; department?:string|null; is_active:boolean; assigned_by_name?:string|null; assigned_by_role?:string|null; session_id?:number|null; session_status?:string|null; student_exam_status:string };
type Review = { questions:Array<{question_order:number;answer_id:number|null;evaluation_count:number; awarded_marks:number|null; maximum_marks:number; evaluation_history:Array<{evaluation_number:number;marks:number}>;is_objective:boolean}> };
type ResultRow = {session_id:number; student_id:number; result_published:boolean; obtained_marks:number|null; total_marks:number|null; grade:string|null; session_status:string};
type StudentCategory = "all"|"available"|"completed"|"upcoming"|"expired"|"unscheduled";
function dateText(value?:string|null){return formatISTDateTime(value, "Not assigned");}
function statusText(value:string){return ({schedule_not_started:"Schedule not started yet",not_taken:"Exam not taken by the student",partially_attempted:"Partially attempted",completed:"Exam completed",expired:"Exam expired"} as Record<string,string>)[value]||value;}
function studentCategory(student:Student,exam:Exam,now:number):Exclude<StudentCategory,"all">{if(student.student_exam_status==="completed")return "completed";const start=exam.start_time?Date.parse(exam.start_time):NaN,end=exam.end_time?Date.parse(exam.end_time):NaN;if(!Number.isFinite(start)||!Number.isFinite(end))return "unscheduled";if(now<start)return "upcoming";if(now<=end)return "available";return "expired";}
export default function ExamStudentRoster({examId,readOnly=false}:{examId:string;readOnly?:boolean}){
 const router=useRouter();
 const [exam,setExam]=useState<Exam|null>(null);
 const [students,setStudents]=useState<Student[]>([]);
 const [results,setResults]=useState<ResultRow[]>([]);
 const [reviews,setReviews]=useState<Record<number,Review>>({});
 const [eligible,setEligible]=useState<Array<{id:number;full_name:string;email:string;department?:string|null}>>([]);
 const [selectedIds,setSelectedIds]=useState<number[]>([]);
 const [eligibleSearch,setEligibleSearch]=useState("");
 const [eligibleSort,setEligibleSort]=useState("name-asc");
 const [showAssign,setShowAssign]=useState(false);
 const [assignmentClosed,setAssignmentClosed]=useState(false);
 const [assignmentMessage,setAssignmentMessage]=useState("");
 const [search,setSearch]=useState("");
 const [studentFilter,setStudentFilter]=useState<StudentCategory>("all");
 const [sort,setSort]=useState("name-asc");
 const [loading,setLoading]=useState(true);
 const [saving,setSaving]=useState(false);
 const [savingLabel,setSavingLabel]=useState("Loading...");
 const [savingStudentId,setSavingStudentId]=useState<number|null>(null);
 const [savingCompletedFor,setSavingCompletedFor]=useState<"assignment"|number|null>(null);
 const [assignmentProgress,setAssignmentProgress]=useState<number|null>(null);
 const [assignmentProgressLabel,setAssignmentProgressLabel]=useState("Starting assignment...");
 const [error,setError]=useState("");
 const [dashboardHref,setDashboardHref]=useState(readOnly?"/admin/dashboard":"/examiner/dashboard");
 const [previousHref,setPreviousHref]=useState(readOnly?"/admin/sections/examinations":"/admin/sections/examinations");
 const getHeaders=useCallback(()=>{const token=localStorage.getItem("examguard_access_token");if(!token){router.replace("/login");return null;}return {Authorization:`Bearer ${token}`,"Content-Type":"application/json"};},[router]);
 const load=useCallback(async()=>{
  setLoading(true);setError("");
  try{
   const h=getHeaders();if(!h)return;
   const [profileR,examR,assignmentR,resultR]=await Promise.all([
    fetch(`${API_URL}/users/me`,{headers:h,cache:"no-store"}),
    fetch(`${API_URL}/exams/${examId}`,{headers:h,cache:"no-store"}),
    fetch(`${API_URL}/exams/${examId}/assignments`,{headers:h,cache:"no-store"}),
    fetch(`${API_URL}/results/exams/${examId}`,{headers:h,cache:"no-store"}),
   ]);
   const profile=await profileR.json().catch(()=>({}));const e=await examR.json().catch(()=>({}));const a=await assignmentR.json().catch(()=>({}));const r=await resultR.json().catch(()=>({}));
   if([profileR,examR,assignmentR].some(x=>x.status===401||x.status===403)){throw new Error(a.detail||e.detail||"You do not have permission to view this examination.");}
   if(!profileR.ok||!examR.ok||!assignmentR.ok)throw new Error(e.detail||a.detail||"Unable to load examination details.");
   if(readOnly&&profile.role!=="admin"){router.replace("/login");return;}
   if(!readOnly&&Number(e.created_by)!==Number(profile.id)){throw new Error("Only the examination creator can manage this examination.");}
   const admin=profile.role==="admin";setDashboardHref(admin?"/admin/dashboard":"/examiner/dashboard");setPreviousHref(readOnly?"/admin/exams":admin?"/staff/manage-exams":"/examiner/dashboard");
   setExam(e);setStudents(Array.isArray(a.students)?a.students:[]);setAssignmentClosed(Boolean(a.assignment_closed));
   setResults(Array.isArray(r.results)?r.results:[]);
   if(!readOnly&&!a.assignment_closed){const er=await fetch(`${API_URL}/exams/${examId}/eligible-students`,{headers:h,cache:"no-store"});const ed=await er.json().catch(()=>({}));if(er.ok)setEligible(Array.isArray(ed.students)?ed.students:[]);else if(er.status===409){setAssignmentClosed(true);setEligible([]);}else throw new Error(ed.detail||"Unable to load unassigned students.");}
   else setEligible([]);
   const completed=(Array.isArray(a.students)?a.students:[]).filter((s:Student)=>s.session_id&&["submitted","auto_submitted","expired"].includes(s.session_status||""));
   if(completed.length){
    const reviewBatches=await Promise.all(Array.from({length:Math.ceil(completed.length/500)},async(_,index)=>{
     const batch=completed.slice(index*500,(index+1)*500);
     const reviewParams=new URLSearchParams();
     batch.forEach((student:Student)=>reviewParams.append("session_ids",String(student.session_id)));
     const reviewResponse=await fetch(`${API_URL}/grading/exams/${examId}/review-summaries?${reviewParams.toString()}`,{headers:h,cache:"no-store"});
     const reviewData=await reviewResponse.json().catch(()=>({}));
     if(!reviewResponse.ok)throw new Error(reviewData.detail||"Unable to load evaluation summaries.");
     return reviewData.reviews&&typeof reviewData.reviews==="object"?reviewData.reviews:{};
    }));
    setReviews(Object.assign({},...reviewBatches));
   }else setReviews({});
  }catch(err){setError(err instanceof Error?err.message:"Unable to load examination.");}
  finally{setLoading(false);}
 },[examId,readOnly,router,getHeaders]);
 useEffect(()=>{void load();},[load]);
 const now=Date.now();
 const categoryCounts=useMemo(()=>({all:students.length,available:students.filter(s=>exam&&studentCategory(s,exam,now)==="available").length,completed:students.filter(s=>exam&&studentCategory(s,exam,now)==="completed").length,upcoming:students.filter(s=>exam&&studentCategory(s,exam,now)==="upcoming").length,expired:students.filter(s=>exam&&studentCategory(s,exam,now)==="expired").length,unscheduled:students.filter(s=>exam&&studentCategory(s,exam,now)==="unscheduled").length}),[students,exam,now]);
 const visible=useMemo(()=>[...students].filter(s=>(studentFilter==="all"||Boolean(exam&&studentCategory(s,exam,now)===studentFilter))&&(!search.trim()||[s.full_name,s.email,s.department].some(v=>String(v||"").toLowerCase().includes(search.trim().toLowerCase())))).sort((a,b)=>{
  if(sort==="name-desc")return b.full_name.localeCompare(a.full_name);
  if(sort==="department")return String(a.department||"").localeCompare(String(b.department||""));
  if(sort==="status")return statusText(a.student_exam_status).localeCompare(statusText(b.student_exam_status));
  return a.full_name.localeCompare(b.full_name);
 }),[students,studentFilter,exam,now,search,sort]);
 const resultBySession=Object.fromEntries(results.map(r=>[r.session_id,r]));
 const completedStudentCount=students.filter(s=>s.student_exam_status==="completed").length;
 const notCompletedStudentCount=Math.max(0,students.length-completedStudentCount);
 const visibleEligible=useMemo(()=>[...eligible].filter(s=>!eligibleSearch.trim()||[s.full_name,s.email,s.department].some(v=>String(v||"").toLowerCase().includes(eligibleSearch.trim().toLowerCase()))).sort((a,b)=>eligibleSort==="name-desc"?b.full_name.localeCompare(a.full_name):eligibleSort==="department"?String(a.department||"").localeCompare(String(b.department||"")):a.full_name.localeCompare(b.full_name)),[eligible,eligibleSearch,eligibleSort]);
 async function assignSelected(){
  if(assignmentClosed||(exam?.end_time&&Date.now()>=new Date(exam.end_time).getTime())){setAssignmentClosed(true);setAssignmentMessage("Exam has ended. New students cannot be assigned.");return;}
  if(selectedIds.length===0){setAssignmentMessage("Select at least one student.");return;}
  setSavingLabel("Assigning students...");setSavingStudentId(null);setSavingCompletedFor(null);setAssignmentProgress(0);setAssignmentProgressLabel("Starting assignment...");setSaving(true);setAssignmentMessage("");setError("");
  let succeeded=false;
  try{
   const h=getHeaders();if(!h)return;
   const response=await fetch(API_URL + "/exams/" + examId + "/assignments",{method:"POST",headers:{...h,Accept:"text/event-stream"},body:JSON.stringify({student_ids:selectedIds})});
   if(!response.ok){const data=await response.json().catch(()=>({}));throw new Error(data.detail||"Unable to assign students.");}
   if(!response.body)throw new Error("The server did not provide assignment progress.");
   const reader=response.body.getReader();const decoder=new TextDecoder();let buffer="";let result:any=null;
   const handleEvent=(block:string)=>{
    const lines=block.split("\n");const eventName=lines.find(line=>line.startsWith("event:"))?.slice(6).trim();
    const dataText=lines.filter(line=>line.startsWith("data:")).map(line=>line.slice(5).trim()).join("\n");
    if(!eventName||!dataText)return;
    const payload=JSON.parse(dataText);
    if(eventName==="progress"){setAssignmentProgress(Number(payload.progress));setAssignmentProgressLabel(String(payload.label||"Assigning students..."));}
    else if(eventName==="error")throw new Error(payload.detail||"Unable to assign students.");
    else if(eventName==="complete"){result=payload;setAssignmentProgress(100);setAssignmentProgressLabel("Assignment completed");}
   };
   while(true){const {value,done}=await reader.read();buffer+=decoder.decode(value||new Uint8Array(),{stream:!done}).replace(/\r\n/g,"\n");const blocks=buffer.split("\n\n");buffer=blocks.pop()||"";for(const block of blocks)handleEvent(block);if(done)break;}
   if(buffer.trim())handleEvent(buffer);
   if(!result)throw new Error("The server connection ended before assignment was confirmed.");
   succeeded=true;setAssignmentMessage("Selected students were assigned successfully.");
   const newlyAssigned=eligible.filter(student=>selectedIds.includes(student.id));
   setStudents(current=>[...current,...newlyAssigned.filter(student=>!current.some(existing=>existing.student_id===student.id)).map(student=>({
    student_id:student.id,full_name:student.full_name,email:student.email,department:student.department,is_active:true,session_id:null,session_status:null,student_exam_status:exam?.start_time&&Date.now()<Date.parse(exam.start_time)?"schedule_not_started":"not_taken"
   }))]);
   setEligible(current=>current.filter(student=>!selectedIds.includes(student.id)));
   setSelectedIds([]);setShowAssign(false);
  }catch(err){setAssignmentMessage(err instanceof Error?err.message:"Unable to assign students.");}
  finally{setSaving(false);setSavingLabel("Loading...");setSavingStudentId(null);if(succeeded){setSavingCompletedFor("assignment");window.setTimeout(()=>{setSavingCompletedFor(null);setAssignmentProgress(null);},700);}else{setAssignmentProgress(null);}}
 }
 async function revokeStudentAccess(student:Student){
  if(exam?.start_time&&Date.now()>=Date.parse(exam.start_time)){setAssignmentMessage("Student access can only be revoked before the scheduled start time.");return;}
  if(!window.confirm(`Revoke ${student.full_name}'s access to this examination? Their attempt history will be kept.`))return;
  setSavingLabel("Revoking student access...");setSavingStudentId(student.student_id);setSavingCompletedFor(null);setSaving(true);setAssignmentMessage("");setError("");
  let succeeded=false;
  try{const h=getHeaders();if(!h)return;const response=await fetch(`${API_URL}/exams/${examId}/assignments/${student.student_id}`,{method:"DELETE",headers:h});const data=await response.json().catch(()=>({}));if(!response.ok)throw new Error(data.detail||"Unable to revoke student access.");succeeded=true;setAssignmentMessage(data.message||"Student access revoked.");
   setStudents(current=>current.map(item=>item.student_id===student.student_id?{...item,is_active:false}:item));
   setEligible(current=>current.some(item=>item.id===student.student_id)?current:[...current,{id:student.student_id,full_name:student.full_name,email:student.email,department:student.department}].sort((a,b)=>a.full_name.localeCompare(b.full_name)));}
  catch(err){setAssignmentMessage(err instanceof Error?err.message:"Unable to revoke student access.");}
  finally{setSaving(false);setSavingLabel("Loading...");setSavingStudentId(null);if(succeeded){setSavingCompletedFor(student.student_id);window.setTimeout(()=>setSavingCompletedFor(null),700);}}
 }
 if(loading)return <main className="min-h-screen bg-slate-950 p-10 text-center text-slate-300">Loading examination...</main>;
 return <main className="min-h-screen bg-slate-950 text-white">
  <header className="border-b border-white/10 bg-slate-900"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
   <div><Link href={dashboardHref} className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">{readOnly?"Administrator / Examination viewing":"Manage Examination / Students"}</p></div>
   <AdminSectionNavigation previousHref={previousHref} previousLabel="Previous Section" dashboardHref={dashboardHref}/>
  </div></header>
  <div className="mx-auto max-w-7xl px-6 py-10">
   {error&&<div role="alert" className="mb-5 rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">{error}</div>}
   {exam&&<section className="rounded-2xl border border-white/10 bg-slate-900 p-6">
    <div className="flex flex-wrap items-start justify-between gap-4"><div><h1 className="text-3xl font-bold">{exam.title}</h1><p className="mt-1 text-slate-400">{exam.subject||"No subject"}</p><p className="mt-2 text-xs text-slate-400">Created by: <span className="font-medium text-slate-200">{exam.created_by_name||"Unknown"}</span> <span className="capitalize">({exam.created_by_role||"—"})</span></p></div>
     {!readOnly&&<button type="button" onClick={()=>{if(assignmentClosed||(exam?.end_time&&Date.now()>=new Date(exam.end_time).getTime())){setAssignmentClosed(true);setAssignmentMessage("Exam has ended. New students cannot be assigned.");return;}setShowAssign(true);setAssignmentMessage("");}} className="rounded-lg bg-blue-600 px-4 py-2.5 text-sm font-semibold hover:bg-blue-500">＋ Assign to New Student</button>}
    </div>
    <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4 text-sm">
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Start time</p><p className="mt-1 font-semibold text-sky-300">{dateText(exam.start_time)}</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">End time</p><p className="mt-1 font-semibold text-amber-300">{dateText(exam.end_time)}</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Questions per student</p><p className="mt-1 font-semibold text-cyan-300">{exam.total_questions}</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Maximum time</p><p className="mt-1 font-semibold text-violet-300">{exam.duration_minutes} minutes</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Maximum marks</p><p className="mt-1 font-semibold text-emerald-300">{exam.max_marks??exam.total_marks??"Not available"}</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Proctoring</p><p className={exam.proctoring_enabled?"mt-1 font-semibold text-emerald-300":"mt-1 font-semibold text-slate-400"}>{exam.proctoring_enabled?"Enabled":"Disabled"}</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Maximum tab-switch warnings</p><p className="mt-1 font-semibold text-orange-300">{exam.max_tab_switch_warnings??"Not configured"}</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Negative marking</p><p className={exam.negative_marking?"mt-1 font-semibold text-rose-300":"mt-1 font-semibold text-emerald-300"}>{exam.negative_marking?"Enabled":"Disabled"}</p></div>
      <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Gaze tracking sensitivity</p><p className="mt-1 font-semibold text-teal-300">{exam.gaze_tracking_sensitivity??"Not configured"}</p></div>
      <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Suspicious activity limits</p><p className="mt-1">{Object.entries(exam.suspicious_activity_limits||{}).map(([key,value])=>`${key.replaceAll("_"," ")}: ${value}`).join(" · ")||"Not configured"}</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Assigned students</p><p className="mt-1 font-semibold text-blue-300">{students.length}</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Completed</p><p className="mt-1 font-semibold text-emerald-300">{completedStudentCount}</p></div>
     <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Not completed</p><p className="mt-1 font-semibold text-amber-300">{notCompletedStudentCount}</p></div>
    </div>
     {readOnly && (
        <div className="mt-5 flex flex-wrap gap-3 border-t border-white/10 pt-4">
      <Link href={readOnly ? "/admin/exams/" + examId + "/question-bank" : "/staff/examinations/" + examId} className="rounded-lg bg-cyan-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-cyan-500">{readOnly?"View Exam Question Bank":"View Question Sources"}</Link>
      <a href="#evaluation-details" className="rounded-lg bg-cyan-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-cyan-500">Evaluation Details</a>
      <Link href="/staff/proctoring" className="rounded-lg bg-cyan-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-cyan-500">Open Proctoring Review</Link>
     </div>

     )}
</section>}
   {assignmentMessage&&<div role="status" className="mt-5 rounded-xl border border-blue-400/30 bg-blue-500/10 p-4 text-sm text-blue-200">{assignmentMessage}</div>}
   {showAssign&&!readOnly&&<section className="mt-6 rounded-2xl border border-blue-400/30 bg-slate-900 p-5">
    <div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-lg font-bold">Assign New Students</h2><p className="text-sm text-slate-400">{eligible.length} unassigned student(s)</p></div><button type="button" onClick={()=>setShowAssign(false)} className="rounded-lg border border-white/20 px-3 py-2 text-sm">Close</button></div>
    {assignmentClosed?<p className="mt-4 text-amber-300">Exam has ended. New students cannot be assigned.</p>:eligible.length===0?<p className="mt-4 text-slate-400">No unassigned active students are available.</p>:<><div className="mt-4 flex flex-wrap gap-3"><input type="search" value={eligibleSearch} onChange={e=>setEligibleSearch(e.target.value)} placeholder="Search unassigned students" aria-label="Search unassigned students" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm"/><select value={eligibleSort} onChange={e=>setEligibleSort(e.target.value)} aria-label="Sort unassigned students" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm"><option value="name-asc">Name A to Z</option><option value="name-desc">Name Z to A</option><option value="department">Department</option></select></div><div className="mt-4 max-h-64 space-y-2 overflow-y-auto">{visibleEligible.length===0?<p className="p-4 text-sm text-slate-400">No students match your search.</p>:visibleEligible.map(s=><label key={s.id} className="flex items-center gap-3 rounded-lg bg-slate-800 p-3 text-sm"><input type="checkbox" checked={selectedIds.includes(s.id)} onChange={e=>setSelectedIds(current=>e.target.checked?[...current,s.id]:current.filter(id=>id!==s.id))}/><span className="flex-1">{s.full_name}<span className="ml-2 text-xs text-slate-400">{s.department||"Department not set"} · {s.email}</span></span></label>)}</div></>}
    <ActionProgressBar active={saving && savingLabel === "Assigning students..."} completed={savingCompletedFor === "assignment"} progress={assignmentProgress ?? undefined} label={assignmentProgressLabel} />
    <button type="button" onClick={assignSelected} disabled={saving||assignmentClosed||eligible.length===0} className="mt-4 rounded-lg bg-green-600 px-4 py-2 text-sm font-semibold disabled:opacity-50">{saving?"Assigning...":`Assign ${selectedIds.length} selected student(s)`}</button>
   </section>}
   <section id="evaluation-details" className="mt-7 rounded-2xl border border-white/10 bg-slate-900 p-5">
    <div className="mb-5 flex flex-wrap gap-2" aria-label="Student examination categories">
     {(["all","available","completed","upcoming","expired","unscheduled"] as StudentCategory[]).map((key)=><button key={key} type="button" onClick={()=>setStudentFilter(key)} aria-pressed={studentFilter===key} className={studentFilter===key?"rounded-lg bg-cyan-600 px-3 py-2 text-sm font-semibold text-white":"rounded-lg border border-white/15 px-3 py-2 text-sm text-slate-300 hover:bg-white/5"}>{key==="all"?"All":key==="expired"?"Expired / Unattempted":key[0].toUpperCase()+key.slice(1)} ({categoryCounts[key]})</button>)}
    </div>
    <div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-xl font-bold">{readOnly?"Evaluation Details — Assigned Students":"Assigned Students"}</h2><p className="mt-1 text-sm text-slate-400">{visible.length} student(s)</p></div><div className="flex flex-wrap gap-3"><input type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search student or department" aria-label="Search students" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm"/><select value={sort} onChange={e=>setSort(e.target.value)} aria-label="Sort students" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm"><option value="name-asc">Name A to Z</option><option value="name-desc">Name Z to A</option><option value="department">Department</option><option value="status">Exam status</option></select><button type="button" onClick={load} className="rounded-lg border border-white/20 px-3 py-2 text-sm">Refresh</button></div></div>
    {visible.length===0?<p className="py-10 text-center text-slate-400">No students are assigned to this examination.</p>:<div className="mt-5 space-y-3">{visible.map(student=>{
     const review=student.session_id?reviews[student.student_id]:undefined;const answers=review?.questions||[];const subjectiveQuestions=answers.filter(q=>!q.is_objective);const manualAnswers=subjectiveQuestions.filter(q=>q.answer_id!==null);const graded=manualAnswers.filter(q=>q.awarded_marks!==null&&q.awarded_marks!==undefined);const latestEvaluation=manualAnswers.length?Math.min(...manualAnswers.map(q=>q.evaluation_count||0)):0;const allManualAnswersEvaluated=manualAnswers.length===0||manualAnswers.every(q=>q.awarded_marks!==null&&q.awarded_marks!==undefined);const result=student.session_id?resultBySession[student.session_id]:undefined;
     const evaluationLabel=student.student_exam_status!=="completed"?"Exam not completed":subjectiveQuestions.length===0?"Automatically evaluated":manualAnswers.length===0?"No submitted subjective answers":latestEvaluation===0?"Evaluate 0/3":`Evaluated ${latestEvaluation}/3 ${latestEvaluation>=3?"— no further evaluation":"— can evaluate again"}`;
     const gradeLabel=student.student_exam_status!=="completed"?"Exam not completed":!allManualAnswersEvaluated?"Not evaluated":result?.result_published?(result.grade||"Grade assigned"):"Grade not assigned";
     return <article key={student.student_id} className="rounded-xl border border-white/10 bg-slate-800/60 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3"><div>{readOnly?<Link href={`/admin/track-users/students/${student.student_id}/examinations/${examId}`} className="font-semibold text-cyan-300 hover:underline">{student.full_name}</Link>:<h3 className="font-semibold">{student.full_name}</h3>}<p className="mt-1 text-xs text-slate-400">{student.department||"Department not set"} · {student.email}</p><p className="mt-2 text-xs text-cyan-300">{statusText(student.student_exam_status)}</p><p className="mt-1 text-xs text-slate-400">Assigned by: <span className="text-slate-200">{student.assigned_by_name||"Unknown"}</span> {student.assigned_by_role ? "("+student.assigned_by_role+")" : ""}</p></div><div className="flex flex-wrap gap-2">
        {student.session_id&&<Link href={`/staff/manage-exams/${examId}/evaluation/${student.session_id}${readOnly?"?view=1":""}`} className="rounded-lg border border-cyan-500/40 px-3 py-2 text-xs font-semibold text-cyan-300 hover:bg-cyan-500/10">{readOnly?"View Answers & Marks":"Evaluate Answers"}</Link>}
       {student.session_id&&<Link href={`/staff/proctoring/${student.session_id}`} className="rounded-lg border border-white/20 px-3 py-2 text-xs hover:bg-white/10">Proctoring Review</Link>}
       {readOnly && student.student_exam_status==="completed" && <Link href={`/admin/student-performance-report/${examId}/${student.student_id}`} className="rounded-lg border border-cyan-500/40 px-3 py-2 text-xs font-semibold text-cyan-300 hover:bg-cyan-500/10">Question Paper & Performance</Link>}
       {readOnly && student.student_exam_status!=="completed" && <span className="rounded-lg border border-amber-400/20 px-3 py-2 text-xs text-amber-200">Exam not yet completed</span>}
       {student.session_id&&<Link href={`/staff/pause-history/${student.session_id}?return_to=${encodeURIComponent(readOnly?`/admin/exams/${examId}`:`/staff/manage-exams/${examId}`)}`} className="rounded-lg border border-amber-400/30 px-3 py-2 text-xs text-amber-200 hover:bg-amber-500/10">Pause & Resume History</Link>}
       {!readOnly&&student.is_active&&(!exam?.start_time||Date.now()<Date.parse(exam.start_time))&&<button type="button" onClick={()=>void revokeStudentAccess(student)} disabled={saving} className="rounded-lg border border-red-500/40 px-3 py-2 text-xs text-red-300 hover:bg-red-500/10 disabled:opacity-50">Revoke Access</button>}
      </div></div>
      <ActionProgressBar active={saving && savingStudentId === student.student_id} completed={savingCompletedFor === student.student_id} label={savingLabel} />
      <div className="mt-4 grid gap-3 sm:grid-cols-3 text-sm">
       <div className="rounded-lg bg-slate-900/70 p-3"><p className="text-xs text-slate-500">Evaluation</p><p className="mt-1 font-medium">{evaluationLabel}</p>{graded.map((q,i)=><p key={q.question_order} className="mt-1 text-xs text-slate-400">Q{q.question_order}: {q.evaluation_history.map(h=>h.marks).join(" → ")||q.awarded_marks} / {q.maximum_marks} · Latest: {q.awarded_marks}</p>)}</div>
       <div className="rounded-lg bg-slate-900/70 p-3"><p className="text-xs text-slate-500">Grade</p><p className="mt-1 font-medium">{gradeLabel}</p></div>
       <div className="rounded-lg bg-slate-900/70 p-3"><p className="text-xs text-slate-500">Result</p><p className="mt-1 font-medium">{result?.result_published?"Result published":result?"Evaluated — awaiting publication":"Not evaluated"}</p>{result&&<p className="mt-1 text-xs text-slate-400">Latest: {result.obtained_marks??"—"} / {result.total_marks??"—"}</p>}</div>
      </div>
     </article>;
    })}</div>}
   </section>
   
   {!readOnly && <div className="mt-6 flex flex-wrap gap-3"><Link href={`/staff/examinations/${examId}`} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">View Question Sources</Link><a href="#evaluation-details" className="rounded-lg border border-cyan-500/40 px-4 py-2 text-sm text-cyan-300 hover:bg-cyan-500/10">Evaluation Details</a><Link href="/staff/proctoring" className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">Open Proctoring Review</Link></div>}
  </div>
 </main>;
}
