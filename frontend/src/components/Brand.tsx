/** The NTSHOTEL mark. Hotels' own public pages show their own logos instead. */
export function BrandLogo({ className = "size-8" }: { className?: string }) {
  return <img src="/logo-96.png" alt="" width={96} height={96} className={`${className} object-contain`} />;
}
