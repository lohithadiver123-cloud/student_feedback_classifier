import { useEffect, useState } from "react";
import { apiRequest } from "../api";
import { StatusCounts } from "./Badges";
import ComplaintDetail from "./ComplaintDetail";
import ComplaintTable from "./ComplaintTable";
import DashboardSidebar from "./DashboardSidebar";

function capitalize(str) {
  return str.charAt(0).toUpperCase() + str.slice(1);
}

function roleLabel(role) {
  return role === "erp" ? "ERP" : capitalize(role);
}

export default function FacultyDashboard({ user }) {
  const roles = user.roles || [];
  const tabs = [
    { id: "about_me", label: "About Me" },
    { id: "general", label: "General" },
    ...roles.map((r) => ({ id: `role:${r}`, label: `${roleLabel(r)} (Role)` })),
  ];

  const [activeTab, setActiveTab] = useState("about_me");
  const [items, setItems] = useState([]);
  const [counts, setCounts] = useState({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [search, setSearch] = useState("");

  async function loadComplaints(
    tabId = activeTab,
    status = statusFilter,
    query = search,
    showLoading = true
  ) {
    if (showLoading) setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({ tab: tabId });
      if (status) params.set("status_filter", status);
      if (query.trim()) params.set("search", query.trim());
      const data = await apiRequest(`/api/complaints?${params.toString()}`);
      setItems(data.items || []);
      setCounts(data.counts || {});
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadComplaints(activeTab, statusFilter, search);
  }, [activeTab, statusFilter, search]);

  if (selectedId) {
    return (
      <ComplaintDetail
        categoryId={selectedId}
        onBack={() => setSelectedId(null)}
        onUpdated={() => loadComplaints(activeTab, statusFilter, search)}
      />
    );
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[220px_minmax(0,1fr)]">
      <DashboardSidebar
        title="Staff workspace"
        items={tabs.map((tab) => ({ ...tab, label: tab.label.replace(" (Role)", "") }))}
        activeItem={activeTab}
        onSelect={setActiveTab}
      />
      <div className="min-w-0 space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Complaints</h1>
          <p className="mt-1 text-sm text-slate-600">
            Review and update complaints available to your account.
          </p>
        </div>
        <button
          type="button"
          onClick={() => loadComplaints(activeTab, statusFilter, search)}
          disabled={loading}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-wait disabled:opacity-60"
        >
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      <StatusCounts
        counts={counts}
        activeFilter={statusFilter}
        onFilter={(status) => setStatusFilter((current) => current === status ? "" : status)}
      />

      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <label htmlFor="faculty-complaint-search" className="sr-only">
          Search complaints by title or text
        </label>
        <input
          id="faculty-complaint-search"
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search title or complaint text..."
          className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2.5 text-sm focus:border-slate-500"
        />
        {!loading && !error && (
          <p role="status" className="text-sm text-slate-600">
            {items.length} results
          </p>
        )}
      </div>

      {loading ? (
        <div role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">
          Loading complaints...
        </div>
      ) : error ? (
        <div role="alert" className="rounded-xl border border-red-300 bg-red-50 p-4 text-sm text-red-900">
          <p>{error}</p>
          <button
            type="button"
            onClick={() => loadComplaints(activeTab, statusFilter, search)}
            className="mt-3 font-semibold underline underline-offset-2"
          >
            Try again
          </button>
        </div>
      ) : (
        <ComplaintTable items={items} onSelect={setSelectedId} />
      )}
      </div>
    </div>
  );
}
