import type { Metadata } from "next";
import { Screen } from "@/components/screen";
import { openScreen } from "@/lib/open-screen";
import { AskScreen } from "./ask-screen";

export const metadata: Metadata = { title: "Ask" };

export default async function Page() {
  const { viewer, blocked } = await openScreen("/ask");
  if (blocked) return blocked;
  return (
    <Screen title="Ask" intro="Type a question about HR, IT or company policy, or pick an example. Answers come from current policy and show their source.">
      <AskScreen key={viewer.id} country={viewer.country} />
    </Screen>
  );
}
