import { useEffect, useState } from "react";
import { apiRequest } from "../api";
import { SeverityBadge } from "./Badges";
import ComplaintDetail from "./ComplaintDetail";
import ComplaintTable, { isNeedsAttention } from "./ComplaintTable";
import HodFacultyPanel from "./HodFacultyPanel";
import DashboardSidebar from "./DashboardSidebar";

const TARGET_TYPES = ["Faculty", "Lab", "Classroom", "General"];

function areaLabel(area) {
  return area === "erp" ? "ERP" : area;
}

function groupLocationComplaints(items, kind) {
  const matching = items.filter((item) => kind === "lab"
    ? item.target_type === "Lab"
    : item.target_type !== "Lab" && item.room_number && item.room_number !== "General");
  const groups = new Map();
  matching.forEach((item) => {
    const name = kind === "lab"
      ? (item.entity_name && item.entity_name !== "General" ? item.entity_name : item.room_number)
      : item.room_number;
    if (!name || name === "General") return;
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(item);
  });
  return [...groups.entries()]
    .map(([name, groupItems]) => ({
      name,
      items: groupItems,
      reports: groupItems.reduce((sum, item) => sum + (Number(item.complaint_count) || 0), 0),
    }))
    .sort((a, b) => b.reports - a.reports || a.name.localeCompare(b.name));
}

function categoryHasGrievanceStatus(item, status) {
  const counts = item.status_counts || {};
  const reportCount = Object.values(counts).reduce((sum, value) => sum + Number(value || 0), 0);
  return reportCount ? Number(counts[status] || 0) > 0 : item.status === status;
}

function DailyComplaintsChart({ reports, error }) {
  const peak = Math.max(1, ...reports.map((day) => day.count));
  const total = reports.reduce((sum, day) => sum + day.count, 0);
  const peakDay = reports.find((day) => day.count === peak && day.count > 0);
  const formatDay = (value) => new Date(`${value}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" });

  return (
    <section aria-labelledby="daily-complaints-heading" className="rounded-xl border border-slate-200 bg-white p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 id="daily-complaints-heading" className="text-base font-semibold text-slate-900">Daily complaints</h2>
          <p className="mt-1 text-sm text-slate-500">Reports received each day · last 14 days</p>
        </div>
        <div className="flex gap-5 text-right">
          <div><p className="text-xs text-slate-500">Total reports</p><p className="mt-1 text-lg font-semibold tabular-nums text-slate-900">{total}</p></div>
          <div><p className="text-xs text-slate-500">Busiest day</p><p className="mt-1 text-sm font-semibold text-slate-900">{peakDay ? formatDay(peakDay.date) : "—"}</p></div>
        </div>
      </div>
      {error ? (
        <p role="status" className="mt-5 text-sm text-slate-500">Daily totals are unavailable right now.</p>
      ) : reports.length ? (
        <div role="img" aria-label={`Daily complaints for the last ${reports.length} days. ${total} reports total.`} className="mt-5 grid h-44 grid-cols-7 items-end gap-x-2 gap-y-1 sm:grid-cols-14">
          {reports.map((day) => (
            <div key={day.date} title={`${formatDay(day.date)}: ${day.count} ${day.count === 1 ? "complaint" : "complaints"}`} className="flex h-full min-w-0 flex-col items-center justify-end gap-1">
              <span className="text-[10px] font-medium tabular-nums text-slate-500">{day.count || ""}</span>
              <div className="flex h-28 w-full items-end rounded-t bg-slate-50">
                <div className="w-full rounded-t bg-blue-600" style={{ height: day.count ? `${Math.max(5, (day.count / peak) * 100)}%` : "2px" }} />
              </div>
              <span className="whitespace-nowrap text-[10px] text-slate-500">{formatDay(day.date)}</span>
            </div>
          ))}
        </div>
      ) : (
        <p className="mt-5 text-sm text-slate-500">Daily totals will appear when reports are received.</p>
      )}
    </section>
  );
}

function LocationBreakdown({ items, kind, onSelect }) {
  const groups = groupLocationComplaints(items, kind);
  const noun = kind === "lab" ? "lab" : "room";
  if (!groups.length) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center">
        <h2 className="font-semibold text-slate-900">No {noun} complaints yet</h2>
        <p className="mt-1 text-sm text-slate-600">Complaints need a specific {noun} or location to appear here.</p>
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-500">{groups.length} {noun}{groups.length === 1 ? "" : "s"} with complaints</p>
      {groups.map((group) => (
        <section key={group.name} className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-3">
            <h2 className="font-semibold text-slate-900">{group.name}</h2>
            <span className="text-sm text-slate-500">{group.reports} {group.reports === 1 ? "report" : "reports"} · {group.items.length} categories</span>
          </div>
          <ul className="divide-y divide-slate-100">
            {group.items.map((item) => (
              <li key={item.category_id}>
                <button type="button" onClick={() => onSelect(item.category_id)} className="flex w-full flex-wrap items-center justify-between gap-3 px-4 py-3 text-left hover:bg-slate-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-inset focus-visible:outline-blue-600">
                  <span>
                    <span className="block font-medium text-slate-900">{item.category_name || "Complaint"}</span>
                    <span className="mt-1 block text-xs text-slate-500">{areaLabel(item.area)} · {item.complaint_count || 0} reports</span>
                  </span>
                  <span className="flex items-center gap-2"><SeverityBadge severity={item.severity} /><span className="text-xs text-slate-600">{item.status}</span></span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

function CsvImportPanel({ onImported }) {
  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  async function handleSubmit(event) {
    event.preventDefault();
    if (!file) return;
    setError("");
    setResult(null);
    setUploading(true);
    try {
      const content = await file.text();
      const response = await apiRequest("/api/hod/import-csv", {
        method: "POST",
        body: JSON.stringify({ filename: file.name, content }),
      });
      setResult(response);
      onImported();
    } catch (err) {
      setError(err.message || "The CSV could not be imported.");
    } finally {
      setUploading(false);
    }
  }

  return (
    <section className="max-w-3xl rounded-xl border border-slate-200 bg-white p-5 sm:p-7">
      <h2 className="text-lg font-semibold text-slate-900">Import complaints from CSV</h2>
      <p className="mt-1 max-w-2xl text-sm leading-6 text-slate-600">
        Upload a complaint dataset to classify and add it to the department queue. The importer detects the complaint text column automatically.
      </p>
      <form onSubmit={handleSubmit} className="mt-6 space-y-4">
        <label htmlFor="hod-csv-file" className="block text-sm font-medium text-slate-700">CSV file</label>
        <input
          id="hod-csv-file"
          type="file"
          accept=".csv,text/csv"
          onChange={(event) => { setFile(event.target.files?.[0] || null); setResult(null); setError(""); }}
          className="block w-full rounded-lg border border-slate-300 bg-white text-sm text-slate-700 file:mr-4 file:border-0 file:border-r file:border-slate-200 file:bg-slate-50 file:px-4 file:py-3 file:text-sm file:font-semibold file:text-slate-700 hover:file:bg-slate-100"
        />
      <p className="text-xs leading-5 text-slate-500">CSV only · Maximum 2 MB · Include a column containing complaint text. Larger imports can take a few minutes; temporary AI provider rate limits are retried automatically.</p>
        {file && <p className="text-sm text-slate-600">Selected: {file.name}</p>}
        {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">{error}</p>}
        {result && (
          <div role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900">
            <p className="font-semibold">Import complete: {result.filename}</p>
            <p className="mt-1">{result.processed_complaints} complaints added · {result.review_count} sent for HOD review · {result.skipped_rows} non-actionable rows skipped</p>
          </div>
        )}
        <button
          type="submit"
          disabled={!file || uploading}
          className="rounded-md bg-blue-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-blue-800 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {uploading ? "Importing and classifying..." : "Import CSV"}
        </button>
      </form>
    </section>
  );
}

function ReviewCard({ item, onResolved, areas, coordinators }) {
  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(true);
  const [detailError, setDetailError] = useState("");
  const [form, setForm] = useState({
    category_name: item.category_name || "",
    issue_type: item.issue_type || "",
    area: item.area || "other",
    target_type: item.target_type || "General",
    entity_name: item.entity_name || "General",
    room_number: item.room_number || "General",
    keep_sensitive: Boolean(item.is_sensitive),
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const coordinatorNames = coordinators?.[item.area] || [];

  useEffect(() => {
    setDetailLoading(true);
    setDetailError("");
    apiRequest(`/api/complaints/${item.category_id}`)
      .then(setDetail)
      .catch((err) => setDetailError(err.message || "Could not load the original reports."))
      .finally(() => setDetailLoading(false));
  }, [item.category_id]);

  async function handleResolve(e) {
    e.preventDefault();
    setSaving(true);
    setError("");
    try {
      await apiRequest(`/api/hod/review-queue/${item.category_id}`, {
        method: "POST",
        body: JSON.stringify(form),
      });
      onResolved();
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <span className="font-mono text-xs text-slate-500">{item.category_id}</span>
          <h3 className="text-base font-semibold text-slate-900">{item.category_name}</h3>
          <p className="mt-2 text-sm text-slate-700">
            About: {item.entity_name || "General"}
          </p>
          <p className="mt-1 text-sm text-slate-700">
            Coordinator: {coordinatorNames.length ? coordinatorNames.join(", ") : "No coordinator"}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <SeverityBadge severity={item.severity} />
          {item.is_sensitive && (
            <span className="rounded-full border border-red-200 bg-red-100 px-2.5 py-0.5 text-xs font-medium text-red-800">
              Sensitive
            </span>
          )}
        </div>
      </div>

      {detailLoading && (
        <p role="status" className="text-sm text-slate-600">Loading original reports...</p>
      )}
      {detailError && (
        <p role="alert" className="rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-900">
          {detailError}
        </p>
      )}
      {detail?.complaints?.length > 0 && (
        <div className="rounded-md bg-slate-50 p-3 text-sm text-slate-800">
          <p className="text-sm font-semibold text-slate-800">Original reports</p>
          <ul className="mt-1 space-y-1">
            {detail.complaints.map((c) => (
              <li key={c.id}>• {c.raw_text}</li>
            ))}
          </ul>
        </div>
      )}

      <form onSubmit={handleResolve} className="space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor={`review-title-${item.category_id}`} className="block text-sm font-medium text-slate-700">Confirmed title</label>
            <input
              id={`review-title-${item.category_id}`}
              type="text"
              required
              value={form.category_name}
              onChange={(e) => setForm({ ...form, category_name: e.target.value })}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500"
            />
          </div>
          <div>
            <label htmlFor={`review-issue-${item.category_id}`} className="block text-sm font-medium text-slate-700">Issue type</label>
            <input
              id={`review-issue-${item.category_id}`}
              type="text"
              required
              value={form.issue_type}
              onChange={(e) => setForm({ ...form, issue_type: e.target.value })}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500"
            />
          </div>
          <div>
            <label htmlFor={`review-area-${item.category_id}`} className="block text-sm font-medium text-slate-700">Area</label>
            <select
              id={`review-area-${item.category_id}`}
              value={form.area}
              onChange={(e) => setForm({ ...form, area: e.target.value })}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500"
            >
              {areas.map((a) => (
                <option key={a} value={a}>{areaLabel(a)}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor={`review-target-${item.category_id}`} className="block text-sm font-medium text-slate-700">Target type</label>
            <select
              id={`review-target-${item.category_id}`}
              value={form.target_type}
              onChange={(e) => setForm({ ...form, target_type: e.target.value })}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500"
            >
              {TARGET_TYPES.map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor={`review-entity-${item.category_id}`} className="block text-sm font-medium text-slate-700">Entity, person, or place</label>
            <input
              id={`review-entity-${item.category_id}`}
              type="text"
              required
              value={form.entity_name}
              onChange={(e) => setForm({ ...form, entity_name: e.target.value })}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500"
            />
          </div>
          <div>
            <label htmlFor={`review-room-${item.category_id}`} className="block text-sm font-medium text-slate-700">Room or location</label>
            <input
              id={`review-room-${item.category_id}`}
              type="text"
              value={form.room_number}
              onChange={(e) => setForm({ ...form, room_number: e.target.value })}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500"
            />
          </div>
        </div>

        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input
            id={`review-sensitive-${item.category_id}`}
            type="checkbox"
            checked={form.keep_sensitive}
            onChange={(e) => setForm({ ...form, keep_sensitive: e.target.checked })}
            className="rounded border-slate-300 text-slate-700 focus:ring-slate-700"
          />
          Keep marked sensitive (HOD only)
        </label>

        {error && <p role="alert" className="text-sm text-red-800">{error}</p>}

        <button
          type="submit"
          disabled={saving}
          className="rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-wait disabled:opacity-60"
        >
          {saving ? "Saving..." : "Approve Classification"}
        </button>
      </form>
    </div>
  );
}

function FacultyRolesPanel() {
  const [users, setUsers] = useState([]);
  const [availableEntities, setAvailableEntities] = useState([]);
  const [availableRoles, setAvailableRoles] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [savingUsername, setSavingUsername] = useState("");
  const [creatingUser, setCreatingUser] = useState(false);

  const [newUser, setNewUser] = useState({
    username: "",
    password: "",
    entitiesText: "",
    roles: [],
  });

  async function loadUsers() {
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest("/api/hod/users");
      setUsers(data.users || []);
      setAvailableEntities(data.available_entities || []);
      setAvailableRoles(data.available_roles || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadUsers();
  }, []);

  async function handleSaveUser(u, entitiesText, roles) {
    setError("");
    setMessage("");
    setSavingUsername(u.username);
    const entities = entitiesText
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      await apiRequest(`/api/hod/users/${encodeURIComponent(u.username)}`, {
        method: "PATCH",
        body: JSON.stringify({ entities, roles }),
      });
      setMessage(`Updated access for ${u.username}.`);
      await loadUsers();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingUsername("");
    }
  }

  async function handleCreateFaculty(e) {
    e.preventDefault();
    setError("");
    setMessage("");
    setCreatingUser(true);
    const entities = newUser.entitiesText
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      await apiRequest("/api/hod/users", {
        method: "POST",
        body: JSON.stringify({
          username: newUser.username.trim(),
          password: newUser.password,
          role: "faculty",
          entities,
          roles: newUser.roles,
        }),
      });
      setMessage(`Created faculty account '${newUser.username.trim()}'.`);
      setNewUser({ username: "", password: "", entitiesText: "", roles: [] });
      await loadUsers();
    } catch (err) {
      setError(err.message);
    } finally {
      setCreatingUser(false);
    }
  }

  if (loading) {
    return <div role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">Loading staff accounts...</div>;
  }

  return (
    <div className="space-y-6">
      {error && <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-900">{error}</div>}
      {message && <div role="status" className="rounded-lg border border-green-300 bg-green-50 p-3 text-sm text-green-900">{message}</div>}

      <div className="space-y-4">
        {users.length === 0 && (
          <p className="rounded-xl border border-slate-200 bg-white p-5 text-sm text-slate-700">
            No staff accounts are available yet.
          </p>
        )}
        {users.map((u) => (
          <UserAccessCard
            key={u.username}
            user={u}
            availableRoles={availableRoles}
            availableEntities={availableEntities}
            onSave={handleSaveUser}
            saving={savingUsername === u.username}
          />
        ))}
      </div>

      <div className="rounded-lg border border-slate-200 bg-white p-5">
        <h3 className="text-base font-semibold text-slate-900">Add faculty account</h3>
        <form onSubmit={handleCreateFaculty} className="mt-4 space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="new-faculty-username" className="block text-sm font-medium text-slate-700">Username</label>
              <input
                id="new-faculty-username"
                type="text"
                required
                minLength={3}
                value={newUser.username}
                onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500"
              />
            </div>
            <div>
              <label htmlFor="new-faculty-password" className="block text-sm font-medium text-slate-700">Password (minimum 12 characters)</label>
              <input
                id="new-faculty-password"
                type="password"
                required
                minLength={12}
                value={newUser.password}
                onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500"
              />
            </div>
          </div>

          <div>
            <label htmlFor="new-faculty-entities" className="block text-sm font-medium text-slate-700">
              Assigned Faculty / Lab Entities (comma-separated)
            </label>
            <input
              id="new-faculty-entities"
              type="text"
              placeholder="e.g., Prof. Surabhi"
              value={newUser.entitiesText}
              onChange={(e) => setNewUser({ ...newUser, entitiesText: e.target.value })}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500"
            />
          </div>

          <div>
            <span className="block text-sm font-medium text-slate-700">Coordinator roles</span>
            <div className="mt-1.5 flex flex-wrap gap-3">
              {availableRoles.map((roleName) => (
                <label key={roleName} className="flex items-center gap-1.5 text-sm capitalize text-slate-700">
                  <input
                    type="checkbox"
                    checked={newUser.roles.includes(roleName)}
                    onChange={(e) => {
                      const next = e.target.checked
                        ? [...newUser.roles, roleName]
                        : newUser.roles.filter((r) => r !== roleName);
                      setNewUser({ ...newUser, roles: next });
                    }}
                    className="rounded border-slate-300 text-slate-700 focus:ring-slate-700"
                  />
                  {areaLabel(roleName)}
                </label>
              ))}
            </div>
          </div>

          <button
            type="submit"
            disabled={creatingUser}
            className="rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-wait disabled:opacity-60"
          >
            {creatingUser ? "Creating account..." : "Create faculty account"}
          </button>
        </form>
      </div>
    </div>
  );
}

function UserAccessCard({ user, availableRoles, availableEntities, onSave, saving }) {
  const [entitiesText, setEntitiesText] = useState((user.entities || []).join(", "));
  const [roles, setRoles] = useState(user.roles || []);
  const displayName = user.entities?.find((entity) => entity?.trim()) || user.username;

  useEffect(() => {
    setEntitiesText((user.entities || []).join(", "));
    setRoles(user.roles || []);
  }, [user]);

  return (
    <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <span className="font-semibold text-slate-900">{displayName}</span>
          {displayName !== user.username && (
            <span className="ml-2 text-sm text-slate-600">({user.username})</span>
          )}
          <span className="ml-2 rounded bg-slate-100 px-2 py-0.5 text-xs font-medium uppercase text-slate-700">
            {user.role}
          </span>
        </div>
        {!user.enabled && <span className="text-xs font-medium text-red-600">Disabled</span>}
      </div>

      {user.role === "faculty" ? (
        <div className="space-y-3">
          <div>
            <label htmlFor={`entities-${user.username}`} className="block text-sm font-medium text-slate-700">
              Assigned Entities (comma-separated, e.g. {availableEntities.slice(0, 3).join(", ")})
            </label>
            <input
              id={`entities-${user.username}`}
              type="text"
              value={entitiesText}
              onChange={(e) => setEntitiesText(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-500"
            />
          </div>

          <div>
            <span className="block text-sm font-medium text-slate-700">Coordinator roles</span>
            <div className="mt-1.5 flex flex-wrap gap-3">
              {availableRoles.map((roleName) => (
                <label key={roleName} className="flex items-center gap-1.5 text-sm capitalize text-slate-700">
                  <input
                    type="checkbox"
                    checked={roles.includes(roleName)}
                    onChange={(e) => {
                      setRoles(
                        e.target.checked
                          ? [...roles, roleName]
                          : roles.filter((r) => r !== roleName)
                      );
                    }}
                    className="rounded border-slate-300 text-slate-700 focus:ring-slate-700"
                  />
                  {areaLabel(roleName)}
                </label>
              ))}
            </div>
          </div>

          <button
            type="button"
            onClick={() => onSave(user, entitiesText, roles)}
            disabled={saving}
            className="rounded-lg bg-indigo-600 px-3 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-wait disabled:opacity-60"
          >
            {saving ? "Saving..." : "Save roles"}
          </button>
        </div>
      ) : (
        <p className="text-xs text-slate-500">HOD account has full department access.</p>
      )}
    </div>
  );
}

export default function HodDashboard() {
  const [activeTab, setActiveTab] = useState("all");
  const [items, setItems] = useState([]);
  const [reviewItems, setReviewItems] = useState([]);
  const [staffUsers, setStaffUsers] = useState([]);
  const [availableAreas, setAvailableAreas] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState(null);
  const [actionMessage, setActionMessage] = useState("");

  const [refreshToken, setRefreshToken] = useState(0);
  const [areaFilter, setAreaFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [severityFilter, setSeverityFilter] = useState("");
  const [search, setSearch] = useState("");
  const [summaryFilter, setSummaryFilter] = useState("");
  const [dailyReports, setDailyReports] = useState([]);
  const [dailyReportsError, setDailyReportsError] = useState(false);

  async function loadAll(showLoading = true) {
    if (showLoading) setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams();
      if (areaFilter) params.set("area", areaFilter);
      if (severityFilter) params.set("severity", severityFilter);
      if (search.trim()) params.set("search", search.trim());
      const filterQuery = params.toString();
      const suffix = filterQuery ? `?${filterQuery}` : "";

      const [complaintsRes, reviewRes, usersRes] = await Promise.all([
        apiRequest(`/api/complaints${suffix}`),
        apiRequest(`/api/hod/review-queue${suffix}`),
        apiRequest("/api/hod/users"),
      ]);
      setItems(complaintsRes.items || []);
      setReviewItems(reviewRes.items || []);
      setStaffUsers(usersRes.users || []);
      setAvailableAreas(usersRes.available_areas || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadAll();
  }, [areaFilter, severityFilter, search, refreshToken]);

  useEffect(() => {
    apiRequest("/api/hod/daily-reports?days=14")
      .then((data) => { setDailyReports(data.items || []); setDailyReportsError(false); })
      .catch(() => setDailyReportsError(true));
  }, [refreshToken]);

  const coordinatorAccountsByArea = {};
  staffUsers.forEach((staff) => {
    if (staff.role !== "faculty") return;
    const displayName = staff.entities?.find((entity) => entity?.trim()) || staff.username;
    (staff.roles || []).forEach((role) => {
      const area = role.toLowerCase();
      if (!coordinatorAccountsByArea[area]) coordinatorAccountsByArea[area] = [];
      coordinatorAccountsByArea[area].push({ displayName, username: staff.username });
    });
  });
  const coordinatorsByArea = Object.fromEntries(
    Object.entries(coordinatorAccountsByArea).map(([area, coordinators]) => {
      const nameCounts = coordinators.reduce((countsByName, coordinator) => {
        countsByName[coordinator.displayName] = (countsByName[coordinator.displayName] || 0) + 1;
        return countsByName;
      }, {});
      return [
        area,
        coordinators.map(({ displayName, username }) =>
          nameCounts[displayName] > 1 ? `${displayName} (${username})` : displayName
        ),
      ];
    })
  );

  const statusCounts = items.reduce(
    (result, item) => {
      const reportCounts = item.status_counts || {};
      const countTotal = Object.values(reportCounts).reduce((sum, value) => sum + Number(value || 0), 0);
      Object.keys(result).forEach((status) => {
        result[status] += countTotal ? Number(reportCounts[status] || 0) : (item.status === status ? Number(item.complaint_count || 1) : 0);
      });
      return result;
    },
    { Open: 0, "In Progress": 0, Resolved: 0 }
  );
  const attentionCount = items.filter(isNeedsAttention).length;
  const roomGroups = groupLocationComplaints(items, "room");
  const labGroups = groupLocationComplaints(items, "lab");
  const visibleReviewItems = statusFilter
    ? reviewItems.filter((item) => categoryHasGrievanceStatus(item, statusFilter))
    : reviewItems;
  const visibleItems = summaryFilter === "attention"
    ? items.filter(isNeedsAttention)
    : summaryFilter === "review"
      ? reviewItems
      : summaryFilter
        ? items.filter((item) => categoryHasGrievanceStatus(item, summaryFilter))
        : statusFilter
          ? items.filter((item) => categoryHasGrievanceStatus(item, statusFilter))
          : items;

  function selectSummary(filter) {
    setSummaryFilter(filter);
    if (filter === "review") {
      setActiveTab("review");
      setStatusFilter("");
    } else {
      setActiveTab("all");
      if (filter === "Open" || filter === "Resolved") setStatusFilter(filter);
      else setStatusFilter("");
    }
  }

  function clearFilters() {
    setSearch("");
    setAreaFilter("");
    setStatusFilter("");
    setSeverityFilter("");
    setSummaryFilter("");
  }

  function refreshDashboard() {
    setRefreshToken((value) => value + 1);
  }

  if (selectedId) {
    return (
      <ComplaintDetail
        categoryId={selectedId}
        onBack={() => setSelectedId(null)}
        onUpdated={loadAll}
      />
    );
  }

  const navigationItems = [
    { id: "all", label: "All complaints", count: items.length },
    { id: "review", label: "Review queue", count: reviewItems.length },
    { id: "room", label: "By room", count: roomGroups.length },
    { id: "lab", label: "By lab", count: labGroups.length },
    { id: "faculty", label: "By faculty" },
    { id: "roles", label: "Faculty & roles" },
    { id: "import", label: "Import CSV" },
  ];

  return (
    <div className="grid gap-6 lg:grid-cols-[220px_minmax(0,1fr)]">
      <DashboardSidebar
        title="Department"
        items={navigationItems}
        activeItem={activeTab}
        onSelect={(tab) => {
          setActiveTab(tab);
          setSummaryFilter("");
        }}
      />
      <div className="min-w-0 space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{activeTab === "room" ? "Complaints by room" : activeTab === "lab" ? "Complaints by lab" : activeTab === "faculty" ? "Complaints by faculty" : activeTab === "roles" ? "Faculty and roles" : activeTab === "import" ? "Import complaints" : activeTab === "review" ? "Review queue" : "Department overview"}</h1>
          <p className="mt-1 text-sm text-slate-600">Review, prioritize, and route department complaints.</p>
        </div>
        <button
          type="button"
          onClick={refreshDashboard}
          disabled={loading}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-wait disabled:opacity-60"
        >
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {activeTab === "all" && <section aria-label="Complaint summary" className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          { id: "review", label: "To review", count: reviewItems.length },
          { id: "attention", label: "Needs attention", count: attentionCount },
          { id: "Open", label: "Open", count: statusCounts.Open },
          { id: "Resolved", label: "Resolved", count: statusCounts.Resolved },
        ].map((card) => (
          <button
            key={card.id}
            type="button"
            onClick={() => selectSummary(card.id)}
            aria-pressed={summaryFilter === card.id}
            className={`rounded-xl border bg-white p-4 text-left ${
              summaryFilter === card.id
                ? "border-indigo-600 ring-1 ring-indigo-600"
                : "border-slate-200 hover:border-slate-400"
            }`}
          >
            <span className="block text-sm font-medium text-slate-700">{card.label}</span>
            <span className="mt-2 block text-2xl font-semibold tabular-nums text-slate-900">{card.count}</span>
            <span className="mt-1 block text-xs text-slate-600">Show these items</span>
          </button>
        ))}
      </section>
      }

      {activeTab === "all" && <DailyComplaintsChart reports={dailyReports} error={dailyReportsError} />}

      {actionMessage && (
        <p role="status" className="rounded-lg border border-green-300 bg-green-50 px-4 py-3 text-sm text-green-900">
          {actionMessage}
        </p>
      )}
      {error && (
        <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-900">
          <p>{error}</p>
          <button type="button" onClick={loadAll} className="mt-3 font-semibold underline underline-offset-2">
            Try again
          </button>
        </div>
      )}

      {(activeTab === "all" || activeTab === "review") && (
        <div className="space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
            <input
              type="search"
              aria-label="Search complaints by title or text"
              placeholder="Search title or complaint text..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="rounded-lg border border-slate-300 px-3 py-2.5 text-sm focus:border-slate-500"
            />
            <select
              aria-label="Filter by area"
              value={areaFilter}
              onChange={(e) => setAreaFilter(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm focus:border-slate-500"
            >
              <option value="">All Areas</option>
              {availableAreas.map((a) => (
                <option key={a} value={a}>{areaLabel(a)}</option>
              ))}
            </select>
            <select
              aria-label="Filter by severity"
              value={severityFilter}
              onChange={(e) => setSeverityFilter(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm focus:border-slate-500"
            >
              <option value="">All Severities</option>
              <option value="Critical">Critical</option>
              <option value="High">High</option>
              <option value="Medium">Medium</option>
              <option value="Low">Low</option>
            </select>
            <div className="flex gap-2">
              <select
                aria-label="Filter by status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setSummaryFilter("");
                }}
                className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm focus:border-slate-500"
              >
                <option value="">All Statuses</option>
                <option value="Open">Open</option>
                <option value="In Progress">In Progress</option>
                <option value="Resolved">Resolved</option>
              </select>
              <button
                type="button"
                onClick={clearFilters}
                className="shrink-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Clear filters
              </button>
            </div>
          </div>
          <p className="text-sm text-slate-600">
            {activeTab === "review"
              ? `${visibleReviewItems.length} results`
              : `${visibleItems.length} results`}
          </p>
        </div>
      )}

      {activeTab === "all" && (
        <div className="space-y-4">
          {loading ? (
            <div role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">
              Loading complaints...
            </div>
          ) : (
            <ComplaintTable
              items={visibleItems}
              onSelect={setSelectedId}
              coordinatorsByArea={coordinatorsByArea}
            />
          )}
        </div>
      )}

      {activeTab === "review" && loading ? (
        <div role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">
          Loading the HOD review queue...
        </div>
      ) : activeTab === "review" && (
        <div className="space-y-4">
          {visibleReviewItems.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-8 text-center">
              <p className="text-base font-semibold text-slate-900">No items awaiting review</p>
              <p className="mt-1 text-sm text-slate-600">New sensitive or uncertain complaints will appear here.</p>
            </div>
          ) : (
            visibleReviewItems.map((item) => (
              <ReviewCard
                key={item.category_id}
                item={item}
                onResolved={() => {
                  setActionMessage("Complaint classification approved.");
                  loadAll();
                }}
                areas={availableAreas}
                coordinators={coordinatorsByArea}
              />
            ))
          )}
        </div>
      )}

      {activeTab === "faculty" && <HodFacultyPanel refreshToken={refreshToken} />}
      {activeTab === "roles" && <FacultyRolesPanel key={refreshToken} />}
      {activeTab === "room" && <LocationBreakdown items={items} kind="room" onSelect={setSelectedId} />}
      {activeTab === "lab" && <LocationBreakdown items={items} kind="lab" onSelect={setSelectedId} />}
      {activeTab === "import" && <CsvImportPanel onImported={refreshDashboard} />}
      </div>
    </div>
  );
}
