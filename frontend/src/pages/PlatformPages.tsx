/** The platform's privacy policy and terms: public pages, and where the platform administrator writes them. */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { BrandLogo } from "../components/Brand";
import { api, type Row } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button, ErrorNote, Notice, PageHeader, Spinner, useData } from "../components/ui";
import { setPage } from "../lib/seo";

const TITLES = { privacy: "Privacy policy", terms: "Terms of service" } as const;
type Key = keyof typeof TITLES;

export function PlatformLegal({ page }: { page: Key }) {
  const { data, error, loading } = useData<Row>(`public/platform/pages/${page}/`);
  const platform = useData<Row>("public/platform/");
  const name = platform.data?.name ?? "NTS Hospitality Hub";

  useEffect(() => {
    setPage({ title: `${TITLES[page]} · ${name}`, description: data?.body });
  }, [page, name, data?.body]);

  return (
    <main className="mx-auto max-w-3xl px-5 py-10">
      <Link className="link inline-flex items-center gap-2 text-sm" to="/"><BrandLogo className="size-7" />{name}</Link>
      <h1 className="display mb-6 mt-6 text-4xl">{TITLES[page]}</h1>
      <ErrorNote message={error} />
      {loading ? <Spinner /> : data?.body
        ? <div className="whitespace-pre-line text-slate-700">{data.body}</div>
        : data && <p className="text-slate-600">This page has not been published yet.</p>}
      {data?.body && data.updated_at && <p className="mt-6 text-xs text-slate-500">Last updated {data.updated_at.slice(0, 10)}</p>}
    </main>
  );
}

function Editor({ page }: { page: Key }) {
  const { data, error } = useData<Row>(`public/platform/pages/${page}/`);
  const [body, setBody] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [failure, setFailure] = useState("");
  const value = body ?? data?.body ?? "";

  const save = () => {
    setMessage("");
    setFailure("");
    api(`platform/pages/${page}/`, { method: "PUT", body: { body: value } })
      .then(() => setMessage("Saved and published."))
      .catch((e) => setFailure(e.message));
  };

  return (
    <section className="card space-y-3">
      <h2 className="section-title">{TITLES[page]}</h2>
      <ErrorNote message={error || failure} />
      {message && <Notice>{message}</Notice>}
      <textarea aria-label={TITLES[page]} placeholder={`Enter your ${TITLES[page].toLowerCase()}`} className="input min-h-64" value={value} disabled={!data}
        onChange={(e) => (setBody(e.target.value), setMessage(""))} />
      <div className="flex items-center gap-3">
        <Button onClick={save} disabled={!data}>Save {TITLES[page].toLowerCase()}</Button>
        <a className="link text-sm" href={`/${page}`} target="_blank" rel="noreferrer">View page</a>
      </div>
    </section>
  );
}

export function PlatformPagesEditor() {
  const { me } = useAuth();
  if (!me!.is_platform_admin) return <p className="text-sm">Only the platform administrator edits these pages.</p>;
  return (
    <div className="space-y-4">
      <PageHeader title="Privacy and terms" description="Public as soon as you save. Plain text. Have the wording checked by someone who knows the law that applies to you." />
      <div className="grid gap-4 xl:grid-cols-2">
        <Editor page="privacy" />
        <Editor page="terms" />
      </div>
    </div>
  );
}
