import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api";
import { useT } from "../i18n";
import { Empty, Loading, Page, Tabs } from "../components/ui";
import { SocialCard } from "./Approvals";

export default function Social() {
  const t = useT(); const qc = useQueryClient();
  const [state, setState] = useState("awaiting_approval");
  const { data, isLoading } = useQuery({ queryKey: ["social", state], queryFn: () => api(`/api/social${state ? `?state=${state}` : ""}`) });
  return (
    <Page kicker="Agent 08 · Instagram, Facebook i TikTok" title={t("social")}>
      <Tabs active={state} onChange={setState} tabs={[["awaiting_approval", "Čeka odobrenje"], ["scheduled", "Zakazano"], ["published", "Objavljeno"], ["failed", "Greške"], ["", t("all")]]} />
      {isLoading ? <Loading /> : !data.length ? <Empty /> : <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-4">
        {data.map((s: any) => <div key={s.id}><div className="text-xs text-[var(--color-muted)] mb-1 truncate">{s.article_title}</div><SocialCard s={s} onChange={() => qc.invalidateQueries()} /></div>)}</div>}
    </Page>
  );
}
