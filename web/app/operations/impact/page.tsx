import type { Metadata } from "next";
import { openScreen } from "@/lib/open-screen";
import { getStatus } from "@/lib/session";
import { ImpactModel } from "./impact-model";

export const metadata: Metadata = { title: "Business impact" };

export default async function Page() {
  const { blocked } = await openScreen("/operations/impact");
  if (blocked) return blocked;
  return <ImpactModel sample={!!(await getStatus())?.sample_data} />;
}
