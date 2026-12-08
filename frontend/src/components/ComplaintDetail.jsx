import { useEffect, useState } from "react";
import { apiRequest } from "../api";
import { SeverityBadge, StatusBadge } from "./Badges";

function relativeDate(value) {
  const timestamp = Date.parse(value || "");
  if (Number.isNaN(timestamp)) return "Date unavailable";
  const days = Math.max(0, Math.floor((Date.now() - timestamp) / 86_400_000));
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return `${days} days ago`;
}

function formattedDate(value) {
  const date = new Date(value || "");
  return Number.isNaN(date.getTime()) ? value || "Date unavailable" : date.toLocaleString();
}

export default function ComplaintDetail({ categoryId, onBack, onUpdated }) {
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  async function loadDetail() {
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest(`/api/complaints/${categoryId}`);
      setDetail(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadDetail();
  }, [categoryId]);

  if (loading) {
    return <div role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">Loading complaint details...</div>;
  }

  if (error && !detail) {
    return (
      <div className="space-y-4">
        <button type="button" onClick={onBack} className="text-sm font-semibold text-slate-900 underline underline-offset-2">
          Back to complaints
        </button>
        <div role="alert" className="rounded-xl border border-red-300 bg-red-50 p-4 text-sm text-red-900">{error}</div>
      </div>
    );
  }

  const { category, complaints } = detail;
  const reportCount = Number(category.complaint_count) || 0;
  const studentCount = Number(category.unique_student_count) || 0;

  return (
    <div className="space-y-6">
      <button type="button" onClick={onBack} className="text-sm font-semibold text-slate-900 underline underline-offset-2">
        Back to complaints
      </button>

      <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-xs font-medium text-slate-500">
              {category.category_id} · Area: {category.area === "erp" ? "ERP" : category.area}
            </p>
            <h1 className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">{category.category_name}</h1>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <SeverityBadge severity={category.severity} />
            <StatusBadge status={category.status} />
            {category.is_sensitive && (
              <span className="rounded-full border border-red-300 bg-red-100 px-2.5 py-0.5 text-xs font-medium text-red-800">
                Sensitive (HOD only)
              </span>
            )}
            {category.requires_review && (
              <span className="rounded-full border border-amber-300 bg-amber-100 px-2.5 py-0.5 text-xs font-medium text-amber-800">
                Awaiting Review
              </span>
            )}
          </div>
        </div>

        <p className="text-sm leading-6 text-slate-700">{category.description}</p>

        <div className="grid grid-cols-1 gap-3 border-t border-slate-100 pt-4 text-sm sm:grid-cols-3">
          <div>
            <span className="text-slate-500">Target:</span>{" "}
            <span className="font-medium text-slate-900">{category.entity_name} ({category.target_type})</span>
          </div>
          <div>
            <span className="text-slate-500">Location:</span>{" "}
            <span className="font-medium text-slate-900">{category.room_number}</span>
          </div>
          <div>
            <span className="font-medium text-slate-900">
              {reportCount} {reportCount === 1 ? "report" : "reports"}
            </span>
            <span className="ml-2 text-slate-700">
              {category.resolved_count || 0} resolved · {category.open_count || 0} open · {category.in_progress_count || 0} in progress
            </span>
            {studentCount > 0 && (
              <span className="ml-2 text-slate-700">
                {studentCount} {studentCount === 1 ? "student" : "students"}
              </span>
            )}
          </div>
        </div>
        {category.urgency_reason && (
          <p className="text-xs text-slate-500">Urgency note: {category.urgency_reason}</p>
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-slate-900">Individual grievances ({complaints.length})</h2>
        {complaints.length === 0 ? (
          <p className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">No individual report text is available.</p>
        ) : complaints.map((complaint) => (
          <GrievanceCard key={complaint.id} complaint={complaint} onUpdated={async () => { await loadDetail(); if (onUpdated) onUpdated(); }} />
        ))}
      </section>
    </div>
  );
}

function GrievanceCard({ complaint, onUpdated }) {
  const [status, setStatus] = useState(complaint.status || "Open");
  const [note, setNote] = useState("");
  const [outcome, setOutcome] = useState(complaint.outcome || "");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function saveStatus(event) {
    event.preventDefault();
    if (status === "Resolved" && complaint.status !== "Resolved" && !window.confirm("Resolve this individual grievance?")) return;
    setSaving(true);
    setError("");
    setMessage("");
    try {
      await apiRequest(`/api/grievances/${complaint.id}/status`, {
        method: "PATCH",
        body: JSON.stringify({ status, note, outcome }),
      });
      setNote("");
      setMessage("This grievance was updated.");
      await onUpdated();
    } catch (err) {
      setError(err.message || "Could not update this grievance.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2"><span className="font-mono text-xs text-slate-500">{complaint.grievance_id}</span><StatusBadge status={complaint.status} /></div>
        <time dateTime={complaint.reported_at} className="text-xs text-slate-500">Submitted {formattedDate(complaint.reported_at)}</time>
      </div>
      <p className="mt-3 text-sm leading-6 text-slate-800">{complaint.raw_text}</p>
      <p className="mt-2 text-xs text-slate-500">Category context: {complaint.category_id} · {complaint.room_number || "General"}</p>
      {complaint.outcome && <p className="mt-3 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-900"><span className="font-semibold">Outcome: </span>{complaint.outcome}</p>}
      <form onSubmit={saveStatus} className="mt-4 space-y-3 border-t border-slate-100 pt-4">
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-sm font-medium text-slate-700">Individual status
            <select value={status} onChange={(event) => setStatus(event.target.value)} className="mt-1 block rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
              {["Open", "In Progress", "Resolved"].map((value) => <option key={value}>{value}</option>)}
            </select>
          </label>
          <label className="min-w-52 flex-1 text-sm font-medium text-slate-700">Progress note
            <input value={note} maxLength={500} onChange={(event) => setNote(event.target.value)} placeholder="Action taken or next step" className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" />
          </label>
        </div>
        {status === "Resolved" && <label className="block text-sm font-medium text-slate-700">Resolution explanation
          <textarea value={outcome} maxLength={1000} onChange={(event) => setOutcome(event.target.value)} placeholder="Explain how this specific issue was resolved" rows={2} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" />
        </label>}
        {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
        {message && <p role="status" className="text-sm text-emerald-800">{message}</p>}
        <button type="submit" disabled={saving} className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-60">{saving ? "Saving..." : "Save grievance update"}</button>
      </form>
      <div className="mt-4 border-t border-slate-100 pt-3">
        <h3 className="text-sm font-semibold text-slate-900">Progress history ({complaint.status_history?.length || 0})</h3>
        {!complaint.status_history?.length ? <p className="mt-1 text-sm text-slate-600">No individual updates yet.</p> : (
          <ul className="mt-2 space-y-2">
            {complaint.status_history.map((entry) => <li key={entry.id} className="text-sm text-slate-700"><span className="font-medium">{entry.old_status} → {entry.new_status}</span> · {formattedDate(entry.changed_at)}{entry.note ? <p className="mt-1">{entry.note}</p> : null}<p className="text-xs text-slate-500">Updated by {entry.changed_by}</p></li>)}
          </ul>
        )}
      </div>
    </article>
  );
}
