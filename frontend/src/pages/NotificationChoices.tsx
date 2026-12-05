/** Which notifications are also sent by email, SMS or WhatsApp. In-app notifications are always on. */
import { useEffect, useState } from "react";
import { api, post, type Row } from "../lib/api";
import { Button, ErrorNote, Form, Notice, Spinner, useData } from "../components/ui";

const NAMES: Record<string, string> = { email: "Email", sms: "SMS", whatsapp: "WhatsApp" };

export function NotificationChoices({ phone }: { phone: string }) {
  const { data, error, reload } = useData<Row>("notifications/preferences/");
  const [chosen, setChosen] = useState<Record<string, string[]>>({});
  const [codeSent, setCodeSent] = useState(false);
  const [message, setMessage] = useState("");
  const [problem, setProblem] = useState("");

  useEffect(() => {
    if (data) setChosen(data.preferences);
  }, [data]);
  // a changed number has to be confirmed again
  useEffect(() => {
    setCodeSent(false);
    reload();
  }, [phone, reload]);

  if (error) return <ErrorNote message={error} />;
  if (!data) return <Spinner />;
  if (!data.categories.length) return <p className="text-sm text-slate-600">There is nothing to choose for this account.</p>;

  const channels: Row[] = data.channels;
  const sms = channels.find((c) => c.key === "sms");
  const toggle = (category: string, channel: string, on: boolean) => {
    setMessage("");
    setChosen((all) => {
      const rest = (all[category] ?? []).filter((c) => c !== channel);
      return { ...all, [category]: on ? [...rest, channel] : rest };
    });
  };
  const run = async (action: () => Promise<unknown>) => {
    setProblem("");
    setMessage("");
    try {
      await action();
    } catch (e) {
      setProblem((e as Error).message);
    }
  };

  return (
    <>
      <p className="text-sm text-slate-600">You always see notifications here in the app. Tick where else you want a copy.</p>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs uppercase text-slate-500">
            <th className="py-1 font-medium">About</th>
            {channels.map((c) => <th key={c.key} className="px-2 py-1 text-center font-medium">{NAMES[c.key]}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {data.categories.map((category: Row) => (
            <tr key={category.key}>
              <td className="py-1.5">{category.label}</td>
              {channels.map((c) => {
                const on = (chosen[category.key] ?? []).includes(c.key);
                const needsPhone = c.key !== "email" && !data.phone_confirmed;
                return (
                  <td key={c.key} className="px-2 text-center">
                    <input type="checkbox" aria-label={`${category.label} by ${NAMES[c.key]}`} checked={on}
                      disabled={!on && (!c.available || needsPhone)} onChange={(e) => toggle(category.key, c.key, e.target.checked)} />
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      {channels.filter((c) => !c.available).map((c) => (
        <p key={c.key} className="text-xs text-slate-500">{NAMES[c.key]}: {c.reason}</p>
      ))}
      {sms?.available && (data.phone_confirmed
        ? <p className="text-xs text-slate-500">Texts go to {data.phone}.</p>
        : <div className="space-y-2 rounded-lg bg-slate-50 p-3">
            <p className="text-sm">
              {data.phone ? `Confirm ${data.phone} to receive SMS or WhatsApp.` : "Save your phone number above, with its country code, to receive SMS or WhatsApp."}
            </p>
            {data.phone && (
              <Button variant="secondary" onClick={() => run(async () => {
                await post("notifications/phone-code/", {});
                setCodeSent(true);
              })}>{codeSent ? "Send another code" : "Send me a code"}</Button>
            )}
            {codeSent && (
              <Form submit="Confirm number" fields={[{ name: "code", label: "Six-digit code", required: true }]}
                onSubmit={async (v) => {
                  await post("notifications/phone-verify/", v);
                  setCodeSent(false);
                  reload();
                }} />
            )}
          </div>)}
      <Button onClick={() => run(async () => {
        await api("notifications/preferences/", { method: "PUT", body: { preferences: chosen } });
        setMessage("Saved.");
      })}>Save choices</Button>
      {message && <Notice>{message}</Notice>}
      <ErrorNote message={problem} />
    </>
  );
}
