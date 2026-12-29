export interface Resume {
  id: string;
  title: string;
  text: string;
}

const EMAIL = /(?:mailto:)?[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g;
const PHONE = /(?<![\w/.-])(?:tel:)?\+?\(?\d[\d\s().-]{7,}\d(?!\w)/g;
const STREET =
  /\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[\p{L}\d.'-]+\s+){1,4}(?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|court|ct|way|place|pl|parkway|pkwy|terrace|circle|cir)\b\.?(?:,?\s*(?:apt|apartment|unit|suite|ste|#)\.?\s*#?[\w-]+)?/giu;
const ZIP = /\b([A-Z]{2})\s+\d{5}(?:-\d{4})?\b/g;

/** Removes email addresses, phone numbers and street addresses. City, state and profile
 *  links stay: a reader needs them, and they are on the public resume anyway. */
export function removeContactDetails(text: string): string {
  return text
    .replace(EMAIL, "[email removed]")
    .replace(PHONE, (found) => {
      const digits = found.replace(/\D/g, "").length;
      return digits >= 10 && digits <= 15 ? "[phone removed]" : found;
    })
    .replace(STREET, "[address removed]")
    .replace(ZIP, "$1");
}

/** Reads RESUMES_JSON: [{"id": "...", "title": "...", "text": "..."}]. A broken value gives
 *  no resumes and an error that never repeats the value, since logs are kept by the host. */
export function loadResumes(json: string | undefined): Resume[] {
  if (!json?.trim()) return [];
  try {
    const items = JSON.parse(json) as unknown;
    if (!Array.isArray(items)) throw new Error();
    return items.map((item: Partial<Resume>) => {
      if (typeof item?.id !== "string" || typeof item.title !== "string" || typeof item.text !== "string") throw new Error();
      return { id: item.id, title: removeContactDetails(item.title), text: removeContactDetails(item.text) };
    });
  } catch {
    console.error("RESUMES_JSON is not valid, so no resumes are available. Make it with `npm run prepare-resumes`.");
    return [];
  }
}
