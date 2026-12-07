/** Is the system working? For the platform administrator only. Shows whether each part works or is set, never a secret. */
import { AlertTriangle, CheckCircle2, RefreshCw, XCircle } from "lucide-react";
import { Button, ErrorNote, PageHeader, Skeleton, Stat, StatStrip, useData } from "../components/ui";
import type { Row } from "../lib/api";

const LOOK: Record<string, { icon: typeof CheckCircle2; tone: string; text: string }> = {
  ok: { icon: CheckCircle2, tone: "text-emerald-600", text: "Working" },
  warn: { icon: AlertTriangle, tone: "text-amber-600", text: "Needs attention" },
  fail: { icon: XCircle, tone: "text-rose-600", text: "Not working" },
};

const FIGURES: [string, string][] = [
  ["hotels_active", "Active hotels"], ["hotels_suspended", "Suspended hotels"], ["people", "People with accounts"],
  ["new_people_24h", "New accounts, last 24 hours"], ["payments_to_review", "Payments to review"],
  ["withdrawals_open", "Withdrawals in progress"], ["messages_unread", "Unread website messages"],
];

export function SystemHealth() {
  const { data, error, reload } = useData<Row>("platform/health/");
  if (!data) return error ? <ErrorNote message={error} /> : <Skeleton />;
  const overall = LOOK[data.status];
  return (
    <div className="space-y-6">
      <PageHeader title="System health" description="Whether each part of the system is working. Secrets are never shown here.">
        <Button variant="secondary" onClick={reload}><RefreshCw className="size-4" aria-hidden="true" /> Check again</Button>
      </PageHeader>
      <div role="status" className={`card flex items-center gap-3 !p-5 ${overall.tone}`}>
        <overall.icon className="size-7" aria-hidden="true" />
        <div>
          <p className="text-lg font-semibold">{overall.text}</p>
          <p className="text-sm text-slate-500">Checked {new Date(data.checked_at).toLocaleString()} · {data.environment} environment</p>
        </div>
      </div>
      <StatStrip>{FIGURES.map(([key, title]) => <Stat key={key} title={title} value={String(data.figures[key])} />)}</StatStrip>
      <ul className="card divide-y divide-line !p-0">
        {data.checks.map((c: Row) => {
          const look = LOOK[c.status];
          return (
            <li key={c.name} className="flex items-center gap-4 px-5 py-4">
              <look.icon className={`size-5 shrink-0 ${look.tone}`} aria-hidden="true" />
              <span className="min-w-0 flex-1">
                <span className="block font-medium">{c.name}</span>
                <span className="block text-sm text-slate-500">{c.detail}</span>
              </span>
              <span className={`text-sm font-medium ${look.tone}`}>{look.text}</span>
              {c.ms !== undefined && <span className="w-16 text-right text-xs text-slate-400">{c.ms} ms</span>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
