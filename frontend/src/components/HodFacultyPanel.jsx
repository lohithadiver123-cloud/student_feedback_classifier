import { useEffect, useState } from "react";
import { apiRequest } from "../api";
import ComplaintDetail from "./ComplaintDetail";
import ComplaintTable from "./ComplaintTable";

function roleLabel(role) {
  return role === "erp" ? "ERP" : role.charAt(0).toUpperCase() + role.slice(1);
}

function FacultyCounts({ counts }) {
  return (
    <dl className="mt-4 grid grid-cols-3 gap-2 text-sm sm:max-w-md">
      {[
        ["Open", counts.Open],
        ["In progress", counts["In Progress"]],
        ["Resolved", counts.Resolved],
      ].map(([label, count]) => (
        <div key={label} className="rounded-lg bg-slate-50 px-3 py-2">
          <dt className="text-xs text-slate-600">{label}</dt>
          <dd className="mt-1 font-semibold tabular-nums text-slate-900">{count}</dd>
        </div>
      ))}
    </dl>
  );
}

export default function HodFacultyPanel({ refreshToken }) {
  const [faculty, setFaculty] = useState([]);
  const [selectedId, setSelectedId] = useState("");
  const [selectedComplaintId, setSelectedComplaintId] = useState("");
  const [detail, setDetail] = useState(null);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState("");

  async function loadFaculty() {
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest("/api/hod/faculty");
      setFaculty(data.faculty || []);
    } catch (err) {
      setError(err.message || "Could not load faculty.");
    } finally {
      setLoading(false);
    }
  }

  async function loadDetail(facultyId = selectedId, query = search) {
    if (!facultyId) return;
    setLoadingDetail(true);
    setError("");
    try {
      const params = new URLSearchParams();
      if (query.trim()) params.set("search", query.trim());
      const queryString = params.toString();
      const suffix = queryString ? `?${queryString}` : "";
      const data = await apiRequest(
        `/api/hod/faculty/${encodeURIComponent(facultyId)}${suffix}`
      );
      setDetail(data);
    } catch (err) {
      setError(err.message || "Could not load this faculty member's complaints.");
    } finally {
      setLoadingDetail(false);
    }
  }

  useEffect(() => {
    loadFaculty();
  }, [refreshToken]);

  useEffect(() => {
    if (selectedId) loadDetail(selectedId, search);
  }, [selectedId, search, refreshToken]);

  if (selectedComplaintId) {
    return (
      <ComplaintDetail
        categoryId={selectedComplaintId}
        onBack={() => setSelectedComplaintId("")}
        onUpdated={() => loadDetail()}
      />
    );
  }

  if (selectedId) {
    if (loadingDetail && !detail) {
      return (
        <div role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">
          Loading faculty complaints...
        </div>
      );
    }
    if (!detail) {
      return (
        <div className="space-y-4">
          <button
            type="button"
            onClick={() => {
              setSelectedId("");
              setDetail(null);
              setError("");
            }}
            className="text-sm font-semibold text-slate-900 underline underline-offset-2"
          >
            Back to faculty list
          </button>
          {error && (
            <div role="alert" className="rounded-xl border border-red-300 bg-red-50 p-4 text-sm text-red-900">
              <p>{error}</p>
              <button type="button" onClick={() => loadDetail()} className="mt-2 font-semibold underline">
                Try again
              </button>
            </div>
          )}
        </div>
      );
    }

    return (
      <div className="space-y-6">
        <button
          type="button"
          onClick={() => {
            setSelectedId("");
            setDetail(null);
            setError("");
          }}
          className="text-sm font-semibold text-slate-900 underline underline-offset-2"
        >
          Back to faculty list
        </button>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-xl font-semibold text-slate-900">{detail.faculty.name}</h2>
          {detail.faculty.usernames.length > 0 && (
            <p className="mt-1 text-sm text-slate-600">
              Accounts: {detail.faculty.usernames.join(", ")}
            </p>
          )}
          <p className="mt-2 text-sm text-slate-700">
            Coordinator roles:{" "}
            {detail.faculty.roles.length
              ? detail.faculty.roles.map(roleLabel).join(", ")
              : "None"}
          </p>
        </div>

        <div className="flex flex-col gap-3 sm:flex-row">
          <label htmlFor="hod-faculty-search" className="sr-only">
            Search this faculty member's complaints by title or text
          </label>
          <input
            id="hod-faculty-search"
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search title or complaint text..."
            className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2.5 text-sm focus:border-slate-500"
          />
          <p role="status" className="self-center text-sm text-slate-600">
            {detail.about.length + detail.handled_as_coordinator.length} results
          </p>
        </div>

        {error && (
          <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-900">
            {error}
          </div>
        )}
        {loadingDetail && (
          <p role="status" className="text-sm text-slate-600">Updating search results...</p>
        )}

        <section aria-labelledby="about-faculty-heading" className="space-y-3">
          <div>
            <h3 id="about-faculty-heading" className="text-lg font-semibold text-slate-900">
              About this faculty
            </h3>
            <p className="text-sm text-slate-600">{detail.about.length} results</p>
          </div>
          <ComplaintTable
            items={detail.about}
            onSelect={setSelectedComplaintId}
          />
        </section>

        <section aria-labelledby="handled-coordinator-heading" className="space-y-3">
          <div>
            <h3 id="handled-coordinator-heading" className="text-lg font-semibold text-slate-900">
              Handled as coordinator
            </h3>
            <p className="text-sm text-slate-600">{detail.handled_as_coordinator.length} results</p>
          </div>
          <ComplaintTable
            items={detail.handled_as_coordinator}
            onSelect={setSelectedComplaintId}
          />
        </section>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">By Faculty</h2>
          {!loading && <p className="mt-1 text-sm text-slate-600">{faculty.length} faculty</p>}
        </div>
      </div>
      {error && (
        <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-4 text-sm text-red-900">
          <p>{error}</p>
          <button type="button" onClick={loadFaculty} className="mt-2 font-semibold underline">
            Try again
          </button>
        </div>
      )}
      {loading ? (
        <div role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">
          Loading faculty...
        </div>
      ) : faculty.length === 0 ? (
        <p className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">
          No faculty are listed yet.
        </p>
      ) : (
        <ul className="space-y-3">
          {faculty.map((person) => (
            <li key={person.id} className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
              <button
                type="button"
                onClick={() => {
                  setSelectedId(person.id);
                  setSearch("");
                  setDetail(null);
                }}
                className="text-left text-lg font-semibold text-slate-900 hover:underline"
              >
                {person.name}
              </button>
              {person.usernames.length > 0 && (
                <p className="mt-1 text-sm text-slate-600">Accounts: {person.usernames.join(", ")}</p>
              )}
              <p className="mt-2 text-sm text-slate-700">
                Coordinator roles:{" "}
                {person.roles.length ? person.roles.map(roleLabel).join(", ") : "None"}
              </p>
              <FacultyCounts counts={person.counts} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
