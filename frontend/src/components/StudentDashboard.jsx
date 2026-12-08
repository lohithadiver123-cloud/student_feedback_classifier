import { useEffect, useState } from "react";
import { apiRequest } from "../api";
import { SeverityBadge, StatusBadge } from "./Badges";
import StudentPage from "./StudentPage";

function formatDate(value) {
  const date = new Date(value || "");
  return Number.isNaN(date.getTime()) ? "Date unavailable" : date.toLocaleString();
}

export default function StudentDashboard({ student }) {
  const [items, setItems] = useState([]);
  const [submissionJobs, setSubmissionJobs] = useState([]);
  const [section, setSection] = useState("complaints");
  const [submissionNotice, setSubmissionNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  async function loadReports(showLoading = true) {
    if (showLoading) setLoading(true);
    setError("");
    try {
      const response = await apiRequest("/api/student/complaints");
      setItems(response.items || []);
      setSubmissionJobs(response.pending || []);
    } catch (err) {
      setError(err.message || "Could not load your complaints.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { loadReports(); }, []);

  useEffect(() => {
    if (!submissionJobs.some((job) => job.status === "processing")) return undefined;
    const timer = window.setInterval(() => loadReports(false), 2500);
    return () => window.clearInterval(timer);
  }, [submissionJobs]);

  async function handleSubmitted() {
    await loadReports(false);
    setSubmissionNotice("Your complaint was submitted. You can track its status below.");
    setSection("complaints");
  }

  const openCount = items.filter((item) => item.status === "Open").length;
  const progressCount = items.filter((item) => item.status === "In Progress").length;
  const resolvedCount = items.filter((item) => item.status === "Resolved").length;
  const processingCount = submissionJobs.filter((job) => job.status === "processing").length;

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-blue-700">Student portal · {student.usn}</p>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">{section === "complaints" ? "My complaints" : "Submit a complaint"}</h1>
          <p className="mt-1 text-sm text-slate-600">{section === "complaints" ? "Your submissions and their latest status, all in one place." : "Tell the department what happened. Your report will be linked to your account."}</p>
        </div>
        {section === "complaints" && <button type="button" onClick={loadReports} disabled={loading} className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60">{loading ? "Refreshing..." : "Refresh"}</button>}
      </div>

      <nav aria-label="Student portal sections" className="flex gap-2 border-b border-slate-200">
        {[{ id: "complaints", label: "My complaints" }, { id: "submit", label: "Submit a complaint" }].map((tab) => (
          <button key={tab.id} type="button" onClick={() => { setSection(tab.id); setSubmissionNotice(""); }} aria-current={section === tab.id ? "page" : undefined} className={`border-b-2 px-3 py-2.5 text-sm font-medium ${section === tab.id ? "border-blue-600 text-blue-700" : "border-transparent text-slate-600 hover:text-slate-900"}`}>
            {tab.label}
          </button>
        ))}
      </nav>

      {submissionNotice && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">{submissionNotice}</p>}

      {section === "submit" ? <StudentPage student={student} onSubmitted={handleSubmitted} /> : <>
      <section aria-label="Complaint status summary" className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[{ label: "Classifying", value: processingCount }, { label: "Open", value: openCount }, { label: "In progress", value: progressCount }, { label: "Resolved", value: resolvedCount }].map((stat) => (
          <div key={stat.label} className="rounded-lg border border-slate-200 bg-white px-4 py-3">
            <p className="text-sm text-slate-600">{stat.label}</p><p className="mt-1 text-xl font-semibold tabular-nums text-slate-900">{stat.value}</p>
          </div>
        ))}
      </section>

      {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-800"><p>{error}</p><button type="button" onClick={loadReports} className="mt-2 font-semibold underline">Try again</button></div>}
      {loading ? <p role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">Loading your complaints...</p> : !error && items.length === 0 && submissionJobs.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center">
          <h2 className="font-semibold text-slate-900">No tracked complaints yet</h2>
          <p className="mt-1 text-sm text-slate-600">Submit a complaint while signed in and its status will appear here.</p>
          <button type="button" onClick={() => setSection("submit")} className="mt-4 rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-800">Submit a complaint</button>
        </div>
      ) : !error && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <ul className="divide-y divide-slate-100">
            {submissionJobs.map((job) => (
              <li key={job.job_id} className="bg-blue-50/50 p-4 sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${job.status === "processing" ? "bg-blue-100 text-blue-800" : job.status === "failed" ? "bg-red-100 text-red-800" : "bg-amber-100 text-amber-900"}`}>
                    {job.status === "processing" ? "Classifying" : job.status === "failed" ? "Could not finish" : "Not recorded"}
                  </span>
                  <time dateTime={job.created_at} className="text-xs text-slate-500">Submitted {formatDate(job.created_at)}</time>
                </div>
                <p className="mt-3 text-sm leading-6 text-slate-800">{job.raw_text}</p>
                <p role={job.status === "processing" ? "status" : "alert"} className="mt-2 text-xs text-slate-600">
                  {job.status === "processing" ? "Your report is received. It will appear in your complaint list as soon as classification finishes." : job.message}
                </p>
              </li>
            ))}
            {items.map((item) => (
              <li key={item.report_id} className="p-4 sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2"><StatusBadge status={item.status} /><SeverityBadge severity={item.severity} /><span className="font-mono text-xs text-slate-500">{item.grievance_id}</span></div>
                  <time dateTime={item.reported_at} className="text-xs text-slate-500">Submitted {formatDate(item.reported_at)}</time>
                </div>
                <h2 className="mt-3 font-semibold text-slate-900">{item.category_name || "Complaint received"}</h2>
                <p className="mt-1 text-sm leading-6 text-slate-700">{item.raw_text}</p>
                <p className="mt-2 text-xs capitalize text-slate-500">{item.area === "erp" ? "ERP" : item.area}{item.room_number && item.room_number !== "General" ? ` · ${item.room_number}` : ""}</p>
                <p className="mt-1 text-xs text-slate-500">Category context: {item.category_name} ({item.category_id})</p>
                {item.outcome && <p className="mt-3 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-900"><span className="font-semibold">Outcome: </span>{item.outcome}</p>}
                {item.status_history?.length > 0 && <details className="mt-3 text-sm">
                  <summary className="cursor-pointer font-medium text-slate-700">Progress history ({item.status_history.length})</summary>
                  <ul className="mt-2 space-y-2 border-l-2 border-slate-200 pl-3">
                    {item.status_history.map((entry) => <li key={entry.id}><span className="font-medium">{entry.old_status} → {entry.new_status}</span><p className="text-xs text-slate-500">{formatDate(entry.changed_at)} · {entry.changed_by}</p>{entry.note && <p className="mt-1 text-slate-600">{entry.note}</p>}</li>)}
                  </ul>
                </details>}
              </li>
            ))}
          </ul>
        </div>
      )}
      </>}
    </div>
  );
}
