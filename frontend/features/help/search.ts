export type HelpPart = { id: string; title: string; html: string; text: string };
export type HelpChapter = { id: string; title: string; subtitle: string; parts: HelpPart[] };
export type HelpResult = { chapter: HelpChapter; parts: HelpPart[]; score: number };

export function searchTerms(query: string): string[] {
  return [...new Set(query.slice(0, 200).normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [])].slice(0, 20);
}

function matches(text: string, terms: string[]) {
  const normalized = text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
  const words = new Set(normalized.match(/[\p{L}\p{N}]+/gu) ?? []);
  // Acronyms such as HA, PV and IP should not match the middle of unrelated words.
  return terms.every((term) => term.length <= 2 ? words.has(term) : normalized.includes(term));
}

export function searchGuide(chapters: HelpChapter[], query: string): HelpResult[] {
  const terms = searchTerms(query);
  if (!terms.length) return [];
  return chapters.flatMap((chapter) => {
    const title = `${chapter.title} ${chapter.subtitle}`;
    const titleMatch = matches(title, terms);
    const parts = chapter.parts.filter((part) => titleMatch || matches(`${title} ${part.title} ${part.text}`, terms));
    if (!parts.length) return [];
    const headingMatch = parts.some((part) => matches(part.title, terms));
    return [{ chapter, parts, score: titleMatch ? 100 : headingMatch ? 50 : 10 }];
  }).sort((a, b) => b.score - a.score);
}

export function searchExcerpt(text: string, query: string, limit = 220) {
  const terms = searchTerms(query);
  const lower = text.toLowerCase();
  const indexes = terms.map((term) => lower.indexOf(term)).filter((index) => index >= 0);
  const start = Math.max(0, (indexes.length ? Math.min(...indexes) : 0) - 65);
  const excerpt = text.slice(start, start + limit);
  return `${start ? "…" : ""}${excerpt}${start + limit < text.length ? "…" : ""}`;
}
