"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { formatISTDateTime } from "@/lib/utils";
import AdminSectionNavigation from "../../../components/AdminSectionNavigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type Attempt = {
  assignment_id:number; exam_id:number; exam_title:string; exam_subject?:string|null;
  exam_start_time?:string|null; exam_end_time?:string|null; creator_name?:string|null;
  assigned_at?:string|null; started_at?:string|null; submitted_at?:string|null;
  session_id?:number|null; session_status?:string; status_label:string; is_started:boolean;
  is_taken:boolean; result_published:boolean; marks_status:string; obtained_marks?:number|null;
  total_marks?:number|null; percentage?:number|null; grade?:string|null;
};
type Student = {student_id:number;student_name:string;student_email:string;department?:string|null;total_assigned_examinations:number;total_taken_examinations:number;attempts:Attempt[]};
type Group = "available"|"upcoming"|"expired"|"unscheduled";
type Category = Group | "completed";
type OverviewFilter = Group | "all" | "completed";
function category(a:Attempt,now:number):Category{
 if(["submitted","auto_submitted","completed"].includes(a.session_status||""))return "completed";
 const start=a.exam_start_time?Date.parse(a.exam_start_time):NaN;
 const end=a.exam_end_time?Date.parse(a.exam_end_time):NaN;
 if(!Number.isFinite(start)||!Number.isFinite(end))return "unscheduled";
 if(now<start)return "upcoming";
 if(now<=end)return "available";
 return "expired";
}
function date(v?:string|null){return formatISTDateTime(v,"Not scheduled");}
function statusLabel(value:Category){return ({available:"Available now",upcoming:"Upcoming",expired:"Expired / Unattempted",unscheduled:"Not scheduled",completed:"Completed"} as Record<Category,string>)[value];}
function statusTone(value:Category){return ({available:"border-emerald-400/35 bg-emerald-500/10 text-emerald-200",upcoming:"border-sky-400/35 bg-sky-500/10 text-sky-200",expired:"border-rose-400/35 bg-rose-500/10 text-rose-200",unscheduled:"border-amber-400/35 bg-amber-500/10 text-amber-200",completed:"border-cyan-400/35 bg-cyan-500/10 text-cyan-200"} as Record<Category,string>)[value];}
export default function TrackStudentPage(){
 const params=useParams<{studentId:string}>(),router=useRouter(),studentId=Number(params.studentId);
 const [student,setStudent]=useState<Student|null>(null),[active,setActive]=useState<OverviewFilter>("all"),[loading,setLoading]=useState(true),[error,setError]=useState("");
 const load=useCallback(async()=>{
  setLoading(true);setError("");
  try{
   const token=localStorage.getItem("examguard_access_token");if(!token){router.replace("/login");return;}
   const [profileR,dataR]=await Promise.all([
    fetch(`${API_URL}/users/me`,{headers:{Authorization:`Bearer ${token}`},cache:"no-store"}),
    fetch(`${API_URL}/admin/student-performance`,{headers:{Authorization:`Bearer ${token}`},cache:"no-store"})
   ]);
   const profile=await profileR.json().catch(()=>({})),data=await dataR.json().catch(()=>({}));
   if(!profileR.ok||!dataR.ok)throw new Error(data.detail||"Unable to load student tracking.");
   if(profile.role!=="admin"){router.replace("/login");return;}
   const found=(Array.isArray(data.students)?data.students:[]).find((s:Student)=>Number(s.student_id)===studentId);
   if(!found)throw new Error("Student record was not found.");
   setStudent(found);
  }catch(e){setError(e instanceof Error?e.message:"Unable to load student tracking.");}
  finally{setLoading(false);}
 },[router,studentId]);
 useEffect(()=>{void load();},[load]);
 const now=Date.now();
 const groups=useMemo(()=>{
  const all=student?.attempts||[];
  return {
   upcoming:all.filter(a=>category(a,now)==="upcoming"),
   available:all.filter(a=>category(a,now)==="available"),
   expired:all.filter(a=>category(a,now)==="expired"),
   unscheduled:all.filter(a=>category(a,now)==="unscheduled"),
   completed:all.filter(a=>category(a,now)==="completed")
  };
 },[student,now]);
 const attempts=student?.attempts||[];
 const completed=groups.completed;
 const labels:Record<Group,string>={available:"Available",upcoming:"Upcoming",expired:"Expired / Unattempted",unscheduled:"Unscheduled"};
 const overviewCounts:Record<OverviewFilter,number>={all:attempts.length,available:groups.available.length,completed:completed.length,upcoming:groups.upcoming.length,expired:groups.expired.length,unscheduled:groups.unscheduled.length};
 const overviewCards:Array<{key:OverviewFilter;label:string;color:string}>= [
  {key:"available",label:"Available",color:"text-emerald-300"},
  {key:"completed",label:"Completed",color:"text-cyan-300"},
  {key:"upcoming",label:"Upcoming",color:"text-sky-300"},
  {key:"expired",label:"Expired / Unattempted",color:"text-rose-300"},
  {key:"unscheduled",label:"Unscheduled",color:"text-amber-300"}
 ];
 const visibleAttempts=active==="all"?attempts:active==="completed"?completed:groups[active];
 if(loading)return <main className="min-h-screen bg-slate-950 p-10 text-center text-slate-300">Loading student overview...</main>;
 return <main className="min-h-screen bg-slate-950 text-white">
  <header className="border-b border-white/10 bg-slate-900"><div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-5 py-5"><div><Link href="/admin/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">Track Users / Student</p></div><AdminSectionNavigation previousHref="/admin/track-users/students" previousLabel="Students"/></div></header>
  <div className="mx-auto max-w-7xl px-5 py-8">
   {error&&<p role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-red-300">{error}</p>}
   {student&&<>
    <div className="flex flex-wrap items-end justify-between gap-4"><div><h1 className="text-3xl font-bold">{student.student_name}</h1><p className="mt-2 text-sm text-slate-400">{student.student_email} · {student.department||"Department not set"} · Student ID {student.student_id}</p></div><button onClick={load} className="rounded-lg border border-white/20 px-4 py-2 text-sm">Refresh</button></div>
    <section className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4" aria-label="Student examination overview">
     <button type="button" onClick={()=>setActive("all")} aria-pressed={active==="all"} className={`rounded-xl border bg-slate-900 p-4 text-left transition hover:border-cyan-400/40 focus:outline-none focus:ring-2 focus:ring-cyan-300 ${active==="all"?"border-cyan-400/50":"border-white/10"}`}><p className="text-sm text-slate-400">All examinations <span aria-hidden="true">↗</span></p><p className="mt-2 text-2xl font-bold tabular-nums text-blue-300">{attempts.length}</p></button>
     {overviewCards.map(card=><button type="button" key={card.key} onClick={()=>setActive(card.key)} aria-label={`View ${card.label} examinations`} aria-pressed={active===card.key} className={`rounded-xl border bg-slate-900 p-4 text-left transition hover:border-cyan-400/40 focus:outline-none focus:ring-2 focus:ring-cyan-300 ${active===card.key?"border-cyan-400/50":"border-white/10"}`}><p className="text-sm text-slate-400">{card.label} <span aria-hidden="true">↗</span></p><p className={`mt-2 text-2xl font-bold tabular-nums ${card.color}`}>{overviewCounts[card.key]}</p></button>)}
    </section>
    <section id="student-examinations" className="mt-7 scroll-mt-6 rounded-2xl border border-white/10 bg-slate-900 p-5">
     <div className="mb-3 text-sm font-semibold text-cyan-200">Showing: {active==="all"?"All examinations":active==="completed"?"Completed":labels[active]}</div>
     <div className="flex flex-wrap gap-2"><button type="button" onClick={()=>setActive("all")} className={active==="all"?"rounded-lg bg-cyan-600 px-4 py-2 text-sm font-semibold":"rounded-lg border border-white/15 px-4 py-2 text-sm text-slate-300"}>All ({attempts.length})</button>{(["available","completed","upcoming","expired","unscheduled"] as OverviewFilter[]).map(key=><button key={key} onClick={()=>setActive(key)} className={active===key?"rounded-lg bg-cyan-600 px-4 py-2 text-sm font-semibold":"rounded-lg border border-white/15 px-4 py-2 text-sm text-slate-300"}>{key==="expired"?"Expired / Unattempted":key[0].toUpperCase()+key.slice(1)} ({overviewCounts[key]})</button>)}</div>
     <div className="mt-5 space-y-3">{visibleAttempts.length===0?<p className="py-10 text-center text-slate-400">No examinations in this section.</p>:visibleAttempts.map(a=><Link key={a.assignment_id} href={`/admin/track-users/students/${studentId}/examinations/${a.exam_id}`} className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-white/10 bg-slate-800/60 p-4 hover:bg-white/5"><span><span className="block font-semibold">{a.exam_title}</span><span className="mt-1 block text-xs text-slate-400">{a.exam_subject||"No subject"} · {date(a.exam_start_time)} – {date(a.exam_end_time)}</span><span className="mt-2 flex flex-wrap items-center gap-2 text-xs"><span className={`rounded-full border px-2.5 py-1 font-semibold ${statusTone(category(a,now))}`}>{statusLabel(category(a,now))}</span><span className="rounded-full border border-cyan-400/25 bg-cyan-500/10 px-2.5 py-1 font-semibold text-cyan-200">Created by: {a.creator_name||"Unknown"}</span></span></span><span className="text-sm font-semibold text-cyan-300">Examination details →</span></Link>)}</div>
    </section>
   </>}
  </div>
 </main>;
}
