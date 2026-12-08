import { SeverityBadge, StatusBadge } from "./Badges";

function areaLabel(area) {
  if (!area) return "Other";
  return area.toLowerCase() === "erp"
    ? "ERP"
    : area.charAt(0).toUpperCase() + area.slice(1);
}

function daysSince(dateValue) {
  const timestamp = Date.parse(dateValue || "");
  if (Number.isNaN(timestamp)) return null;
  return Math.max(0, Math.floor((Date.now() - timestamp) / 86_400_000));
}

function sortNewestFirst(items) {
  return [...items].sort((a, b) => {
    const timeA = Date.parse(a.created_at || "") || 0;
    const timeB = Date.parse(b.created_at || "") || 0;
    return timeB - timeA;
  });
}

export function isNeedsAttention(item) {
  if (item.status === "Resolved") return false;
  const ageInDays = daysSince(item.created_at);
  return (
    item.severity === "High" ||
    item.severity === "Critical" ||
    (ageInDays !== null && ageInDays > 7)
  );
}

function ComplaintCard({ item, onSelect, coordinators }) {
  const ageInDays = daysSince(item.created_at);
  const studentCount = Number(item.unique_student_count) || 0;
  const reportCount = Number(item.complaint_count) || 0;
  const coordinatorNames = coordinators?.[item.area] || [];

  return (
    <article className="border-b border-slate-100 bg-white p-4 last:border-b-0 sm:p-5">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <SeverityBadge severity={item.severity} />
            <StatusBadge status={item.status} />
            {item.is_sensitive && (
              <span className="rounded-full border border-red-300 bg-red-50 px-2.5 py-1 text-xs font-semibold text-red-800">
                Sensitive
              </span>
            )}
            {item.requires_review && (
              <span className="rounded-full border border-amber-300 bg-amber-50 px-2.5 py-1 text-xs font-semibold text-amber-900">
                HOD review
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={() => onSelect(item.category_id)}
            className="mt-3 block max-w-full text-left text-lg font-semibold leading-6 text-slate-900 hover:underline"
          >
            {item.category_name || "Complaint"}
          </button>
          <p className="mt-2 text-sm text-slate-600">
            {areaLabel(item.area)} area
            {item.entity_name ? ` · About ${item.entity_name}` : ""}
            {item.room_number && item.room_number !== "General" ? ` · ${item.room_number}` : ""}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-slate-700 sm:justify-end">
          <span className="font-medium">{reportCount} {reportCount === 1 ? "report" : "reports"}</span>
          <span>{item.resolved_count || 0} resolved · {item.open_count || 0} open · {item.in_progress_count || 0} in progress</span>
          {studentCount > 0 && <span>{studentCount} {studentCount === 1 ? "student" : "students"}</span>}
          <span>
            {ageInDays === null
              ? "Age unavailable"
              : ageInDays === 0
                ? "Today"
              : item.status === "Resolved"
                ? `Reported ${ageInDays} ${ageInDays === 1 ? "day" : "days"} ago`
                : `Waiting ${ageInDays} ${ageInDays === 1 ? "day" : "days"}`}
          </span>
        </div>
      </div>

      {coordinators && (
        <p className="mt-4 border-t border-slate-100 pt-3 text-sm text-slate-700">
          <span className="font-medium text-slate-900">Coordinator: </span>
          {coordinatorNames.length ? coordinatorNames.join(", ") : "No coordinator"}
        </p>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3">
        <button
          type="button"
          onClick={() => onSelect(item.category_id)}
          className="text-sm font-semibold text-slate-900 underline decoration-slate-400 underline-offset-4 hover:decoration-slate-900"
        >
          View complaint
        </button>
        <span className="text-xs text-slate-500">Open the category to update individual grievances.</span>
      </div>
    </article>
  );
}

export default function ComplaintTable({
  items,
  onSelect,
  coordinatorsByArea,
}) {
  if (!items || items.length === 0) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center">
        <p className="text-base font-semibold text-slate-900">No complaints here</p>
        <p className="mt-1 text-sm text-slate-600">Try another tab or clear a filter.</p>
      </div>
    );
  }

  const sortedItems = sortNewestFirst(items);
  const attentionItems = sortedItems.filter(isNeedsAttention);
  const otherItems = sortedItems.filter((item) => !isNeedsAttention(item));

  return (
    <div className="space-y-7">
      <section aria-labelledby="needs-attention-heading" className="space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="needs-attention-heading" className="text-lg font-semibold text-slate-900">
            Needs attention
          </h2>
          <span className="text-sm text-slate-600">{attentionItems.length} complaints</span>
        </div>
        {attentionItems.length ? (
          <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
            {attentionItems.map((item) => (
              <ComplaintCard
                key={item.category_id}
                item={item}
                onSelect={onSelect}
                coordinators={coordinatorsByArea}
              />
            ))}
          </div>
        ) : (
          <p className="rounded-xl border border-slate-200 bg-white px-4 py-5 text-sm text-slate-600">
            Nothing needs urgent attention right now.
          </p>
        )}
      </section>

      <section aria-labelledby="others-heading" className="space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="others-heading" className="text-lg font-semibold text-slate-900">Others</h2>
          <span className="text-sm text-slate-600">{otherItems.length} complaints</span>
        </div>
        {otherItems.length ? (
          <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
            {otherItems.map((item) => (
              <ComplaintCard
                key={item.category_id}
                item={item}
                onSelect={onSelect}
                coordinators={coordinatorsByArea}
              />
            ))}
          </div>
        ) : (
          <p className="rounded-xl border border-slate-200 bg-white px-4 py-5 text-sm text-slate-600">
            No other complaints in this view.
          </p>
        )}
      </section>
    </div>
  );
}
