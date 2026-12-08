export default function DashboardSidebar({ title = "Workspace", items, activeItem, onSelect }) {
  return (
    <aside className="h-fit rounded-xl border border-slate-200 bg-white p-3 lg:sticky lg:top-0 lg:min-h-[calc(100vh-72px)] lg:rounded-none lg:border-y-0 lg:border-l-0 lg:border-r lg:px-4 lg:py-6">
      <p className="px-3 pb-3 pt-1 text-xs font-semibold tracking-wide text-slate-500">{title}</p>
      <nav aria-label={`${title} navigation`} className="flex gap-2 overflow-x-auto lg:flex-col lg:overflow-visible">
        {items.map((item) => {
          const active = activeItem === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelect(item.id)}
              aria-current={active ? "page" : undefined}
              className={`flex min-w-fit items-center justify-between gap-4 rounded-lg px-3 py-2.5 text-left text-sm font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 ${
                active ? "bg-blue-50 text-blue-800" : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
              }`}
            >
              <span>{item.label}</span>
              {item.count !== undefined && (
                <span className={`rounded-full px-2 py-0.5 text-xs tabular-nums ${active ? "bg-white text-blue-800" : "bg-slate-100 text-slate-600"}`}>
                  {item.count}
                </span>
              )}
            </button>
          );
        })}
      </nav>
    </aside>
  );
}
