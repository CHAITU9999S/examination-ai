"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { formatISTDateTime } from "@/lib/utils";
import AdminSectionNavigation from "../../../../../components/AdminSectionNavigation";

const API_URL=process.env.NEXT_PUBLIC_API_URL||"http://localhost:8000";
type Attempt={assignment_id:number;exam_id:number;exam_title:string;exam_subject?:string|null;exam_start_time?:string|null;exam_end_time?:string|null;creator_name?:string|null;session_id?:number|null;session_status?:string;status_label:string;is_taken:boolean;total_questions:number;obtained_marks?:number|null;total_marks?:number|null;percentage?:number|null;grade?:string|null;result_published:boolean;marks_status:string};
type Student={student_id:number;student_name:string;student_email:string;attempts:Attempt[]};
type UnblockRecord={id:number;session_id:number;exam_id:number;student_id:number;status:string;activity_type:string;reason:string;decision_reason?:string|null;created_at?:string|null;decided_at?:string|null;creator_name?:string|null};
function date(v?:string|null){return formatISTDateTime(v,"Not available");}
export default function TrackStudentExamPage(){
 const p=useParams<{studentId:string;examId:string}>(),router=useRouter(),studentId=Number(p.studentId),examId=Number(p.examId);
 const [student,setStudent]=useState<Student|null>(null),[attempt,setAttempt]=useState<Attempt|null>(null),[blocked,setBlocked]=useState<number|null>(null),[unblocked,setUnblocked]=useState<number|null>(null),[unblockRecords,setUnblockRecords]=useState<UnblockRecord[]>([]),[loading,setLoading]=useState(true),[error,setError]=useState("");
 const load=useCallback(async()=>{
  setLoading(true);setError("");
  try{
   const token=localStorage.getItem("examguard_access_token");if(!token){router.replace("/login");return;}
   const headers={Authorization:`Bearer ${token}`};
   const [profileR,dataR]=await Promise.all([fetch(`${API_URL}/users/me`,{headers,cache:"no-store"}),fetch(`${API_URL}/admin/student-performance`,{headers,cache:"no-store"})]);
   const profile=await profileR.json().catch(()=>({})),data=await dataR.json().catch(()=>({}));
   if(!profileR.ok||!dataR.ok)throw new Error(data.detail||"Unable to load examination details.");
   if(profile.role!=="admin"){router.replace("/login");return;}
   const found=(data.students||[]).find((s:Student)=>Number(s.student_id)===studentId);
   const selected=found?.attempts?.find((a:Attempt)=>Number(a.exam_id)===examId);
   if(!found||!selected)throw new Error("This examination is not assigned to the selected student.");
   setStudent(found);setAttempt(selected);
   const blockCountsR=await fetch(`${API_URL}/unblock-requests/counts?exam_id=${examId}&student_id=${studentId}`,{headers,cache:"no-store"});
   if(blockCountsR.ok){
    const counts=await blockCountsR.json();
    setBlocked(Number(counts.blocked_count||0));setUnblocked(Number(counts.unblocked_count||0));
   }else{setBlocked(null);setUnblocked(null);}
   const unblockHistoryR=await fetch(`${API_URL}/unblock-requests`,{headers,cache:"no-store"});
   if(unblockHistoryR.ok){
    const history=await unblockHistoryR.json().catch(()=>({}));
    setUnblockRecords((history.requests||[]).filter((item:UnblockRecord)=>Number(item.exam_id)===examId&&Number(item.student_id)===studentId));
   }else{setUnblockRecords([]);}
  }catch(e){setError(e instanceof Error?e.message:"Unable to load examination details.");}
  finally{setLoading(false);}
 },[router,studentId,examId]);
 useEffect(()=>{void load();},[load]);
 if(loading)return <main className="min-h-screen bg-slate-950 p-10 text-center text-slate-300">Loading examination details...</main>;
 return <main className="min-h-screen bg-slate-950 text-white">
  <header className="border-b border-white/10 bg-slate-900"><div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-5 py-5"><div><Link href="/admin/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">Track Users / Student / Examination</p></div><AdminSectionNavigation previousHref={`/admin/track-users/students/${studentId}`} previousLabel="Student Overview"/></div></header>
  <div className="mx-auto max-w-6xl px-5 py-8">
   {error&&<p role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-red-300">{error}</p>}
   {attempt&&student&&<>
    <h1 className="text-3xl font-bold">{attempt.exam_title}</h1><p className="mt-2 text-sm text-slate-400">{student.student_name} · {student.student_email} · {attempt.exam_subject||"No subject"}</p>
    <section className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
     {[
      ["Status",attempt.status_label],["Created by",attempt.creator_name||"Unknown"],["Scheduled start",date(attempt.exam_start_time)],["Scheduled end",date(attempt.exam_end_time)],
      ["Questions",attempt.total_questions],["Marks",attempt.total_marks??"Not available"],["Obtained marks",attempt.result_published?attempt.obtained_marks??"—":"Not published"],["Evaluation",attempt.marks_status],
      ["Blocked times",blocked===null?"Not available":blocked],["Unblocked times",unblocked===null?"Not available":unblocked]
     ].map(([label,value])=><article key={label} className="rounded-xl border border-white/10 bg-slate-900 p-4"><p className="text-xs text-slate-400">{label}</p><p className="mt-2 font-semibold">{value}</p></article>)}
    </section>
    <section className="mt-7 rounded-2xl border border-rose-400/20 bg-slate-900 p-5">
     <div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-lg font-bold">Unblocking Records</h2><p className="mt-1 text-sm text-slate-400">Every block request and the recorded reason for each access decision on this student's examination.</p></div><span className="rounded-full bg-slate-800 px-3 py-1 text-xs text-slate-300">{unblockRecords.length} record(s)</span></div>
     {unblockRecords.length===0?<p className="mt-4 text-sm text-slate-400">No unblocking records are available for this examination.</p>:<div className="mt-4 space-y-3">{unblockRecords.map((record)=><article key={record.id} className="rounded-xl border border-white/10 bg-slate-950/70 p-4"><div className="flex flex-wrap items-center justify-between gap-2"><p className="font-semibold capitalize">{record.activity_type.replaceAll("_"," ")}</p><span className="rounded-full bg-slate-800 px-3 py-1 text-xs capitalize text-slate-200">{record.status.replaceAll("_"," ")}</span></div><p className="mt-3 text-sm text-slate-300"><strong className="text-rose-200">Block reason:</strong> {record.reason||"Not recorded"}</p><p className="mt-2 text-sm text-slate-300"><strong className="text-emerald-200">Examiner's decision reason:</strong> {record.decision_reason||"No decision reason recorded."}</p><p className="mt-3 text-xs text-slate-500">Requested: {date(record.created_at)} · Decided: {date(record.decided_at)}</p></article>)}</div>}
    </section>
    <section className="mt-7 rounded-2xl border border-white/10 bg-slate-900 p-5"><h2 className="text-lg font-bold">Examination reports</h2><p className="mt-1 text-sm text-slate-400">Open the existing report pages and preserve their current report functionality.</p><div className="mt-4 flex flex-wrap gap-3">
     {["submitted","auto_submitted","completed","expired"].includes(attempt.session_status||"") ? <Link href={`/admin/student-performance-report/${examId}/${studentId}?view=performance`} className="rounded-lg bg-cyan-600 px-4 py-3 text-sm font-semibold text-white shadow-sm hover:bg-cyan-500 focus:outline-none focus:ring-2 focus:ring-cyan-300">Performance Report</Link> : <span className="rounded-lg border border-white/10 px-4 py-3 text-sm text-slate-500">Performance report is not available yet.</span>}
     {["submitted","auto_submitted","completed","expired"].includes(attempt.session_status||"") ? <Link href={`/admin/student-performance-report/${examId}/${studentId}?view=paper`} className="rounded-lg bg-cyan-600 px-4 py-3 text-sm font-semibold text-white shadow-sm hover:bg-cyan-500 focus:outline-none focus:ring-2 focus:ring-cyan-300">Question Paper</Link> : <span className="rounded-lg border border-amber-400/20 bg-amber-500/5 px-4 py-3 text-sm font-semibold text-amber-200">Exam not yet completed</span>}
     {attempt.session_id&&<Link href={`/staff/proctoring/${attempt.session_id}`} className="rounded-lg bg-cyan-600 px-4 py-3 text-sm font-semibold text-white shadow-sm hover:bg-cyan-500 focus:outline-none focus:ring-2 focus:ring-cyan-300">Proctoring Review</Link>}
     {!attempt.session_id&&<span className="rounded-lg border border-white/10 px-4 py-3 text-sm text-slate-500">No proctoring review is available yet.</span>}
    </div></section>
   </>}
  </div>
 </main>;
}
