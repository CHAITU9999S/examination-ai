"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { formatISTDateTime } from "@/lib/utils";
import AdminSectionNavigation from "../../../../../components/AdminSectionNavigation";

const API_URL=process.env.NEXT_PUBLIC_API_URL||"http://localhost:8000";
type Attempt={assignment_id:number;exam_id:number;exam_title:string;exam_subject?:string|null;exam_start_time?:string|null;exam_end_time?:string|null;creator_name?:string|null;session_id?:number|null;session_status?:string;status_label:string;is_taken:boolean;total_questions:number;obtained_marks?:number|null;total_marks?:number|null;percentage?:number|null;grade?:string|null;result_published:boolean;marks_status:string};
type Student={student_id:number;student_name:string;student_email:string;attempts:Attempt[]};
type History={events?:Array<{event_type:string}>;event_counts?:Record<string,number>};
function date(v?:string|null){return formatISTDateTime(v,"Not available");}
export default function TrackStudentExamPage(){
 const p=useParams<{studentId:string;examId:string}>(),router=useRouter(),studentId=Number(p.studentId),examId=Number(p.examId);
 const [student,setStudent]=useState<Student|null>(null),[attempt,setAttempt]=useState<Attempt|null>(null),[blocked,setBlocked]=useState<number|null>(null),[unblocked,setUnblocked]=useState<number|null>(null),[loading,setLoading]=useState(true),[error,setError]=useState("");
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
   if(selected.session_id){
    const historyR=await fetch(`${API_URL}/exam-sessions/${selected.session_id}/proctoring/history`,{headers,cache:"no-store"});
    if(historyR.ok){
     const history:History=await historyR.json(),events=history.events||[],counts=history.event_counts||{};
     const blockedEvents=events.filter(e=>/block/i.test(e.event_type)).length;
     const unblockedEvents=events.filter(e=>/unblock/i.test(e.event_type)).length;
     const blockKeys=Object.keys(counts).filter(k=>/block/i.test(k));
     const hasBlockHistory=blockedEvents>0||unblockedEvents>0||blockKeys.length>0;
     setBlocked(hasBlockHistory?(blockedEvents||Number(counts.blocked)||0):null);
     setUnblocked(hasBlockHistory?(unblockedEvents||Number(counts.unblocked)||0):null);
    }else{setBlocked(null);setUnblocked(null);}
   }else{setBlocked(0);setUnblocked(0);}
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
    <section className="mt-7 rounded-2xl border border-white/10 bg-slate-900 p-5"><h2 className="text-lg font-bold">Examination reports</h2><p className="mt-1 text-sm text-slate-400">Open the existing report pages and preserve their current report functionality.</p><div className="mt-4 flex flex-wrap gap-3">
     {attempt.session_id&&<Link href={`/admin/student-performance-report/${examId}/${studentId}`} className="rounded-lg bg-cyan-600 px-4 py-3 text-sm font-semibold hover:bg-cyan-500">Performance Report</Link>}
     <Link href={`/admin/exams/${examId}/question-bank`} className="rounded-lg border border-white/20 px-4 py-3 text-sm font-semibold hover:bg-white/10">Question Paper</Link>
     {attempt.session_id&&<Link href={`/staff/proctoring?session_id=${attempt.session_id}&return_to=${encodeURIComponent(`/admin/track-users/students/${studentId}/examinations/${examId}`)}`} className="rounded-lg border border-white/20 px-4 py-3 text-sm font-semibold hover:bg-white/10">Proctoring Report</Link>}
     {!attempt.session_id&&<span className="rounded-lg border border-white/10 px-4 py-3 text-sm text-slate-500">No session report is available yet.</span>}
    </div></section>
   </>}
  </div>
 </main>;
}
