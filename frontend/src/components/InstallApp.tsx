/** An "Install app" button. Android and desktop browsers offer a real install prompt; iPhones and iPads need Share, then Add to Home Screen. */
import { Download, Share } from "lucide-react";
import { useEffect, useState } from "react";
import { Modal } from "./ui";

type Prompt = Event & { prompt(): Promise<void>; userChoice: Promise<{ outcome: string }> };
let saved: Prompt | null = null;
const tell = new Set<() => void>();
// listened for from the first moment the app loads, because the browser offers the install only once
if (typeof window !== "undefined") {
  window.addEventListener("beforeinstallprompt", (e) => (e.preventDefault(), (saved = e as Prompt), tell.forEach((t) => t())));
  window.addEventListener("appinstalled", () => (saved = null, tell.forEach((t) => t())));
}
const standalone = () => window.matchMedia?.("(display-mode: standalone)").matches || (navigator as any).standalone === true;
const ios = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

export function InstallApp({ className = "" }: { className?: string }) {
  const [ready, setReady] = useState(!!saved);
  const [help, setHelp] = useState(false);
  useEffect(() => {
    const update = () => setReady(!!saved);
    tell.add(update);
    update();
    return () => void tell.delete(update);
  }, []);
  if (standalone() || (!ready && !ios())) return null;
  const click = async () => {
    if (!saved) return setHelp(true);
    await saved.prompt();
    await saved.userChoice;
    saved = null;
    setReady(false);
  };
  return (
    <>
      <button type="button" onClick={click} aria-label="Install the app" title="Install the app"
        className={`flex min-h-10 items-center gap-1.5 rounded-lg border border-line px-2.5 text-sm font-medium text-slate-600 hover:bg-slate-100 ${className}`}>
        <Download className="size-4" aria-hidden="true" /><span className="max-sm:hidden">Install</span>
      </button>
      <Modal title="Install the app" open={help} onClose={() => setHelp(false)}>
        <ol className="list-decimal space-y-2 pl-5 text-sm">
          <li>Open this page in Safari.</li>
          <li>Tap the Share button <Share className="inline size-4" aria-hidden="true" /> at the bottom of the screen.</li>
          <li>Choose “Add to Home Screen”, then tap Add.</li>
        </ol>
      </Modal>
    </>
  );
}
