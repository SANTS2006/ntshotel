/** Waiting, shown with the NTS Hospitality Hub mark. */
import { LogOut } from "lucide-react";
import { BrandLogo } from "./Brand";

/** The mark inside a turning ring. */
export function LogoMark({ size = "size-16" }: { size?: string }) {
  return (
    <span aria-hidden="true" className={`relative inline-flex shrink-0 items-center justify-center ${size}`}>
      <span className="loader-ring absolute inset-0 rounded-full" />
      <span className="logo-chip flex size-[74%] items-center justify-center rounded-full p-[8%]"><BrandLogo className="loader-pulse size-full" /></span>
    </span>
  );
}

/** A whole page, or with `compact` a part of one, that is still on its way. */
export function Loader({ compact, text }: { compact?: boolean; text?: string }) {
  return (
    <div role="status" aria-label="Loading" className={`flex flex-col items-center justify-center gap-3 ${compact ? "py-8" : "min-h-[60vh] py-12"}`}>
      <LogoMark size={compact ? "size-14" : "size-20"} />
      {text && <p className="text-sm font-medium text-slate-500">{text}</p>}
    </div>
  );
}

/** Covers the screen while the sign-out request is under way. */
export function SigningOut() {
  return (
    <div role="alertdialog" aria-modal="true" aria-label="Signing you out" className="fixed inset-0 z-[60] flex items-center justify-center bg-navy/70 p-4 backdrop-blur-sm">
      <div className="panel flex w-full max-w-xs flex-col items-center gap-4 p-8 text-center">
        <LogoMark size="size-20" />
        <p role="status" className="flex items-center gap-2 font-semibold"><LogOut className="size-4" aria-hidden="true" /> Signing you out…</p>
        <p className="text-sm text-slate-500">Ending your session safely.</p>
      </div>
    </div>
  );
}
