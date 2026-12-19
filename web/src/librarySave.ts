// PR 35, fifth review: the three outcomes of saving the photo test's rows to the brand library, never a plain yes/no.
export type LibrarySave = { save_state?: string; saved?: boolean | null; error?: string };

export function librarySaveText(lib: LibrarySave): { tone: string; text: string } {
  const state = lib.save_state || (lib.saved === true ? "sacuvano" : lib.saved === false ? "nije_sacuvano" : "nepoznato");
  if (state === "sacuvano") return { tone: "ok", text: "Upis u biblioteku: sačuvano." };
  if (state === "nije_sacuvano") return { tone: "err", text: `Upis u biblioteku nije uspeo; ništa iz ovog testa nije upisano. ${lib.error || ""}`.trim() };
  return { tone: "warn", text: `Ishod upisa u biblioteku nije poznat (možda je sačuvano); ponovni upis ništa ne duplira. ${lib.error || ""}`.trim() };
}
