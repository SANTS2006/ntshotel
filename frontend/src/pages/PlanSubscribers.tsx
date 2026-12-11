/** The hotels on one plan, with what each pays and until when. */
import { Link, useParams } from "react-router-dom";
import { Badge, ErrorNote, PageHeader, Skeleton, Table, useData } from "../components/ui";
import type { Row } from "../lib/api";

export function PlanSubscribers() {
  const { id = "" } = useParams();
  const { data, error } = useData<Row>(`platform/plans/${id}/subscribers/`);
  if (!data) return error ? <ErrorNote message={error} /> : <Skeleton />;
  return (
    <div className="space-y-6">
      <PageHeader title={`Hotels on ${data.plan}`} description={`${data.hotels.length} hotel${data.hotels.length === 1 ? "" : "s"} currently subscribed.`}>
        <Link className="link" to="/app/plans">All plans</Link>
      </PageHeader>
      <Table data={data.hotels} columns={[
        { key: "hotel", title: "Hotel", render: (r) => <Link className="link" to={`/app/hotel-overview/${r.id}`}>{r.hotel}</Link> },
        { key: "subscription", title: "Subscription", render: (r) => <Badge value={r.subscription} /> },
        { key: "hotel_status", title: "Hotel", render: (r) => <Badge value={r.hotel_status} /> },
        { key: "cycle", title: "Billed" },
        { key: "price", title: `Pays (${data.currency})`, render: (r) => `${Number(r.price).toLocaleString()}${r.negotiated ? " (agreed)" : ""}` },
        { key: "period_end", title: "Paid up to" },
        { key: "trial_ends_at", title: "Trial ends" },
      ]} />
    </div>
  );
}
