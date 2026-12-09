/** Countries and their dialling codes, for the phone number fields. "ISO|name|code". */
const RAW = `SL|Sierra Leone|232 LR|Liberia|231 GN|Guinea|224 GM|Gambia|220 SN|Senegal|221 ML|Mali|223 CI|Côte d'Ivoire|225 GH|Ghana|233 NG|Nigeria|234 TG|Togo|228 BJ|Benin|229 BF|Burkina Faso|226 NE|Niger|227 MR|Mauritania|222 GW|Guinea-Bissau|245 CV|Cape Verde|238 CM|Cameroon|237 TD|Chad|235 CF|Central African Republic|236 GA|Gabon|241 CG|Congo|242 CD|DR Congo|243 AO|Angola|244 ST|São Tomé and Príncipe|239 GQ|Equatorial Guinea|240 KE|Kenya|254 UG|Uganda|256 TZ|Tanzania|255 RW|Rwanda|250 BI|Burundi|257 ET|Ethiopia|251 ER|Eritrea|291 DJ|Djibouti|253 SO|Somalia|252 SS|South Sudan|211 SD|Sudan|249 EG|Egypt|20 LY|Libya|218 TN|Tunisia|216 DZ|Algeria|213 MA|Morocco|212 ZA|South Africa|27 NA|Namibia|264 BW|Botswana|267 ZW|Zimbabwe|263 ZM|Zambia|260 MW|Malawi|265 MZ|Mozambique|258 MG|Madagascar|261 MU|Mauritius|230 SC|Seychelles|248 KM|Comoros|269 LS|Lesotho|266 SZ|Eswatini|268 GB|United Kingdom|44 IE|Ireland|353 FR|France|33 DE|Germany|49 ES|Spain|34 PT|Portugal|351 IT|Italy|39 NL|Netherlands|31 BE|Belgium|32 CH|Switzerland|41 AT|Austria|43 SE|Sweden|46 NO|Norway|47 DK|Denmark|45 FI|Finland|358 PL|Poland|48 GR|Greece|30 TR|Turkey|90 RU|Russia|7 UA|Ukraine|380 US|United States|1 CA|Canada|1 MX|Mexico|52 BR|Brazil|55 AR|Argentina|54 CL|Chile|56 CO|Colombia|57 PE|Peru|51 JM|Jamaica|1876 TT|Trinidad and Tobago|1868 CU|Cuba|53 AE|United Arab Emirates|971 SA|Saudi Arabia|966 QA|Qatar|974 KW|Kuwait|965 BH|Bahrain|973 OM|Oman|968 JO|Jordan|962 LB|Lebanon|961 IL|Israel|972 IR|Iran|98 IQ|Iraq|964 IN|India|91 PK|Pakistan|92 BD|Bangladesh|880 LK|Sri Lanka|94 NP|Nepal|977 CN|China|86 HK|Hong Kong|852 JP|Japan|81 KR|South Korea|82 SG|Singapore|65 MY|Malaysia|60 TH|Thailand|66 VN|Vietnam|84 PH|Philippines|63 ID|Indonesia|62 AU|Australia|61 NZ|New Zealand|64`;

export type Country = { iso: string; name: string; dial: string };
export const COUNTRIES: Country[] = RAW.split(" ").reduce<Country[]>((all, token, i, parts) => {
  // names hold spaces, so rebuild entries from the "ISO|" marker
  if (/^[A-Z]{2}\|/.test(token)) {
    let end = i + 1;
    while (end < parts.length && !/^[A-Z]{2}\|/.test(parts[end])) end++;
    const text = parts.slice(i, end).join(" ");
    const [iso, name, dial] = text.split("|");
    all.push({ iso, name, dial });
  }
  return all;
}, []);

export const DEFAULT_COUNTRY = "SL";
const SORTED_BY_CODE = [...COUNTRIES].sort((a, b) => b.dial.length - a.dial.length);

/** "+232 76 123 456" or "076123456" into a country and the digits after its code. */
export function splitPhone(value: string | undefined | null, fallback = DEFAULT_COUNTRY): { iso: string; national: string } {
  const text = String(value ?? "").trim();
  const digits = text.replace(/\D/g, "");
  if (text.startsWith("+") || text.startsWith("00")) {
    const rest = text.startsWith("+") ? digits : digits.slice(2);
    const hit = SORTED_BY_CODE.find((c) => rest.startsWith(c.dial));
    if (hit) return { iso: hit.iso, national: rest.slice(hit.dial.length) };
  }
  return { iso: fallback, national: digits.replace(/^0+/, "") };
}

/** The number as +<code><digits>, or an empty string when nothing was typed. */
export function joinPhone(iso: string, national: string): string {
  const digits = national.replace(/\D/g, "").replace(/^0+/, "");
  const dial = COUNTRIES.find((c) => c.iso === iso)?.dial ?? "";
  return digits ? `+${dial}${digits}` : "";
}
