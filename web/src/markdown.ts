// Markdown -> safe HTML for the dashboard. Article text comes from AI agents and
// external sources, so every rendered HTML string goes through DOMPurify with an
// allow-list (review finding N01). Use renderMarkdown everywhere instead of marked.parse.
import { marked } from "marked";
import DOMPurify from "dompurify";

const ALLOWED_TAGS = [
  "h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "blockquote", "pre", "code",
  "ul", "ol", "li", "strong", "em", "b", "i", "u", "s", "del", "sup", "sub", "mark", "small",
  "a", "img", "figure", "figcaption",
  "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption",
];
const ALLOWED_ATTR = ["href", "title", "alt", "src", "colspan", "rowspan", "align", "start"];
// http(s), mailto, tel, and relative / fragment links only; javascript:, data:, vbscript: etc. are dropped.
const ALLOWED_URI_REGEXP = /^(?:(?:https?|mailto|tel):|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i;

type Purifier = {
  isSupported: boolean;
  sanitize: (html: string, cfg: Record<string, unknown>) => unknown;
  addHook: (name: "afterSanitizeAttributes", fn: (node: Element) => void) => void;
};

function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] as string));
}

export function makeMarkdownRenderer(purify: Purifier): (md: string | null | undefined) => string {
  if (purify.isSupported) purify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A" && node.getAttribute("href")) {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer nofollow");
    }
  });
  return (md) => {
    const html = marked.parse(md || "", { async: false }) as string;
    // Without a DOM (never in the browser) refuse to pass HTML through unsanitized.
    if (!purify.isSupported) return `<pre>${escapeHtml(md || "")}</pre>`;
    return String(purify.sanitize(html, {
      ALLOWED_TAGS, ALLOWED_ATTR: [...ALLOWED_ATTR, "target", "rel"], ALLOWED_URI_REGEXP,
      ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false,
    }));
  };
}

export const renderMarkdown = makeMarkdownRenderer(DOMPurify as unknown as Purifier);
