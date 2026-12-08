const SEVERITY_STYLES = {
  Critical: "bg-red-50 text-red-800 border-red-300",
  High: "bg-red-50 text-red-800 border-red-300",
  Medium: "bg-amber-50 text-amber-900 border-amber-300",
  Low: "bg-slate-100 text-slate-700 border-slate-300",
};

const STATUS_STYLES = {
  Open: "bg-blue-50 text-blue-800 border-blue-300",
  "In Progress": "bg-sky-50 text-sky-800 border-sky-200",
  Resolved: "bg-green-50 text-green-800 border-green-300",
};

export function SeverityBadge({ severity }) {
  const style = SEVERITY_STYLES[severity] || "bg-slate-100 text-slate-700 border-slate-200";
  return (
    <span className={`inline-block rounded-full border px-2.5 py-1 text-xs font-semibold ${style}`}>
      {severity}
    </span>
  );
}

export function StatusBadge({ status }) {
  const style = STATUS_STYLES[status] || "bg-slate-100 text-slate-700 border-slate-200";
  return (
    <span className={`inline-block rounded-full border px-2.5 py-1 text-xs font-semibold ${style}`}>
      {status === "In Progress" ? "In progress" : status}
    </span>
  );
}

export function StatusCounts({ counts, activeFilter = "", onFilter }) {
  const cards = [
    { label: "All complaints", value: counts?.total ?? 0, status: "" },
    { label: "Open", value: counts?.Open ?? 0, status: "Open" },
    { label: "In progress", value: counts?.["In Progress"] ?? 0, status: "In Progress" },
    { label: "Resolved", value: counts?.Resolved ?? 0, status: "Resolved" },
  ];

  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {cards.map((card) => (
        <button
          key={card.label}
          type="button"
          onClick={onFilter ? () => onFilter(card.status) : undefined}
          aria-pressed={onFilter ? activeFilter === card.status : undefined}
          disabled={!onFilter}
          className={`rounded-lg border bg-white px-4 py-3 text-left transition-colors disabled:cursor-default ${
            onFilter && activeFilter === card.status
              ? "border-blue-500 ring-1 ring-blue-500"
              : "border-slate-200 hover:border-slate-300"
          }`}
        >
          <span className="block text-sm font-medium text-slate-700">{card.label}</span>
          <span className="mt-1 block text-2xl font-semibold tabular-nums text-slate-900">{card.value}</span>
        </button>
      ))}
    </div>
  );
}
