import type { Metadata } from "next";
import { api, call } from "@/lib/api/server";
import { openScreen } from "@/lib/open-screen";
import { getStatus } from "@/lib/session";
import { MonitoringView } from "./monitoring-view";
import { type Loaded, periodFrom } from "./period";

export const metadata: Metadata = { title: "Monitoring" };

export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const { viewer, blocked } = await openScreen("/operations/monitoring");
  if (blocked) return blocked;
  const days = periodFrom((await searchParams).days);
  const client = await api();
  const [use, alerts, gaps, review] = await Promise.all([
    call(client.GET("/operations/monitoring", { params: { query: { days } } })),
    call(client.GET("/operations/alerts")),
    call(client.GET("/operations/gaps")),
    call(client.GET("/evaluation/review/live")),
  ]);
  const initial: Loaded = { use, alerts, gaps, review, at: new Date().toISOString() };
  return <MonitoringView initial={initial} mayChange={viewer.role === "project_team"} sample={!!(await getStatus())?.sample_data} />;
}
